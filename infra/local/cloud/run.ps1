# Cloud mode of infra/local/run.ps1: the laptop side of the cloud deployment, on its own ports and state.
#   representatives  127.0.0.1:9220 (owner API) and 127.0.0.1:9120 (hosted A2A), infra/local/cloud-state/
#   dave             127.0.0.1:9124, infra/local/cloud-agents/dave/   erin  127.0.0.1:9125, infra/local/cloud-agents/erin/
#   rob              127.0.0.1:9126, infra/local/cloud-agents/rob/
# Uses the generated configs in scratch/cloud-deployment/ and the production coordinator; never the emulator or the
# local coordinator. Values in .env.cloud override .env. Stop and Restart end only processes whose executable,
# entry point and generated config match; the local development processes are never touched.
param([ValidateSet('Start', 'Restart', 'Stop', 'Status')][string]$Action = 'Status')
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
Set-Location -LiteralPath $projectRoot
$evidence = Join-Path $projectRoot 'scratch/cloud-deployment'
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
$basePython = (& $python -c 'import sys; print(sys._base_executable)').Trim().Replace('\', '/')
$deployment = Get-Content -LiteralPath (Join-Path $evidence 'deployment.json') -Raw | ConvertFrom-Json
$webHost = ([uri]$deployment.web_url).Authority

foreach ($line in Get-Content -LiteralPath (Join-Path $projectRoot '.env.cloud')) {
    if ($line -match '^([A-Z_][A-Z0-9_]*)=(.*)$') { Set-Item -Path "env:$($Matches[1])" -Value $Matches[2] }
}
foreach ($name in 'FIRESTORE_EMULATOR_HOST', 'COORDINATOR_INSPECT', 'MODEL_QUOTA_COORDINATOR_URL') { Remove-Item "env:$name" -ErrorAction SilentlyContinue }
$env:ALLOW_LOCAL_AGENT_URLS = '0'  # .env enables it for local development; the deployed path requires public HTTPS agents
$env:COORDINATOR_URL = $deployment.coordinator_url
$env:PYTHONUTF8 = '1'

$hosted = Get-Content -LiteralPath (Join-Path $evidence 'hosted.json') -Raw | ConvertFrom-Json
$components = @(@{ Name = 'representatives'; Python = $python; Ports = @([int]$hosted.listen.port, [int]$hosted.a2a.port)
    Config = 'scratch/cloud-deployment/hosted.json'; EntryPoint = '-m representative'; Health = '/api/hello'
    Headers = @{ Host = $webHost; 'X-App-Proxy-Token' = $env:APP_PROXY_TOKEN } })
foreach ($plugin in @(@('adk-agent', 'dave'), @('text-agent', 'erin'), @('text-agent', 'rob'))) {
    $config = Get-Content -LiteralPath (Join-Path $evidence "$($plugin[1]).json") -Raw | ConvertFrom-Json
    $components += @{ Name = $plugin[1]; Python = Join-Path $projectRoot "plugins/$($plugin[0])/.venv/Scripts/python.exe"
        Ports = @([int]$config.a2a.port); Config = "scratch/cloud-deployment/$($plugin[1]).json"
        EntryPoint = "plugins/$($plugin[0])/main.py"; Health = '/.well-known/agent-card.json'; Headers = @{}
        Sources = @("plugins/$($plugin[0])/*.py", 'shared/*.py', 'shared/models/*.py') }
}
foreach ($component in $components) {
    $component.Arguments = @($component.EntryPoint -split ' ') + @('--config', $component.Config)
    $component.Port = $component.Ports[0]
}
$listeners = { param($component) Get-NetTCPConnection -LocalPort $component.Ports -State Listen -ErrorAction SilentlyContinue }

function Get-Verified($component) {
    # The processes listening on the component's ports; throws if any is not this component's own.
    foreach ($processId in @((& $listeners $component).OwningProcess | Select-Object -Unique)) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $processId"
        $actual = [IO.Path]::GetFullPath($process.ExecutablePath).Replace('\', '/')
        $command = $process.CommandLine.Replace('\', '/')
        if (($actual -ne [IO.Path]::GetFullPath($component.Python).Replace('\', '/') -and $actual -ne $basePython) -or
            $command -notlike "*$($component.EntryPoint)*--config $($component.Config)*") {
            throw "Port $($component.Ports -join '/') belongs to a process that is not the cloud $($component.Name). Nothing is stopped."
        }
        $process
    }
}

if ($Action -in @('Stop', 'Restart')) {
    $owned = foreach ($component in $components) { Get-Verified $component }
    foreach ($process in $owned) { Stop-Process -Id $process.ProcessId -Force }
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while (@($components | Where-Object { & $listeners $_ }).Count -and [DateTime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 250 }
}
if ($Action -in @('Start', 'Restart')) {
    $logDirectory = Join-Path $evidence 'runtime'
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    foreach ($component in $components) {
        if (& $listeners $component) { throw "Port $($component.Ports -join '/') is occupied. Use Restart to replace the cloud processes." }
        Start-Process -FilePath $component.Python -ArgumentList $component.Arguments -WorkingDirectory $projectRoot -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDirectory "$($component.Name)-$stamp.out.log") `
            -RedirectStandardError (Join-Path $logDirectory "$($component.Name)-$stamp.err.log") | Out-Null
    }
}

$expected = (& $python -c "from schemas.runtime import source_identity; print(source_identity()['source_sha256'])").Trim()
foreach ($component in $components) {
    $result = $null
    $attempts = if ($Action -in @('Start', 'Restart')) { 90 } else { 1 }
    for ($attempt = 0; $attempt -lt $attempts; $attempt++) {
        try {
            $result = Invoke-RestMethod -Uri "http://127.0.0.1:$($component.Port)$($component.Health)" -Headers $component.Headers -TimeoutSec 3
            break
        } catch { if ($attempt + 1 -lt $attempts) { Start-Sleep -Milliseconds 500 } }
    }
    $listening = @(& $listeners $component | Select-Object -ExpandProperty LocalPort -Unique)
    $processes = @(if ($listening.Count) { Get-Verified $component })
    $started = ($processes | ForEach-Object { $_.CreationDate } | Sort-Object | Select-Object -First 1)
    $configChanged = $started -and (Get-Item -LiteralPath (Join-Path $projectRoot $component.Config)).LastWriteTime -gt $started
    # Plug-ins report no source identity; a source file newer than the process means it runs older code.
    $sourceChanged = $started -and $component.Sources -and @($component.Sources | ForEach-Object {
        Get-ChildItem -Path (Join-Path $projectRoot $_) -File | Where-Object { $_.LastWriteTime -gt $started } }).Count
    $state = if ($listening.Count -ne $component.Ports.Count) { 'Stopped' }
        elseif (!$result) { 'Running; health unavailable' }
        elseif ($configChanged) { 'Running; config changed since start' }
        elseif ($sourceChanged) { 'Running; source changed since start' }
        elseif ($component.Name -ne 'representatives') { 'Running current source' }
        elseif ($result.runtime.source_sha256 -eq $expected) { 'Running current source' }
        else { 'Running; source differs or is unidentified' }
    Write-Output "$($component.Name): $state | 127.0.0.1:$($component.Ports -join '/')"
}
exit 0

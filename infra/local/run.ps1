param([ValidateSet('Start', 'Restart', 'Stop', 'Status')][string]$Action = 'Status')
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location -LiteralPath $projectRoot
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
$basePython = (& $python -c 'import sys; print(sys._base_executable)').Trim().Replace('\', '/')
$env:FIRESTORE_EMULATOR_HOST = '127.0.0.1:8085'
$env:PYTHONUTF8 = '1'
$env:COORDINATOR_INSPECT = '1'  # the local demo shows the under-the-hood inspector
$components = @(@{ Name = 'coordinator'; Python = $python; Ports = @(8010); Health = '/health'; Hostname = '127.0.0.1:8010';
    Arguments = @('-m', 'uvicorn', 'coordinator.app.main:app', '--host', '127.0.0.1', '--port', '8010', '--env-file', '.env') })
$serviceConfigPath = 'representative/config/service.json'
$serviceConfig = Get-Content -LiteralPath $serviceConfigPath -Raw | ConvertFrom-Json
$appUrl = [uri]$serviceConfig.app_url
$components += @{ Name = 'representatives'; Python = $python; Ports = @($appUrl.Port, $serviceConfig.a2a.port); Health = '/api/hello';
    Hostname = $appUrl.Authority; Arguments = @('-m', 'representative', '--config', $serviceConfigPath) }
$plugin = Get-Content -LiteralPath 'plugins/adk-agent/config/dave.json' -Raw | ConvertFrom-Json
$pluginUrl = [uri]$plugin.owner_page_url
$components += @{ Name = 'dave'; Python = Join-Path $projectRoot 'plugins/adk-agent/.venv/Scripts/python.exe'; Ports = @($pluginUrl.Port);
    Health = '/api/hello'; Hostname = $pluginUrl.Authority; Arguments = @('plugins/adk-agent/main.py', '--config', 'plugins/adk-agent/config/dave.json') }
foreach ($component in $components) { $component.Port = $component.Ports[0] }
$listeners = { param($component) Get-NetTCPConnection -LocalPort $component.Ports -State Listen -ErrorAction SilentlyContinue }
if ($Action -in @('Stop', 'Restart')) {
    foreach ($component in $components) {
        foreach ($processId in @((& $listeners $component).OwningProcess | Select-Object -Unique)) {
            $process = Get-CimInstance Win32_Process -Filter "ProcessId = $processId"
            $actualPython = [IO.Path]::GetFullPath($process.ExecutablePath).Replace('\', '/')
            $expectedPython = [IO.Path]::GetFullPath($component.Python).Replace('\', '/')
            $command = $process.CommandLine.Replace('\', '/')
            if (($actualPython -ne $expectedPython -and $actualPython -ne $basePython) -or
                ($component.Name -eq 'coordinator' -and $process.CommandLine -notlike '*coordinator.app.main:app*') -or
                ($component.Name -ne 'coordinator' -and $command -notlike "*$($component.Arguments[-1]) *" -and
                 $command -notlike "*$($component.Arguments[-1])")) {
                throw "Port $($component.Ports -join '/') belongs to an unverified process. Nothing is stopped."
            }
        }
    }
    foreach ($component in $components) {
        (& $listeners $component) | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force }
    }
}
if ($Action -in @('Start', 'Restart')) {
    $logDirectory = Join-Path $projectRoot 'scratch/local-runtime'
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    foreach ($component in $components) {
        if (& $listeners $component) {
            throw "Port $($component.Ports -join '/') is occupied. Use Restart to replace verified project processes."
        }
        Start-Process -FilePath $component.Python -ArgumentList $component.Arguments -WorkingDirectory $projectRoot -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDirectory "$($component.Name)-$stamp.out.log") `
            -RedirectStandardError (Join-Path $logDirectory "$($component.Name)-$stamp.err.log") | Out-Null
    }
}
$expected = (& $python -c "from schemas.runtime import source_identity; print(source_identity()['source_sha256'])").Trim()
foreach ($component in $components) {
    $result = $null
    $attempts = if ($Action -in @('Start', 'Restart')) { 30 } else { 1 }
    for ($attempt = 0; $attempt -lt $attempts; $attempt++) {
        try {
            $result = Invoke-RestMethod -Uri "http://127.0.0.1:$($component.Port)$($component.Health)" `
                -Headers @{ Host = $component.Hostname } -TimeoutSec 2
            break
        } catch { if ($attempt + 1 -lt $attempts) { Start-Sleep -Milliseconds 500 } }
    }
    $listening = @(& $listeners $component | Select-Object -ExpandProperty LocalPort -Unique)
    $state = if ($listening.Count -ne $component.Ports.Count) { 'Stopped' } elseif (!$result) { 'Running; health unavailable' } elseif ($result.runtime.source_sha256 -eq $expected) { 'Running current source' } else { 'Running; source differs or is unidentified' }
    Write-Output "$($component.Name): $state | http://$($component.Hostname)"
}

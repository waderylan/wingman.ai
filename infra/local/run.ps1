param([ValidateSet('Start', 'Restart', 'Stop', 'Status')][string]$Action = 'Status')
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location -LiteralPath $projectRoot
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
$basePython = (& $python -c 'import sys; print(sys._base_executable)').Trim().Replace('\', '/')
$env:FIRESTORE_EMULATOR_HOST = '127.0.0.1:8085'
$env:PYTHONUTF8 = '1'
$components = @(@{ Name = 'coordinator'; Python = $python; Port = 8010; Health = '/health'; Hostname = '127.0.0.1:8010';
    Arguments = @('-m', 'uvicorn', 'coordinator.app.main:app', '--host', '127.0.0.1', '--port', '8010', '--env-file', '.env') })
foreach ($name in @('alice', 'bob', 'carol', 'dave')) {
    $plugin = $name -eq 'dave'
    $configPath = if ($plugin) { 'plugins/adk-agent/config/dave.json' } else { "representative/config/$name.json" }
    $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    $url = [uri]$config.owner_page_url
    $componentPython = if ($plugin) { Join-Path $projectRoot 'plugins/adk-agent/.venv/Scripts/python.exe' } else { $python }
    $arguments = if ($plugin) { @('plugins/adk-agent/main.py', '--config', $configPath) } else { @('-m', 'representative', '--config', $configPath) }
    $components += @{ Name = $name; Python = $componentPython; Port = $url.Port; Health = '/api/hello';
        Hostname = $url.Authority; Arguments = $arguments }
}
if ($Action -in @('Stop', 'Restart')) {
    foreach ($component in $components) {
        $listeners = Get-NetTCPConnection -LocalPort $component.Port -State Listen -ErrorAction SilentlyContinue
        foreach ($processId in @($listeners.OwningProcess | Select-Object -Unique)) {
            $process = Get-CimInstance Win32_Process -Filter "ProcessId = $processId"
            $actualPython = [IO.Path]::GetFullPath($process.ExecutablePath).Replace('\', '/')
            $expectedPython = [IO.Path]::GetFullPath($component.Python).Replace('\', '/')
            $command = $process.CommandLine.Replace('\', '/')
            if (($actualPython -ne $expectedPython -and $actualPython -ne $basePython) -or
                ($component.Name -eq 'coordinator' -and $process.CommandLine -notlike '*coordinator.app.main:app*') -or
                ($component.Name -ne 'coordinator' -and $command -notlike "*$($component.Arguments[-1]) *" -and
                 $command -notlike "*$($component.Arguments[-1])")) {
                throw "Port $($component.Port) belongs to an unverified process. Nothing is stopped."
            }
        }
    }
    foreach ($component in $components) {
        Get-NetTCPConnection -LocalPort $component.Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force }
    }
}
if ($Action -in @('Start', 'Restart')) {
    $logDirectory = Join-Path $projectRoot 'scratch/local-runtime'
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    foreach ($component in $components) {
        if (Get-NetTCPConnection -LocalPort $component.Port -State Listen -ErrorAction SilentlyContinue) {
            throw "Port $($component.Port) is occupied. Use Restart to replace verified project processes."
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
    $listening = Get-NetTCPConnection -LocalPort $component.Port -State Listen -ErrorAction SilentlyContinue
    $state = if (!$listening) { 'Stopped' } elseif (!$result) { 'Running; health unavailable' } elseif ($result.runtime.source_sha256 -eq $expected) { 'Running current source' } else { 'Running; source differs or is unidentified' }
    Write-Output "$($component.Name): $state | http://$($component.Hostname)"
}

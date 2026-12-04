param(
    [ValidateSet('Start', 'Stop', 'Status', 'Check', 'Config')][string]$Action = 'Status',
    [string]$CloudflaredPath = (Join-Path $env:LOCALAPPDATA 'Programs/cloudflared/cloudflared.exe'),
    [ValidateSet('Local', 'Cloud')][string]$Mode = 'Local'
)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
if ($Mode -eq 'Cloud') {
    & (Join-Path $PSScriptRoot 'cloud/tunnels.ps1') -Action $Action -CloudflaredPath $CloudflaredPath
    exit $LASTEXITCODE
}
$directory = Join-Path $projectRoot 'scratch/tunnels'
$manifestPath = Join-Path $directory 'cloudflared.json'
$targets = @(
    @{ Name = 'hosted'; Config = 'representative/config/service.json' },
    @{ Name = 'dave'; Config = 'plugins/adk-agent/config/dave.json' },
    @{ Name = 'erin'; Config = 'plugins/text-agent/config/erin.json' }
)
$saved = if (Test-Path -LiteralPath $manifestPath) { @(Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json) } else { @() }

function Get-TunnelProcess($tunnel) {
    $process = Get-Process -Id $tunnel.ProcessId -ErrorAction SilentlyContinue
    if (!$process) { return $null }
    $command = (Get-CimInstance Win32_Process -Filter "ProcessId = $($tunnel.ProcessId)").CommandLine
    if ($process.Path -ne $tunnel.Executable -or $process.StartTime.ToUniversalTime().Ticks -ne $tunnel.StartTicks -or
        $command -notlike "*--url http://127.0.0.1:$($tunnel.Port)*") {
        throw "Tunnel process $($tunnel.ProcessId) does not match the saved process. Nothing is stopped."
    }
    return $process
}

function Save-Tunnels($tunnels) {
    $temporary = "$manifestPath.tmp"
    [IO.File]::WriteAllText($temporary, (ConvertTo-Json -InputObject @($tunnels) -Depth 4), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $temporary -Destination $manifestPath -Force
}

if ($Action -eq 'Stop') {
    $verified = @($saved | ForEach-Object { Get-TunnelProcess $_ })
    $verified | Where-Object { $_ } | ForEach-Object { Stop-Process -Id $_.Id }
    if (Test-Path -LiteralPath $manifestPath) { Save-Tunnels @() }
    # Quick tunnels that lost their registration keep running without being reachable; stop any left for these ports.
    $ports = $targets | ForEach-Object { [int](Get-Content -LiteralPath (Join-Path $projectRoot $_.Config) -Raw | ConvertFrom-Json).a2a.port }
    Get-CimInstance Win32_Process -Filter "Name = 'cloudflared.exe'" |
        Where-Object { $_.CommandLine -match "tunnel --url http://127\.0\.0\.1:(\d+)" -and [int]$Matches[1] -in $ports } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Write-Output 'A2A tunnels stopped. Start creates new addresses; seed accounts and restart services afterward.'
    return
}

if ($Action -eq 'Start') {
    if (!(Test-Path -LiteralPath $CloudflaredPath)) {
        $installed = Get-Command cloudflared -ErrorAction SilentlyContinue
        if (!$installed) { throw 'Install cloudflared or pass -CloudflaredPath with its executable path.' }
        $CloudflaredPath = $installed.Source
    }
    $CloudflaredPath = (Resolve-Path -LiteralPath $CloudflaredPath).Path
    $running = @($saved | Where-Object { Get-TunnelProcess $_ })
    if ($running.Count -and ($running.Count -ne $targets.Count -or @($running | Where-Object { !$_.Url }).Count)) {
        throw 'Some saved tunnels are still running. Run Stop, then Start.'
    }
    if (!$running.Count) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
        $created = @()
        try {
            foreach ($target in $targets) {
                $config = Get-Content -LiteralPath (Join-Path $projectRoot $target.Config) -Raw | ConvertFrom-Json
                $port = [int]$config.a2a.port
                if ($config.a2a.host -notin @('127.0.0.1', 'localhost') -or $port -lt 1 -or $port -gt 65535) {
                    throw 'Tunnels require a loopback A2A host and a valid configured listening port.'
                }
                $log = Join-Path $directory "$($target.Name)-$stamp.err.log"
                $process = Start-Process -FilePath $CloudflaredPath -WindowStyle Hidden -WorkingDirectory $projectRoot `
                    -ArgumentList @('--no-autoupdate', 'tunnel', '--url', "http://127.0.0.1:$port", '--protocol', 'http2') `
                    -RedirectStandardOutput (Join-Path $directory "$($target.Name)-$stamp.out.log") `
                    -RedirectStandardError $log -PassThru
                $created += [PSCustomObject]@{ Name = $target.Name; Port = $port; ProcessId = $process.Id;
                    Executable = $CloudflaredPath; StartTicks = $process.StartTime.ToUniversalTime().Ticks; Log = $log; Url = $null }
                Save-Tunnels $created
            }
            $deadline = [DateTime]::UtcNow.AddSeconds(60)
            do {
                foreach ($tunnel in $created) {
                    if (!(Get-TunnelProcess $tunnel)) { throw "$($tunnel.Name)'s tunnel stopped. Check its log in scratch/tunnels." }
                    $log = Get-Content -LiteralPath $tunnel.Log -Raw -ErrorAction SilentlyContinue
                    $url = [regex]::Match([string]$log, 'https://[a-z0-9-]+\.trycloudflare\.com').Value
                    if ($url -and $log -match 'Registered tunnel connection') { $tunnel.Url = $url }
                }
                if (@($created | Where-Object { !$_.Url }).Count -eq 0) { break }
                Start-Sleep -Milliseconds 250
            } while ([DateTime]::UtcNow -lt $deadline)
            if (@($created | Where-Object { !$_.Url }).Count) { throw 'The A2A tunnels did not connect within 60 seconds. Check scratch/tunnels logs.' }
            $saved = $created
        } catch {
            $created | ForEach-Object { $process = Get-TunnelProcess $_; if ($process) { Stop-Process -Id $process.Id } }
            Save-Tunnels @()
            throw
        }
    }
    foreach ($target in $targets) {
        $config = Get-Content -LiteralPath (Join-Path $projectRoot $target.Config) -Raw | ConvertFrom-Json
        $config.a2a.public_url = ($saved | Where-Object Name -EQ $target.Name).Url
        $generated = Join-Path $directory "$($target.Name).json"
        [IO.File]::WriteAllText("$generated.tmp", ($config | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath "$generated.tmp" -Destination $generated -Force
    }
    Save-Tunnels $saved
    Write-Output 'A2A addresses updated. Seed accounts, then restart services to load the generated configs.'
}

if ($Action -eq 'Check') {
    $unreachable = 0
    foreach ($target in $targets) {
        $tunnel = $saved | Where-Object Name -EQ $target.Name | Select-Object -First 1
        $status = 0
        try {
            if ($tunnel -and $tunnel.Url -and (Get-TunnelProcess $tunnel)) {
                $status = [int](Invoke-WebRequest -Uri "$($tunnel.Url)/.well-known/agent-card.json" -UseBasicParsing -TimeoutSec 10).StatusCode
            }
        } catch { if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode } }
        # Any answer below 500 came from the local service; a dead tunnel fails DNS or returns a Cloudflare 5xx.
        $reachable = $status -gt 0 -and $status -lt 500
        if (!$reachable) { $unreachable++ }
        Write-Output "$($target.Name): $(if ($reachable) { 'Reachable' } else { 'Unreachable' }) | $($tunnel.Url)"
    }
    exit [int]($unreachable -gt 0)
}

if ($Action -eq 'Config') {
    $active = $saved.Count -eq $targets.Count
    foreach ($target in $targets) {
        $tunnel = $saved | Where-Object Name -EQ $target.Name | Select-Object -First 1
        $generated = Join-Path $directory "$($target.Name).json"
        if (!$tunnel -or !$tunnel.Url -or !(Get-TunnelProcess $tunnel) -or !(Test-Path -LiteralPath $generated)) { $active = $false }
    }
    $paths = @{}
    foreach ($target in $targets) {
        $paths[$target.Name] = if ($active) { "scratch/tunnels/$($target.Name).json" } else { $target.Config }
    }
    $paths | ConvertTo-Json -Compress
    return
}

foreach ($target in $targets) {
    $tunnel = $saved | Where-Object Name -EQ $target.Name | Select-Object -First 1
    $state = if ($tunnel -and (Get-TunnelProcess $tunnel)) { 'Running' } else { 'Stopped' }
    $address = if ($tunnel) { $tunnel.Url } else { '' }
    Write-Output "$($target.Name): $state | $address"
}

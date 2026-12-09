# Cloud mode of infra/local/tunnels.ps1: five Cloudflare quick tunnels from the laptop to the cloud deployment.
#   owner  -> 127.0.0.1:9220  owner API; cloudflared sends the website's Host so the app sees its public origin
#   hosted -> 127.0.0.1:9120  hosted A2A adapters (/a2a/alice, /a2a/bob, /a2a/carol)
#   dave   -> 127.0.0.1:9124  ADK agent;  erin -> 127.0.0.1:9125  text agent
#   rob    -> 127.0.0.1:9126  text agent connected through the sign-up screen, not by the seed
# Start keeps every live tunnel and replaces only dead ones, one at a time, then writes the generated configs in
# scratch/cloud-deployment/. Check exits nonzero unless each target answers its real application check.
# Only processes recorded in scratch/cloud-deployment/tunnels.json with a matching executable, start time and
# command line are ever stopped; the local development tunnels (scratch/tunnels/) are never touched.
param([ValidateSet('Start', 'Stop', 'Status', 'Check', 'Config')][string]$Action = 'Status',
    [string]$CloudflaredPath = (Join-Path $env:LOCALAPPDATA 'Programs/cloudflared/cloudflared.exe'))
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$evidence = Join-Path $projectRoot 'scratch/cloud-deployment'
$directory = Join-Path $evidence 'tunnels'
$manifestPath = Join-Path $evidence 'tunnels.json'
$deploymentPath = Join-Path $evidence 'deployment.json'
if (!(Test-Path -LiteralPath $deploymentPath)) { throw 'scratch/cloud-deployment/deployment.json is missing: run infra/cloud/deploy.ps1 -Target All first.' }
$deployment = Get-Content -LiteralPath $deploymentPath -Raw | ConvertFrom-Json
if (!$deployment.web_url -or !$deployment.coordinator_url) { throw 'deployment.json lacks the website or coordinator address: deploy both services first.' }
$webHost = ([uri]$deployment.web_url).Authority
$template = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'service.json') -Raw | ConvertFrom-Json
$proxyToken = (Get-Content -LiteralPath (Join-Path $projectRoot '.env.cloud') | Where-Object { $_ -match '^APP_PROXY_TOKEN=' }) -replace '^APP_PROXY_TOKEN=', ''
$targets = @(
    @{ Name = 'owner'; Port = [int]$template.listen.port; HostHeader = $webHost; Check = '/api/hello' },
    @{ Name = 'hosted'; Port = [int]$template.a2a.port; Check = '/a2a/alice/.well-known/agent-card.json' },
    @{ Name = 'dave'; Port = 9124; Config = 'dave.json'; Check = '/.well-known/agent-card.json' },
    @{ Name = 'erin'; Port = 9125; Config = 'erin.json'; Check = '/.well-known/agent-card.json' },
    @{ Name = 'rob'; Port = 9126; Config = 'rob.json'; Check = '/.well-known/agent-card.json' }
)
foreach ($target in $targets | Where-Object Config) {
    $target.Port = [int](Get-Content -LiteralPath (Join-Path $PSScriptRoot $target.Config) -Raw | ConvertFrom-Json).a2a.port
}
$saved = @()
if (Test-Path -LiteralPath $manifestPath) { $saved = @(Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json | ForEach-Object { $_ }) }

function Get-Saved($name) { $saved | Where-Object Name -EQ $name | Select-Object -First 1 }

function Get-TunnelProcess($tunnel) {
    # The recorded cloudflared process when it is still the same process; a reused PID is not ours.
    if (!$tunnel) { return $null }
    $process = Get-Process -Id $tunnel.ProcessId -ErrorAction SilentlyContinue
    if (!$process) { return $null }
    $command = (Get-CimInstance Win32_Process -Filter "ProcessId = $($tunnel.ProcessId)").CommandLine
    if ($process.Path -ne $tunnel.Executable -or $process.StartTime.ToUniversalTime().Ticks -ne $tunnel.StartTicks -or
        $command -notlike "*--url http://127.0.0.1:$($tunnel.Port) *") { return $null }
    return $process
}

function Get-PublicStatus($tunnel, $target) {
    # HTTP status and body of the target's application check through the tunnel; 0 when nothing answered.
    $headers = @{}
    if ($target.Name -eq 'owner') { $headers['X-App-Proxy-Token'] = $proxyToken }
    try {
        $response = Invoke-WebRequest -Uri "$($tunnel.Url)$($target.Check)" -Headers $headers -UseBasicParsing -TimeoutSec 15
        return @([int]$response.StatusCode, [string]$response.Content)
    } catch {
        if ($_.Exception.Response) { return @([int]$_.Exception.Response.StatusCode, '') }
        return @(0, '')
    }
}

function Get-TunnelState($target) {
    # Dead (no process, or Cloudflare cannot reach the connector), Connected (the tunnel works but the
    # application check fails), or Healthy (the real Agent Card or owner-API answer).
    $tunnel = Get-Saved $target.Name
    if (!$tunnel -or !$tunnel.Url -or !(Get-TunnelProcess $tunnel) -or [string]$tunnel.HostHeader -ne [string]$target.HostHeader) { return 'Dead' }
    $status, $body = Get-PublicStatus $tunnel $target
    if ($status -eq 0 -or $status -eq 530) { return 'Dead' }
    if ($status -ne 200) { return 'Connected' }
    try { $json = $body | ConvertFrom-Json } catch { return 'Connected' }
    $valid = if ($target.Name -eq 'owner') { [bool]$json.runtime.source_sha256 } else { [bool]$json.name -and $body.Contains($tunnel.Url) }
    if ($valid) { 'Healthy' } else { 'Connected' }
}

function Save-Tunnels($tunnels) {
    New-Item -ItemType Directory -Path $evidence -Force | Out-Null
    [IO.File]::WriteAllText("$manifestPath.tmp", (ConvertTo-Json -InputObject @($tunnels) -Depth 4), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath "$manifestPath.tmp" -Destination $manifestPath -Force
}

function Write-Json($path, $value) {
    [IO.File]::WriteAllText("$path.tmp", ($value | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath "$path.tmp" -Destination $path -Force
}

function Write-Configs {
    foreach ($name in 'owner', 'hosted', 'dave', 'erin', 'rob') { if (!(Get-Saved $name).Url) { throw "No $name tunnel address is recorded; run Start." } }
    $hosted = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'service.json') -Raw | ConvertFrom-Json
    $hosted.app_url = $deployment.web_url
    $hosted.coordinator_url = $deployment.coordinator_url
    $hosted.a2a.public_url = (Get-Saved 'hosted').Url
    Write-Json (Join-Path $evidence 'hosted.json') $hosted
    foreach ($name in 'dave', 'erin', 'rob') {
        $config = Get-Content -LiteralPath (Join-Path $PSScriptRoot "$name.json") -Raw | ConvertFrom-Json
        $config.a2a.public_url = (Get-Saved $name).Url
        Write-Json (Join-Path $evidence "$name.json") $config
    }
}

function New-Tunnel($target) {
    if (!$CloudflaredPath -or !(Test-Path -LiteralPath $CloudflaredPath)) {
        $installed = Get-Command cloudflared -ErrorAction SilentlyContinue
        if (!$installed) { throw 'Install cloudflared or pass -CloudflaredPath with its executable path.' }
        $script:CloudflaredPath = $installed.Source
    }
    $executable = (Resolve-Path -LiteralPath $CloudflaredPath).Path
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $log = Join-Path $directory "$($target.Name)-$stamp.err.log"
    $arguments = @('--no-autoupdate', 'tunnel', '--url', "http://127.0.0.1:$($target.Port)", '--protocol', 'http2')
    if ($target.HostHeader) { $arguments += @('--http-host-header', $target.HostHeader) }
    $process = Start-Process -FilePath $executable -ArgumentList $arguments -WindowStyle Hidden -WorkingDirectory $projectRoot `
        -RedirectStandardOutput (Join-Path $directory "$($target.Name)-$stamp.out.log") -RedirectStandardError $log -PassThru
    $tunnel = [PSCustomObject]@{ Name = $target.Name; Port = $target.Port; ProcessId = $process.Id; Executable = $executable
        StartTicks = $process.StartTime.ToUniversalTime().Ticks; Log = $log; Url = $null; HostHeader = $target.HostHeader }
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    while ([DateTime]::UtcNow -lt $deadline) {
        $text = [string](Get-Content -LiteralPath $log -Raw -ErrorAction SilentlyContinue)
        if (!(Get-TunnelProcess $tunnel)) {
            $reason = ($text -split "`n" | Where-Object { $_ -match 'failed|error|ERR' } | Select-Object -Last 1)
            throw "$($target.Name)'s tunnel exited: $reason (log: $log)"
        }
        $url = [regex]::Match($text, 'https://[a-z0-9-]+\.trycloudflare\.com').Value
        if ($url -and $text -match 'Registered tunnel connection') { $tunnel.Url = $url; return $tunnel }
        Start-Sleep -Milliseconds 250
    }
    Stop-Process -Id $process.Id
    throw "$($target.Name)'s tunnel did not connect within 60 seconds (log: $log)"
}

if ($Action -eq 'Stop') {
    foreach ($tunnel in $saved) { $process = Get-TunnelProcess $tunnel; if ($process) { Stop-Process -Id $process.Id } }
    Save-Tunnels @()
    Write-Output 'Cloud tunnels stopped.'
    exit 0
}

if ($Action -eq 'Start') {
    foreach ($target in $targets) {
        $state = Get-TunnelState $target
        if ($state -ne 'Dead') { Write-Output "$($target.Name): kept ($state) | $((Get-Saved $target.Name).Url)"; continue }
        $old = Get-Saved $target.Name
        $process = Get-TunnelProcess $old
        if ($process) { Stop-Process -Id $process.Id }
        $tunnel = New-Tunnel $target
        $saved = @($saved | Where-Object Name -NE $target.Name) + $tunnel
        Save-Tunnels $saved
        Write-Output "$($target.Name): new | $($tunnel.Url)"
    }
    Write-Configs
    exit 0
}

if ($Action -eq 'Config') { Write-Configs; exit 0 }

$unhealthy = 0
foreach ($target in $targets) {
    $state = if ($Action -eq 'Check') { Get-TunnelState $target } elseif (Get-TunnelProcess (Get-Saved $target.Name)) { 'Running' } else { 'Stopped' }
    if ($state -ne 'Healthy') { $unhealthy++ }
    Write-Output "$($target.Name): $state | $((Get-Saved $target.Name).Url)"
}
exit [int]($Action -eq 'Check' -and $unhealthy -gt 0)

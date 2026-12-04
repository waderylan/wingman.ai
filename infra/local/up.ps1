param([switch]$IfNeeded, [ValidateSet('Local', 'Cloud')][string]$Mode = 'Local')
$ErrorActionPreference = 'Stop'
if ($Mode -eq 'Cloud') {
    & (Join-Path $PSScriptRoot 'cloud/up.ps1') -IfNeeded:$IfNeeded
    exit $LASTEXITCODE
}
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location -LiteralPath $projectRoot
$tunnels = Join-Path $PSScriptRoot 'tunnels.ps1'
$run = Join-Path $PSScriptRoot 'run.ps1'
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'

function Invoke-Script($script, $action) {
    & powershell -NoProfile -File $script -Action $action
    if ($LASTEXITCODE) { throw "$(Split-Path $script -Leaf) -Action $action failed." }
}

if ($IfNeeded) {
    & powershell -NoProfile -File $tunnels -Action Check | Out-Null
    if (!$LASTEXITCODE) { Write-Output 'Tunnels reachable; nothing restarted.'; return }
}

# Docker is never started or recreated here: the application Firestore emulator holds its data in memory.
$containers = @(& docker ps --format '{{.Names}}')
foreach ($name in 'local-firestore-1', 'local-nextcloud-1') {
    if ($name -notin $containers) { throw "$name is not running. Start Docker and the container; this script does not recreate containers." }
}

Invoke-Script $tunnels Stop
Invoke-Script $tunnels Start
for ($attempt = 0; $attempt -lt 12; $attempt++) {
    & powershell -NoProfile -File $tunnels -Action Check | Out-Null
    if (!$LASTEXITCODE) { break }
    Start-Sleep -Seconds 5
}
Invoke-Script $tunnels Check

# The service reads the generated configurations at start; seeding refreshes each account's enrolled address.
$env:FIRESTORE_EMULATOR_HOST = '127.0.0.1:8085'
Invoke-Script $run Restart
& $python (Join-Path $PSScriptRoot 'seed.py')
if ($LASTEXITCODE) { throw 'seed.py failed.' }
Invoke-Script $run Restart

$status = @(& powershell -NoProfile -File $run -Action Status)
$status
if ($status -match 'Stopped|health unavailable|differs') { throw 'A component is not running current source. Nothing was recorded.' }
Invoke-Script $tunnels Check

$losAngeles = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, 'Pacific Standard Time')
$saved = Get-Content -LiteralPath (Join-Path $projectRoot 'scratch/tunnels/cloudflared.json') -Raw | ConvertFrom-Json  # Windows PowerShell returns the JSON array as one object
$addresses = @{}
foreach ($tunnel in $saved) { $addresses[[string]$tunnel.Name] = $tunnel.Url }
$record = @{ started_at_los_angeles = $losAngeles.ToString('yyyy-MM-dd HH:mm:ss'); addresses = $addresses }
$marker = Join-Path $projectRoot 'scratch/tunnels/last-started.json'
[IO.File]::WriteAllText("$marker.tmp", ($record | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
Move-Item -LiteralPath "$marker.tmp" -Destination $marker -Force
Write-Output "Tunnels restarted, accounts re-enrolled, services running current source. Recorded in scratch/tunnels/last-started.json."

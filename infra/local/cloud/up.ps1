# Cloud mode of infra/local/up.ps1: checks and repairs the laptop side of the cloud deployment
# (docs/Deployment_Topology.md, section 8). With -IfNeeded it changes nothing when every tunnel answers its real
# application check, the services run current source and config, the enrolled addresses match the last successful
# run and the website forwards to the current owner-API tunnel. Otherwise it replaces only dead tunnels, bootstraps or
# refreshes accounts (seed.py --mode cloud), restarts stale cloud processes, points the website at the owner-API
# tunnel, verifies all of it through the public website, and only then writes scratch/cloud-deployment/last-started.json.
# It never creates or recreates containers or volumes, and never touches the local development stack.
param([switch]$IfNeeded)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
Set-Location -LiteralPath $projectRoot
$evidence = Join-Path $projectRoot 'scratch/cloud-deployment'
$tunnels = Join-Path $PSScriptRoot 'tunnels.ps1'
$run = Join-Path $PSScriptRoot 'run.ps1'
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
$markerPath = Join-Path $evidence 'last-started.json'
$stage = 'loading the deployment record'

function Invoke-Stage($name, [scriptblock]$block) {
    $script:stage = $name
    & $block
}

function Get-Upstream($deployment) {
    $describe = & gcloud run services describe web --project=$($deployment.project) --region=$($deployment.region) --format=json
    if ($LASTEXITCODE) { throw 'gcloud could not read the website service; sign in with gcloud auth login.' }
    $variables = ($describe | Out-String | ConvertFrom-Json).spec.template.spec.containers[0].env
    ($variables | Where-Object name -EQ 'OWNER_API_URL' | Select-Object -First 1).value
}

function Get-TunnelUrls {
    $urls = @{}
    $path = Join-Path $evidence 'tunnels.json'
    if (Test-Path -LiteralPath $path) { Get-Content -LiteralPath $path -Raw | ConvertFrom-Json | ForEach-Object { $_ } | ForEach-Object { $urls[[string]$_.Name] = [string]$_.Url } }
    $urls
}

try {
    if (!(Test-Path -LiteralPath (Join-Path $projectRoot '.env.cloud'))) { throw '.env.cloud is missing.' }
    $deployment = Get-Content -LiteralPath (Join-Path $evidence 'deployment.json') -Raw | ConvertFrom-Json

    Invoke-Stage 'checking the dedicated Nextcloud container' {
        if ('capstone-cloud-demo-nextcloud-1' -notin @(& docker ps --format '{{.Names}}')) {
            throw ('capstone-cloud-demo-nextcloud-1 is not running. Start it (this script never creates containers): ' +
                   'docker start capstone-cloud-demo-nextcloud-1, or on first setup ' +
                   'docker compose -p capstone-cloud-demo --env-file .env -f infra/local/cloud-nextcloud.yaml up -d')
        }
    }

    if ($IfNeeded) {
        Invoke-Stage 'checking whether anything needs repair' {
            & powershell -NoProfile -File $tunnels -Action Check | Out-Null
            $tunnelsHealthy = !$LASTEXITCODE
            $status = if (Test-Path -LiteralPath (Join-Path $evidence 'hosted.json')) { @(& powershell -NoProfile -File $run -Action Status) } else { @('none') }
            $current = @($status | Where-Object { $_ -notmatch ': Running current source' }).Count -eq 0
            $marker = if (Test-Path -LiteralPath $markerPath) { Get-Content -LiteralPath $markerPath -Raw | ConvertFrom-Json } else { $null }
            $urls = Get-TunnelUrls
            $enrolled = $marker -and @('owner', 'hosted', 'dave', 'erin', 'rob' | Where-Object { $marker.addresses.$_ -ne $urls[$_] }).Count -eq 0
            $script:noop = $tunnelsHealthy -and $current -and $enrolled -and (Get-Upstream $deployment) -eq $urls['owner']
        }
        if ($noop) { Write-Output 'Cloud deployment healthy; nothing changed.'; exit 0 }
    }

    $before = @{}
    foreach ($name in 'hosted', 'dave', 'erin', 'rob') {
        $path = Join-Path $evidence "$name.json"
        $before[$name] = if (Test-Path -LiteralPath $path) { (Get-FileHash -LiteralPath $path).Hash } else { '' }
    }
    $accountsPath = Join-Path $projectRoot 'infra/local/cloud-state/accounts.sqlite'
    $accountsBefore = if (Test-Path -LiteralPath $accountsPath) { (Get-Item -LiteralPath $accountsPath).LastWriteTimeUtc } else { $null }

    Invoke-Stage 'repairing tunnels' {
        & powershell -NoProfile -File $tunnels -Action Start
        if ($LASTEXITCODE) { throw 'tunnels.ps1 -Mode Cloud -Action Start failed; see scratch/cloud-deployment/tunnels/*.err.log.' }
    }

    Invoke-Stage 'bootstrapping and refreshing accounts' {
        Remove-Item env:FIRESTORE_EMULATOR_HOST -ErrorAction SilentlyContinue
        & $python (Join-Path $projectRoot 'infra/local/seed.py') --mode cloud
        if ($LASTEXITCODE) { throw 'seed.py --mode cloud failed.' }
    }

    Invoke-Stage 'starting the cloud services' {
        $status = @(& powershell -NoProfile -File $run -Action Status)
        $configChanged = @('hosted', 'dave', 'erin', 'rob' | Where-Object { $before[$_] -ne (Get-FileHash -LiteralPath (Join-Path $evidence "$_.json")).Hash }).Count
        $accountsChanged = (Test-Path -LiteralPath $accountsPath) -and (Get-Item -LiteralPath $accountsPath).LastWriteTimeUtc -ne $accountsBefore
        $stopped = @($status | Where-Object { $_ -match ': Stopped' }).Count -eq $status.Count
        $action = if ($stopped) { 'Start' } elseif ($configChanged -or $accountsChanged -or @($status | Where-Object { $_ -notmatch ': Running current source' }).Count) { 'Restart' } else { '' }
        if ($action) {
            & powershell -NoProfile -File $run -Action $action
            if ($LASTEXITCODE) { throw "run.ps1 -Mode Cloud -Action $action failed." }
        }
    }

    Invoke-Stage 'pointing the website at the owner API' {
        & powershell -NoProfile -File (Join-Path $projectRoot 'infra/cloud/deploy.ps1') -RefreshOwnerApi
        if ($LASTEXITCODE) { throw 'deploy.ps1 -RefreshOwnerApi failed.' }
    }

    Invoke-Stage 'verifying tunnels, services and the public website' {
        for ($attempt = 0; $attempt -lt 12; $attempt++) {
            & powershell -NoProfile -File $tunnels -Action Check | Out-Null
            if (!$LASTEXITCODE) { break }
            Start-Sleep -Seconds 5
        }
        & powershell -NoProfile -File $tunnels -Action Check
        if ($LASTEXITCODE) { throw 'A tunnel does not answer its application check.' }
        $status = @(& powershell -NoProfile -File $run -Action Status)
        $status
        if (@($status | Where-Object { $_ -notmatch ': Running current source' }).Count) { throw 'A cloud service is not running current source and config.' }
        $script:hello = Invoke-RestMethod -Uri "$($deployment.web_url)/api/hello" -TimeoutSec 60
        if (!$hello.runtime.source_sha256) { throw 'The website did not reach the owner API.' }
        Write-Output "Website reaches the owner API: revision $($hello.runtime.revision)"
    }

    $losAngeles = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, 'Pacific Standard Time')
    $record = @{ started_at_los_angeles = $losAngeles.ToString('yyyy-MM-dd HH:mm:ss'); addresses = Get-TunnelUrls
        web_url = $deployment.web_url; coordinator_url = $deployment.coordinator_url; source_revision = $hello.runtime.revision }
    [IO.File]::WriteAllText("$markerPath.tmp", ($record | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath "$markerPath.tmp" -Destination $markerPath -Force
    Write-Output "Cloud laptop side running and verified. Recorded in scratch/cloud-deployment/last-started.json."
    exit 0
} catch {
    Write-Output "FAILED while $stage`: $($_.Exception.Message)"
    exit 1
}

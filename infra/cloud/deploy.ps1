# Windows entry point for infra/cloud/deploy.sh, which owns all provisioning.
#   powershell -NoProfile -File infra/cloud/deploy.ps1 -Target All | Coordinator | Web
#   powershell -NoProfile -File infra/cloud/deploy.ps1 -RefreshOwnerApi
# -RefreshOwnerApi points the website at the current owner-API tunnel (scratch/cloud-deployment/tunnels.json)
# with the same image and pinned secrets: no build, no coordinator change.
param([ValidateSet('All', 'Coordinator', 'Web')][string]$Target, [switch]$RefreshOwnerApi)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$bash = @("$env:ProgramFiles\Git\bin\bash.exe", "${env:ProgramFiles(x86)}\Git\bin\bash.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (!$bash) { throw 'Git Bash is required (Git for Windows); deploy.sh owns the provisioning steps.' }
if ($RefreshOwnerApi) {
    $manifest = Join-Path $projectRoot 'scratch/cloud-deployment/tunnels.json'
    $owner = @(Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json) | ForEach-Object { $_ } | Where-Object Name -EQ 'owner' | Select-Object -First 1
    if (!$owner -or !$owner.Url) { throw 'No owner-API tunnel is recorded. Run infra/local/up.ps1 -Mode Cloud first.' }
    $arguments = @('refresh-owner-api', $owner.Url)
} elseif ($Target) {
    $arguments = @($Target.ToLower())
} else {
    throw 'Pass -Target All, Coordinator or Web, or -RefreshOwnerApi.'
}
Push-Location $projectRoot
try {
    & $bash 'infra/cloud/deploy.sh' @arguments
    if ($LASTEXITCODE) { throw "deploy.sh $($arguments -join ' ') failed (exit $LASTEXITCODE)." }
} finally { Pop-Location }

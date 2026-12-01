param(
    [switch]$RemoveVolumes,
    [switch]$Observability
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$composeFile = Join-Path $repoRoot 'compose.scale.yaml'
$arguments = @(
    'compose',
    '--project-name', $(if ($env:SCALE_PROJECT_NAME) { $env:SCALE_PROJECT_NAME } else { 'cinema-phase2-scale' }),
    '--file', $composeFile
)
if ($Observability) {
    $arguments += @('--file', (Join-Path $repoRoot 'compose.observability.yaml'))
}
$arguments += @('down', '--remove-orphans')
if ($RemoveVolumes) {
    $arguments += '--volumes'
}

$previousErrorPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    & docker @arguments
    $composeExitCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousErrorPreference
}
if ($composeExitCode -ne 0) {
    throw "docker compose down failed with exit code $composeExitCode"
}

if ($RemoveVolumes) {
    Write-Host 'Scale demo stopped and its selected data volumes were removed.'
} else {
    Write-Host 'Scale demo stopped; its data volumes were preserved.'
}

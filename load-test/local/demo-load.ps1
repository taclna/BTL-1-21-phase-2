# Live load demo.
#   prepare    start the stack, seed new fixtures (fresh tokens, 9 contention seats), warm up the JVMs
#   contention many users book the same seat; the database is checked afterwards
#   spike      normal -> overload -> normal read traffic
#   failover   kill API 2 under steady read traffic, then bring it back
#   restore    start API 2 again after an interrupted failover
#   stop       stop the stack and keep its volumes
# Buttons instead of commands: demo-ui.cmd
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('prepare', 'contention', 'spike', 'failover', 'restore', 'stop')]
    [string]$Action,
    # compose.demo.yaml lets each of the two APIs process 8 requests at once; more than 16 users
    # could receive 429 instead of the expected 409.
    [ValidateRange(2, 16)][int]$Users = 16,
    [int]$BaseRate = 200,
    [int]$SpikeRate = 2000,
    # nginx allows 1024 connections and a proxied request can use two, so stay well below 500.
    [ValidateRange(1, 450)][int]$MaxVUs = 400
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$results = Join-Path $repoRoot 'load-test\results'
$fixtures = Join-Path $results 'demo-fixtures.json'
$indexFile = Join-Path $results 'demo-contention-index.txt'
$nginxPort = if ($env:SCALE_NGINX_PORT) { $env:SCALE_NGINX_PORT } else { '8080' }
$grafanaPort = if ($env:GRAFANA_PORT) { $env:GRAFANA_PORT } else { '3000' }
$baseUrl = "http://127.0.0.1:$nginxPort"
$composeArguments = @('compose', '--project-name', 'cinema-load-demo')
foreach ($file in 'compose.scale.yaml', 'compose.observability.yaml', 'compose.demo.yaml') {
    $composeArguments += @('--file', (Join-Path $repoRoot $file))
}

function Invoke-Native {
    param([string]$Name, [string[]]$Arguments)
    # Native tools write progress to stderr; rely on the exit code only.
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $Name @Arguments
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) { throw "$Name failed with exit code $code" }
}

function Invoke-DemoCompose { Invoke-Native docker ($composeArguments + $args) }

function Get-K6Arguments {
    param([string]$Script, [hashtable]$Settings)
    $list = @('run')
    $Settings['BASE_URL'] = $baseUrl
    $Settings['FIXTURES'] = $fixtures
    foreach ($key in $Settings.Keys) { $list += @('-e', "$key=$($Settings[$key])") }
    return $list + "load-test/$Script"
}

function Assert-Prepared {
    if (-not (Test-Path -LiteralPath $fixtures)) { throw 'Run "demo-load.ps1 prepare" first.' }
}

function Restore-Api2 {
    Invoke-DemoCompose up --detach --no-build --wait --wait-timeout 240 api2
    # Resolve the upstream again in case the container came back with another address.
    Invoke-DemoCompose exec -T nginx nginx -s reload
}

# A terminal opened from an already running VS Code keeps the old PATH after k6 is installed.
$env:Path = (@($env:Path) + @('Machine', 'User' | ForEach-Object { [Environment]::GetEnvironmentVariable('Path', $_) })) -join ';'
foreach ($tool in 'docker', 'node', 'k6') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not in PATH" }
}

Push-Location $repoRoot
try {
    switch ($Action) {
        'prepare' {
            Invoke-DemoCompose up --detach --build --wait --wait-timeout 300
            $seed = @{
                BASE_URL = $baseUrl; FIXTURES = $fixtures; SEED_SCOPE = 'all'; VUS = '50'
                MOVIE_COUNT = '50'; DELETED_COUNT = '0'
                ADMIN_USERNAME = $(if ($env:DEMO_ADMIN_USERNAME) { $env:DEMO_ADMIN_USERNAME } else { 'admin' })
                ADMIN_PASSWORD = $(if ($env:DEMO_ADMIN_PASSWORD) { $env:DEMO_ADMIN_PASSWORD } else { 'demo-pass-1234' })
            }
            $saved = @{}
            foreach ($key in $seed.Keys) {
                $saved[$key] = [Environment]::GetEnvironmentVariable($key)
                [Environment]::SetEnvironmentVariable($key, $seed[$key])
            }
            try { Invoke-Native node @('load-test/seed.mjs') }
            finally { foreach ($key in $saved.Keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key]) } }
            Set-Content -LiteralPath $indexFile -Value '0' -Encoding ascii
            Write-Host 'Warming up both APIs...'
            # Long enough for the JIT compiler; a cold JVM makes the spike much slower than later runs.
            Invoke-Native k6 (Get-K6Arguments 'overload.js' @{
                PROFILE = 'steady'; RATE = 1000; WARMUP_SECONDS = 0; DURATION_SECONDS = 60; MAX_VUS = $MaxVUs })
            Write-Host "Ready. Grafana: http://127.0.0.1:$grafanaPort/d/cinema-load-demo"
            Write-Host 'Tokens last one hour: run prepare again shortly before presenting.'
        }
        'contention' {
            Assert-Prepared
            $index = 1 + [int](Get-Content -LiteralPath $indexFile)
            if ($index -gt 9) { throw 'All 9 contention seats are used. Run prepare again.' }
            Set-Content -LiteralPath $indexFile -Value $index -Encoding ascii
            Write-Host "$Users users book the same seat (seat $index of 9)..."
            Invoke-Native k6 (Get-K6Arguments 'contention.js' @{ VUS = $Users; CONTENTION_RUN_INDEX = $index })
            $data = Get-Content -LiteralPath $fixtures -Raw | ConvertFrom-Json
            $sql = Get-Content -LiteralPath (Join-Path $repoRoot 'load-test\verify-contention.sql') -Raw
            $rows = @($sql | & docker @composeArguments exec -T db psql -U cinema -d cinema -At -v ON_ERROR_STOP=1 `
                -v "showtime_id=$($data.contentionShowtimeId)" -v "seat_id=$($data.contentionSeatIds[$index - 1])")
            if ($LASTEXITCODE -ne 0 -or $rows.Count -ne 3) { throw 'Database check failed to run.' }
            Write-Host "k6:       1 booking created, $($Users - 1) rejected with 409 SEAT_ALREADY_BOOKED"
            Write-Host "Database: active_claims=$($rows[0]) confirmed_bookings=$($rows[1]) duplicate_groups=$($rows[2])"
            if (($rows -join ',') -ne '1,1,0') { throw 'Expected 1, 1, 0: the seat was not sold exactly once.' }
            Write-Host 'PASS: the seat was sold exactly once.'
        }
        'spike' {
            Assert-Prepared
            Invoke-Native k6 (Get-K6Arguments 'overload.js' @{
                PROFILE = 'spike'; BASE_RATE = $BaseRate; SPIKE_RATE = $SpikeRate; WARMUP_SECONDS = 0
                BEFORE_SECONDS = 30; SPIKE_SECONDS = 40; AFTER_SECONDS = 30; MAX_VUS = $MaxVUs })
        }
        'failover' {
            Assert-Prepared
            $k6Arguments = Get-K6Arguments 'overload.js' @{
                PROFILE = 'steady'; RATE = $BaseRate; WARMUP_SECONDS = 0; DURATION_SECONDS = 75; MAX_VUS = $MaxVUs }
            $quoted = $k6Arguments | ForEach-Object { '"' + $_ + '"' }
            $load = Start-Process -FilePath (Get-Command k6).Source -ArgumentList $quoted -NoNewWindow -PassThru
            $null = $load.Handle # keeps ExitCode readable after the process ends
            try {
                Start-Sleep -Seconds 25
                Write-Host "`n>>> Killing API 2 <<<"
                Invoke-DemoCompose kill api2
                $load.WaitForExit()
                if ($load.ExitCode -ne 0) { throw "k6 failed with exit code $($load.ExitCode)" }
            } finally {
                if (-not $load.HasExited) { $load.Kill() }
                Write-Host 'Bringing API 2 back...'
                Restore-Api2
            }
        }
        'restore' { Restore-Api2 }
        'stop' { Invoke-DemoCompose down }
    }
} finally {
    Pop-Location
}

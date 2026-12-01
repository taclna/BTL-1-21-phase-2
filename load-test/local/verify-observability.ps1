param(
    [int]$TimeoutSeconds = 90,
    [switch]$IncludeIdempotency
)

$ErrorActionPreference = 'Stop'
$prometheusPort = if ($env:PROMETHEUS_PORT) { $env:PROMETHEUS_PORT } else { '9090' }
$grafanaPort = if ($env:GRAFANA_PORT) { $env:GRAFANA_PORT } else { '3000' }
$nginxPort = if ($env:SCALE_NGINX_PORT) { $env:SCALE_NGINX_PORT } else { '8080' }
$prometheusUrl = "http://127.0.0.1:$prometheusPort"
$grafanaUrl = "http://127.0.0.1:$grafanaPort"

function Get-PrometheusResult([string]$Query) {
    $encoded = [uri]::EscapeDataString($Query)
    $response = Invoke-RestMethod -Uri "$prometheusUrl/api/v1/query?query=$encoded" -TimeoutSec 5
    if ($response.status -ne 'success') { throw "Prometheus query failed: $Query" }
    return $response.data.result
}

# Exercise both instances so HTTP buckets exist even on a fresh database.
1..8 | ForEach-Object {
    Invoke-WebRequest -Uri "http://127.0.0.1:$nginxPort/api/v1/movies?page=1&pageSize=20&verify=$_" `
        -TimeoutSec 5 -UseBasicParsing | Out-Null
}

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$ready = $false
while ((Get-Date) -lt $deadline) {
    # Keep traffic flowing across scrape boundaries so rate() and p95 have data.
    1..4 | ForEach-Object {
        Invoke-WebRequest -Uri "http://127.0.0.1:$nginxPort/api/v1/movies?page=1&pageSize=20&sample=$_" `
            -TimeoutSec 5 -UseBasicParsing | Out-Null
    }
    $targets = @(Get-PrometheusResult 'up{job="cinema-api"}')
    $healthy = @($targets | Where-Object { [double]$_.value[1] -eq 1 })
    $instances = @($healthy | ForEach-Object { $_.metric.instance } | Sort-Object -Unique)
    $buckets = @(Get-PrometheusResult 'count by (instance) (http_server_requests_seconds_bucket{job="cinema-api",uri="/api/v1/movies"})')
    $p95 = @(Get-PrometheusResult 'histogram_quantile(0.95, sum by (le) (rate(http_server_requests_seconds_bucket{job="cinema-api",uri="/api/v1/movies"}[1m])))')
    $finiteP95 = $p95.Count -eq 1 -and -not [double]::IsNaN([double]$p95[0].value[1]) -and -not [double]::IsInfinity([double]$p95[0].value[1])
    if ($instances.Count -eq 2 -and $instances -contains 'api1' -and $instances -contains 'api2' -and $buckets.Count -eq 2 -and $finiteP95) {
        $ready = $true
        break
    }
    Start-Sleep -Seconds 2
}
if (-not $ready) { throw 'Expected two healthy targets, HTTP histogram buckets on both instances and a finite movie p95.' }

$requiredMetrics = @('jvm_memory_used_bytes', 'hikaricp_connections_max', 'booking_creation_total', 'booking_seat_conflict_total')
if ($IncludeIdempotency) {
    $requiredMetrics += @('booking_idempotency_total', 'booking_idempotency_replayed_total', 'booking_idempotency_reused_total')
}
foreach ($metric in $requiredMetrics) {
    $samples = @(Get-PrometheusResult "count by (instance) ($metric{job=`"cinema-api`"})")
    if ($samples.Count -ne 2) { throw "Expected $metric on both instances." }
}

$health = Invoke-RestMethod -Uri "$grafanaUrl/api/health" -TimeoutSec 5
if ($health.database -ne 'ok') { throw 'Grafana database is not ready.' }
$username = if ($env:GRAFANA_ADMIN_USER) { $env:GRAFANA_ADMIN_USER } else { 'admin' }
$password = if ($env:GRAFANA_ADMIN_PASSWORD) { $env:GRAFANA_ADMIN_PASSWORD } else { 'cinema-local-1234' }
$credentials = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("${username}:$password"))
$headers = @{ Authorization = "Basic $credentials" }
$source = Invoke-RestMethod -Uri "$grafanaUrl/api/datasources/uid/cinema-prometheus" -Headers $headers -TimeoutSec 5
if ($source.url -ne 'http://prometheus:9090') { throw 'Grafana datasource has an unexpected URL.' }
$dashboard = Invoke-RestMethod -Uri "$grafanaUrl/api/dashboards/uid/cinema-phase2" -Headers $headers -TimeoutSec 5
if ($dashboard.dashboard.panels.Count -lt 10) { throw 'Provisioned Cinema dashboard is missing panels.' }

Write-Host 'Observability verification passed: two scrape targets, HTTP histograms and p95, JVM/Hikari/booking metrics, Grafana datasource and dashboard.'

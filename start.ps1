# Start the stack on free host ports (Windows PowerShell / PowerShell 7).
#   .\start.ps1             pick free ports, write them to .env, docker compose up -d --build
#   .\start.ps1 -NoBuild    without rebuilding the image
# If script execution is blocked: powershell -ExecutionPolicy Bypass -File .\start.ps1
# Preferred ports: API 8000, UI 8501, MongoDB 27017 (or the values already in .env).
param([switch]$NoBuild)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$envFile = Join-Path $PSScriptRoot '.env'
if (-not (Test-Path $envFile)) {
    if (Test-Path '.env.example') { Copy-Item '.env.example' $envFile } else { New-Item $envFile -ItemType File | Out-Null }
}

function Get-EnvValue([string]$key) {
    $line = Get-Content $envFile | Where-Object { $_ -match "^$key=" } | Select-Object -Last 1
    if ($line) { return ($line -split '=', 2)[1].Trim() } else { return $null }
}
function Set-EnvValue([string]$key, [string]$value) {
    $lines = @(Get-Content $envFile)
    if ($lines -match "^$key=") { $lines = $lines -replace "^$key=.*", "$key=$value" } else { $lines += "$key=$value" }
    [System.IO.File]::WriteAllLines($envFile, [string[]]$lines)   # UTF-8 without BOM
}
function Test-PortFree([int]$port) {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any, $port)
    try { $listener.Start(); return $true } catch { return $false } finally { $listener.Stop() }
}
function Get-FreePort([int]$start) {
    for ($p = $start; $p -lt $start + 200; $p++) { if (Test-PortFree $p) { return $p } }
    throw "no free port found from $start"
}

$running = docker compose ps -q --status running api 2>$null
if ($running) {
    Write-Host 'stack is already running, keeping its ports'
} else {
    foreach ($spec in @(@('API_PORT', 8000), @('UI_PORT', 8501), @('MONGO_PORT', 27017))) {
        $key = $spec[0]; $want = Get-EnvValue $key
        if (-not $want) { $want = $spec[1] }
        $got = Get-FreePort ([int]$want)
        if ($got -ne [int]$want) { Write-Host "port $want is in use, using $got for $key" }
        Set-EnvValue $key $got
    }
}

if ($NoBuild) { docker compose up -d } else { docker compose up -d --build }
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host ''
Write-Host "Web UI:   http://localhost:$(Get-EnvValue 'UI_PORT')"
Write-Host "REST API: http://localhost:$(Get-EnvValue 'API_PORT')/docs"
Write-Host "MongoDB:  mongodb://localhost:$(Get-EnvValue 'MONGO_PORT')"

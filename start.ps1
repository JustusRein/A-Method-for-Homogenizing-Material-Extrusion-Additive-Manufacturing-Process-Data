# Start the stack on free host ports (Windows PowerShell / PowerShell 7).
#   .\start.ps1             pick free ports, write them to .env, docker compose up -d --build
#   .\start.ps1 -NoBuild    without rebuilding the image
# If script execution is blocked: powershell -ExecutionPolicy Bypass -File .\start.ps1
# Preferred ports: API 47800, UI 47801, MongoDB 47817 (or the values already in .env).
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
    # Only loopback is used: no listener on a network interface, so Windows shows no firewall prompt.
    # 1) does anything answer on 127.0.0.1:port?  2) can the port be bound on 127.0.0.1?
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        if ($client.ConnectAsync('127.0.0.1', $port).Wait(300) -and $client.Connected) { return $false }
    } catch { } finally { $client.Dispose() }
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
    try { $listener.Start(); return $true } catch { return $false } finally { $listener.Stop() }
}
$taken = [System.Collections.Generic.List[int]]@(47800, 47801, 47817)   # preferred ports of the other services
function Get-FreePort([int]$start) {
    for ($p = $start; $p -lt $start + 200; $p++) {
        if ($p -ne $start -and $taken.Contains($p)) { continue }
        if (Test-PortFree $p) { return $p }
    }
    throw "no free port found from $start"
}

$running = docker compose ps -q --status running api 2>$null
if ($running) {
    Write-Host 'stack is already running, keeping its ports'
} else {
    foreach ($spec in @(@('API_PORT', 47800), @('UI_PORT', 47801), @('MONGO_PORT', 47817))) {
        $key = $spec[0]; $want = Get-EnvValue $key
        if (-not $want) { $want = $spec[1] }
        $got = Get-FreePort ([int]$want)
        $taken.Add($got)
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

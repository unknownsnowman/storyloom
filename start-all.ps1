# Launch the local TypeScript analysis version of WenMo on Windows.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$infra = Join-Path (Split-Path -Parent $root) 'novel-agent-infra'
$analysis = Join-Path $root 'analysis-service'
$desktop = Join-Path $root 'electron'
$rootConfig = Join-Path $root '.env'
$analysisConfig = Join-Path $analysis '.env'
$python = Join-Path $root '.venv\Scripts\python.exe'
$node = (Get-Command node.exe -ErrorAction Stop).Source
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$apiBase = 'http://127.0.0.1:8760'
$owned = @()
$exitCode = 0
$originalPythonPath = $env:PYTHONPATH
$originalApiBase = $env:WENMO_API_BASE

function Test-Port([int] $Port) {
    $socket = New-Object System.Net.Sockets.TcpClient
    try {
        $socket.Connect('127.0.0.1', $Port)
        return $true
    } catch {
        return $false
    } finally {
        $socket.Dispose()
    }
}

function Wait-Ready([string] $Name, [scriptblock] $Probe, [int] $Seconds, $Process = $null) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        if ($Process -and $Process.HasExited) { throw "$Name exited with code $($Process.ExitCode)." }
        if (& $Probe) { return }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$Name did not become ready within $Seconds seconds."
}

function Start-ServiceProcess([string] $File, [string[]] $Arguments, [string] $Directory, [string] $Name) {
    Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $Directory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logs "$Name.log") `
        -RedirectStandardError (Join-Path $logs "$Name.err.log")
}

function Install-IfMissing([string] $Directory, [string] $Dependency) {
    if (Test-Path -LiteralPath (Join-Path $Directory "node_modules\$Dependency")) { return }
    Push-Location -LiteralPath $Directory
    try {
        & $npm ci
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed in $Directory." }
    } finally {
        Pop-Location
    }
}

try {
    foreach ($required in @($rootConfig, $analysisConfig, $python, (Join-Path $infra 'docker-compose.yml'))) {
        if (-not (Test-Path -LiteralPath $required)) { throw "Missing $required. Complete the local setup in README.md first." }
    }

    $analysisBase = & $node "--env-file=$rootConfig" -p "process.env.ANALYSIS_SERVICE_URL || ''"
    if ($LASTEXITCODE -ne 0 -or $analysisBase -notmatch '^http://127\.0\.0\.1:([0-9]{1,5})/?$') {
        throw 'Set ANALYSIS_SERVICE_URL to http://127.0.0.1:<port> in the root .env.'
    }
    $analysisPort = [int] $Matches[1]
    $configuredPort = & $node "--env-file=$analysisConfig" -p "process.env.ANALYSIS_SERVICE_PORT || '8763'"
    if ($LASTEXITCODE -ne 0 -or $analysisPort -lt 1 -or $analysisPort -gt 65535 -or
        $analysisPort -eq 8760 -or $configuredPort -ne "$analysisPort") {
        throw 'The analysis service port must match in both .env files and differ from 8760.'
    }
    $analysisBase = "http://127.0.0.1:$analysisPort"
    $logs = Join-Path $root "scratch\start-all-$PID"
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    Write-Host "[WenMo] Service logs: $logs"

    $dockerCommand = Get-Command docker.exe -ErrorAction SilentlyContinue
    $docker = if ($dockerCommand) { $dockerCommand.Source }
    $dockerDesktop = $null
    foreach ($installation in @(
        (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop'),
        (Join-Path $env:ProgramFiles 'Docker\Docker')
    )) {
        $candidate = Join-Path $installation 'resources\bin\docker.exe'
        if (-not $docker -and (Test-Path -LiteralPath $candidate -ErrorAction SilentlyContinue)) { $docker = $candidate }
        $candidate = Join-Path $installation 'Docker Desktop.exe'
        if (Test-Path -LiteralPath $candidate -ErrorAction SilentlyContinue) { $dockerDesktop = $candidate }
    }
    if (-not $docker) { throw 'Docker Desktop was not found.' }
    $dockerReady = {
        $ErrorActionPreference = 'Continue'
        & $docker info --format '{{.OSType}}' 2>$null | Out-Null
        $LASTEXITCODE -eq 0
    }
    if (-not (& $dockerReady)) {
        if (-not $dockerDesktop) { throw 'Start Docker Desktop and run this script again.' }
        Write-Host '[WenMo] Starting Docker Desktop...'
        Start-Process -FilePath $dockerDesktop -WindowStyle Hidden
        Wait-Ready 'Docker Desktop' $dockerReady 90
    }
    Write-Host '[WenMo] Starting PostgreSQL...'
    Push-Location -LiteralPath $infra
    try {
        & $docker compose up -d --wait --wait-timeout 120 db
        if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL could not be started by Docker Compose.' }
    } finally {
        Pop-Location
    }

    $analysisReady = {
        # The root token is kept inside Node, never in command arguments or output.
        & $node "--env-file=$rootConfig" -e "const t=process.env.ANALYSIS_SERVICE_TOKEN;if(!t)process.exit(1);fetch(process.argv[1]+'/healthz',{headers:{Authorization:'Bearer '+t},signal:AbortSignal.timeout(3500)}).then(async r=>process.exit(r.ok&&(await r.json()).status==='ok'?0:1)).catch(()=>process.exit(1));" $analysisBase
        $LASTEXITCODE -eq 0
    }
    if (Test-Port $analysisPort) {
        if (-not (& $analysisReady)) { throw "Port $analysisPort is occupied, but WenMo analysis health check failed." }
        Write-Host "[WenMo] Reusing analysis service on $analysisPort."
    } else {
        Install-IfMissing $analysis 'pg'
        Write-Host "[WenMo] Starting TypeScript analysis service on $analysisPort..."
        $process = Start-ServiceProcess $node @('--env-file=.env', 'src/server.ts') $analysis 'analysis'
        $owned += $process
        Wait-Ready 'TypeScript analysis service' $analysisReady 25 $process
    }

    $apiReady = {
        try {
            $reply = Invoke-RestMethod -Uri "$apiBase/healthz" -TimeoutSec 2
            $reply.status -eq 'ok' -and [bool] $reply.version -and [bool] $reply.env
        } catch { $false }
    }
    if (Test-Port 8760) {
        if (-not (& $apiReady)) { throw 'Port 8760 is occupied, but WenMo API health check failed.' }
        Write-Host '[WenMo] Reusing Python API on 8760.'
    } else {
        Write-Host '[WenMo] Starting Python API on 8760...'
        $env:PYTHONPATH = Join-Path $root 'src'
        $process = Start-ServiceProcess $python @('-u', '-m', 'wenmo.api') $root 'api'
        $owned += $process
        Wait-Ready 'Python API' $apiReady 35 $process
    }

    Install-IfMissing $desktop 'electron'
    $env:WENMO_API_BASE = $apiBase
    Write-Host '[WenMo] Opening the desktop app...'
    Push-Location -LiteralPath $desktop
    try {
        & $npm start
        if ($LASTEXITCODE -ne 0) { throw "Electron exited with code $LASTEXITCODE." }
    } finally {
        Pop-Location
    }
} catch {
    [Console]::Error.WriteLine("[WenMo] $($_.Exception.Message)")
    $exitCode = 1
} finally {
    for ($index = $owned.Count - 1; $index -ge 0; $index--) {
        $process = $owned[$index]
        if (-not $process.HasExited) { Stop-Process -InputObject $process -ErrorAction SilentlyContinue }
    }
    $env:PYTHONPATH = $originalPythonPath
    $env:WENMO_API_BASE = $originalApiBase
}
exit $exitCode

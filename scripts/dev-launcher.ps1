<#
.SYNOPSIS
    One-click local development launcher for NexusB2B AI Marketplace.
.DESCRIPTION
    Validates Python, Node.js, PostgreSQL, .env configuration, dependencies,
    Alembic migrations, and ports 8000/5173; starts FastAPI (Uvicorn --reload)
    and React/Vite (HMR); waits until both respond; opens http://localhost:5173.
#>
param(
    [switch]$NoBrowser,
    [switch]$Headless
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RepoRoot ".env"
$PidDir = Join-Path $RepoRoot ".dev-pids"
$PidFile = Join-Path $PidDir "servers.json"

$BackendPort = 8000
$FrontendPort = 5173
$BackendHealthUrl = "http://127.0.0.1:$BackendPort/api/v1/health"
$FrontendProbeUrl = "http://127.0.0.1:$FrontendPort"
$FrontendUrl = "http://localhost:$FrontendPort"
$DocsUrl = "http://localhost:$BackendPort/docs"

function Write-Step([string]$Message) {
    Write-Host "[*] $Message" -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host "[OK] $Message" -ForegroundColor Green
}

function Write-Fail([string]$Title, [string[]]$Steps) {
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Red
    Write-Host "  STARTUP FAILED: $Title" -ForegroundColor Red
    Write-Host "============================================================" -ForegroundColor Red
    foreach ($step in $Steps) {
        Write-Host "  - $step" -ForegroundColor Yellow
    }
    Write-Host ""
}

function Ensure-NodeOnPath {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        $portableNode = Join-Path $env:LOCALAPPDATA "Programs\nodejs"
        if (Test-Path (Join-Path $portableNode "node.exe")) {
            $env:PATH = "$portableNode;$env:PATH"
        }
    }
}

function Get-ListeningPortInfo([int]$Port) {
    try {
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            $first = $conns | Select-Object -First 1
            $proc = Get-Process -Id $first.OwningProcess -ErrorAction SilentlyContinue
            return [pscustomobject]@{
                Port = $Port
                Pid = $first.OwningProcess
                ProcessName = if ($proc) { $proc.ProcessName } else { "unknown" }
            }
        }
    } catch {
        # Fallback to TCP connect probe if Get-NetTCPConnection is unavailable
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
            if ($iar.AsyncWaitHandle.WaitOne(300, $false)) {
                $client.EndConnect($iar)
                $client.Close()
                return [pscustomobject]@{ Port = $Port; Pid = 0; ProcessName = "unknown" }
            }
            $client.Close()
        } catch {}
    }
    return $null
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Blue
Write-Host "  NexusB2B AI Marketplace - Local Development Launcher" -ForegroundColor Blue
Write-Host "============================================================" -ForegroundColor Blue
Write-Host "  Repository: $RepoRoot"
Write-Host ""

# 1. Check Python virtual environment
Write-Step "Checking Python virtual environment..."
if (-not (Test-Path $VenvPython)) {
    Write-Fail "Backend Python virtual environment not found" @(
        "Expected: $VenvPython",
        "Run these commands from the repository root:",
        "  cd backend",
        "  python -m venv .venv",
        "  .\.venv\Scripts\pip install -r requirements.txt"
    )
    exit 1
}
$pyVer = (& $VenvPython --version 2>&1) -join " "
Write-Ok "Python ready ($pyVer)"

# 2. Check Node.js & npm
Write-Step "Checking Node.js and npm..."
Ensure-NodeOnPath
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
$npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $nodeCmd -or -not $npmCmd) {
    Write-Fail "Node.js / npm not found on PATH" @(
        "Install Node.js 20+ (LTS recommended) and ensure node/npm are on PATH.",
        "If installed under %LOCALAPPDATA%\Programs\nodejs, restart your terminal or add it to User PATH."
    )
    exit 1
}
$nodeVer = (& node -v 2>&1) -join " "
$npmVer = (& npm.cmd -v 2>&1) -join " "
Write-Ok "Node.js $nodeVer and npm $npmVer ready"

# 3. Check frontend dependencies
Write-Step "Checking frontend dependencies..."
if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    Write-Fail "Frontend dependencies (frontend\node_modules) are missing" @(
        "Install frontend dependencies by running:",
        "  cd frontend",
        "  npm install"
    )
    exit 1
}
Write-Ok "Frontend dependencies installed"

# 4. Check .env file
Write-Step "Checking .env configuration..."
if (-not (Test-Path $EnvFile)) {
    Write-Fail "Missing .env file in repository root" @(
        "Copy .env.example to .env and configure your local PostgreSQL DATABASE_URL and JWT_SECRET_KEY:",
        "  copy .env.example .env",
        "See docs\LOCAL_DEV_GUIDE.md for complete setup instructions."
    )
    exit 1
}
Write-Ok ".env file found"

# 5. Validate backend dependencies, env vars, PostgreSQL connectivity, and migrations
Write-Step "Verifying backend packages, environment variables, and PostgreSQL connectivity..."
$preflightPy = Join-Path $BackendDir "scripts\dev_preflight.py"
$prevErrAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$preflightOut = (& $VenvPython $preflightPy 2>&1) -join "`n"
$preflightCode = $LASTEXITCODE
$ErrorActionPreference = $prevErrAction

if ($preflightCode -ne 0) {
    if ($preflightOut -match "MISSING_PACKAGES:(.+)") {
        Write-Fail "Missing backend Python packages: $($Matches[1])" @(
            "Reinstall backend dependencies:",
            "  cd backend",
            "  .\.venv\Scripts\pip install -r requirements.txt"
        )
    } elseif ($preflightOut -match "BAD_ENV:(.+)") {
        Write-Fail "Environment configuration error" @(
            $Matches[1],
            "Edit .env in the repository root and verify DATABASE_URL, JWT_SECRET_KEY, and VITE_API_BASE_URL."
        )
    } elseif ($preflightOut -match "TEST_DB_COLLISION:(.+)") {
        Write-Fail "Unsafe DATABASE_URL configuration" @(
            $Matches[1],
            "Keep DATABASE_URL pointed at b2b_ai_marketplace_dev and TEST_DATABASE_URL at b2b_ai_marketplace_test."
        )
    } elseif ($preflightOut -match "DB_CONNECT_ERROR:(.+)") {
        Write-Fail "Cannot connect to local PostgreSQL development database ($($Matches[1]))" @(
            "Confirm the PostgreSQL Windows service is running (services.msc -> postgresql-x64-*).",
            "Confirm DATABASE_URL in .env has the correct host, port (5432), database name, and credentials.",
            "Verify PostgreSQL accepts connections on localhost:5432."
        )
    } else {
        Write-Fail "Backend preflight check failed" @($preflightOut)
    }
    exit 1
}

$okParts = ($preflightOut -replace "^.*OK:", "").Trim().Split(":")
$DbName = $okParts[0]
$CurrentRev = $okParts[1]
$UsersCount = [int]$okParts[2]
$ProductsCount = [int]$okParts[3]
Write-Ok "PostgreSQL connected to '$DbName' (alembic=$CurrentRev, users=$UsersCount, products=$ProductsCount)"

# 6. Ensure Alembic migrations are up to date (safe, additive only - never resets or seeds)
Write-Step "Checking Alembic migrations on '$DbName'..."
Push-Location $BackendDir
try {
    $prevErr = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $headsOut = (& $VenvPython -m alembic heads 2>&1) -join "`n"
    $headsExit = $LASTEXITCODE
    $ErrorActionPreference = $prevErr
    if ($headsExit -ne 0) {
        Write-Fail "Failed to inspect Alembic migration heads" @($headsOut)
        exit 1
    }
    if ($CurrentRev -eq "none" -or $headsOut -notmatch [regex]::Escape($CurrentRev)) {
        Write-Step "Applying pending Alembic migrations (alembic upgrade head)..."
        $prevErr = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $VenvPython -m alembic upgrade head
        $upgExit = $LASTEXITCODE
        $ErrorActionPreference = $prevErr
        if ($upgExit -ne 0) {
            Write-Fail "Alembic migration failed" @(
                "Check PostgreSQL logs and run 'cd backend && .\.venv\Scripts\alembic.exe upgrade head' manually."
            )
            exit 1
        }
        Write-Ok "Alembic migrations applied cleanly"
    } else {
        Write-Ok "Alembic migrations already at head ($CurrentRev)"
    }
} finally {
    Pop-Location
}

# 7. Check if ports 8000 or 5173 are already occupied
Write-Step "Checking ports $BackendPort and $FrontendPort..."
$busyPorts = @()
foreach ($p in @($BackendPort, $FrontendPort)) {
    $info = Get-ListeningPortInfo -Port $p
    if ($null -ne $info) {
        $busyPorts += $info
    }
}
if ($busyPorts.Count -gt 0) {
    $details = @()
    foreach ($b in $busyPorts) {
        $details += "Port $($b.Port) is already in use by '$($b.ProcessName)' (PID $($b.Pid))."
    }
    $details += "If the marketplace servers are already running, run 'stop-dev.bat' first or open $FrontendUrl."
    $details += "Otherwise stop the conflicting process using the occupied port and re-run 'start-dev.bat'."
    Write-Fail "Required development port is already occupied" $details
    exit 1
}
Write-Ok "Ports $BackendPort and $FrontendPort are available"

# 8. Start FastAPI (Uvicorn --reload) and React/Vite (HMR)
New-Item -ItemType Directory -Path $PidDir -Force | Out-Null

Write-Step "Starting FastAPI backend with auto-reload on http://localhost:$BackendPort ..."
if ($Headless) {
    $beLog = Join-Path $PidDir "backend-dev.log"
    $beErr = Join-Path $PidDir "backend-dev.err.log"
    $beProc = Start-Process -FilePath $VenvPython `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--reload", "--reload-dir", "app", "--host", "127.0.0.1", "--port", "$BackendPort", "--no-proxy-headers" `
        -WorkingDirectory $BackendDir `
        -RedirectStandardOutput $beLog `
        -RedirectStandardError $beErr `
        -WindowStyle Hidden `
        -PassThru
} else {
    $beScript = Join-Path $PSScriptRoot "run-backend.cmd"
    $beProc = Start-Process -FilePath "cmd.exe" `
        -ArgumentList "/c", "`"$beScript`"" `
        -WorkingDirectory $BackendDir `
        -PassThru
}

Write-Step "Starting React/Vite frontend with hot reload on $FrontendUrl ..."
if ($Headless) {
    $feLog = Join-Path $PidDir "frontend-dev.log"
    $feErr = Join-Path $PidDir "frontend-dev.err.log"
    $feProc = Start-Process -FilePath $npmCmd.Source `
        -ArgumentList "run", "dev", "--", "--host", "127.0.0.1", "--port", "$FrontendPort" `
        -WorkingDirectory $FrontendDir `
        -RedirectStandardOutput $feLog `
        -RedirectStandardError $feErr `
        -WindowStyle Hidden `
        -PassThru
} else {
    $feScript = Join-Path $PSScriptRoot "run-frontend.cmd"
    $feProc = Start-Process -FilePath "cmd.exe" `
        -ArgumentList "/c", "`"$feScript`"" `
        -WorkingDirectory $FrontendDir `
        -PassThru
}

$pidPayload = [pscustomobject]@{
    backendPid = $beProc.Id
    frontendPid = $feProc.Id
    startedAt = (Get-Date).ToString("o")
    backendUrl = "http://localhost:$BackendPort"
    frontendUrl = $FrontendUrl
    database = $DbName
}
$pidPayload | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# 9. Wait until both servers respond successfully
Write-Step "Waiting for FastAPI backend and React/Vite frontend to become ready..."
$backendReady = $false
$frontendReady = $false
$maxAttempts = 60

for ($i = 1; $i -le $maxAttempts; $i++) {
    if ($beProc.HasExited) {
        & (Join-Path $PSScriptRoot "dev-stop.ps1") -Quiet
        Write-Fail "FastAPI backend exited unexpectedly during startup" @(
            "Inspect backend logs or run manually: cd backend && .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port $BackendPort --no-proxy-headers"
        )
        exit 1
    }
    if ($feProc.HasExited) {
        & (Join-Path $PSScriptRoot "dev-stop.ps1") -Quiet
        Write-Fail "React/Vite frontend exited unexpectedly during startup" @(
            "Inspect frontend logs or run manually: cd frontend && npm run dev -- --host localhost --port $FrontendPort"
        )
        exit 1
    }

    if (-not $backendReady) {
        try {
            $resp = Invoke-WebRequest -Uri $BackendHealthUrl -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200 -and $resp.Content -match '"status"\s*:\s*"ok"') {
                $backendReady = $true
                Write-Ok "FastAPI backend is healthy at http://localhost:$BackendPort"
            }
        } catch {}
    }

    if (-not $frontendReady) {
        try {
            $feResp = Invoke-WebRequest -Uri $FrontendProbeUrl -UseBasicParsing -TimeoutSec 2
            if ($feResp.StatusCode -eq 200) {
                $frontendReady = $true
                Write-Ok "React/Vite frontend is live at $FrontendUrl"
            }
        } catch {}
    }

    if ($backendReady -and $frontendReady) {
        break
    }
    Start-Sleep -Milliseconds 750
}

if (-not ($backendReady -and $frontendReady)) {
    & (Join-Path $PSScriptRoot "dev-stop.ps1") -Quiet
    Write-Fail "Timed out waiting for development servers to respond" @(
        "Backend ready: $backendReady ($BackendHealthUrl)",
        "Frontend ready: $frontendReady ($FrontendUrl)",
        "Check firewall/antivirus settings or run the servers manually to inspect output."
    )
    exit 1
}

# 10. Open default browser automatically
if (-not $NoBrowser) {
    Write-Step "Opening $FrontendUrl in your default browser..."
    Start-Process $FrontendUrl
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  NexusB2B AI Marketplace is LIVE!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Frontend:          $FrontendUrl" -ForegroundColor White
Write-Host "  Backend API:       http://localhost:$BackendPort" -ForegroundColor White
Write-Host "  API Documentation: $DocsUrl" -ForegroundColor White
Write-Host "  Database:          $DbName (persistent local dev DB)" -ForegroundColor White
Write-Host "  Hot Reload:        Enabled (Vite HMR + Uvicorn --reload)" -ForegroundColor White
Write-Host ""
if ($UsersCount -eq 0 -and $ProductsCount -eq 0) {
    Write-Host "  Tip: Your dev database has no demo accounts/products yet." -ForegroundColor Yellow
    Write-Host "       Run 'seed-demo.bat' once to load sample data safely." -ForegroundColor Yellow
    Write-Host ""
}
Write-Host "  To stop both servers cleanly, double-click 'stop-dev.bat'." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Green
Write-Host ""
exit 0

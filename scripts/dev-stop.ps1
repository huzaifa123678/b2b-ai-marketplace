<#
.SYNOPSIS
    Cleanly stops local FastAPI and React/Vite development servers started by start-dev.bat.
#>
param(
    [switch]$Quiet
)

$ErrorActionPreference = "SilentlyContinue"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PidDir = Join-Path $RepoRoot ".dev-pids"
$PidFile = Join-Path $PidDir "servers.json"

function Stop-ProcessTree([int]$ProcessId, [string]$Label) {
    if ($ProcessId -le 0) { return }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -ne $proc) {
        & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
        if (-not $Quiet) {
            Write-Host "[OK] Stopped $Label (PID $ProcessId)" -ForegroundColor Green
        }
    }
}

$stoppedAny = $false

if (Test-Path $PidFile) {
    try {
        $data = Get-Content -Path $PidFile -Raw | ConvertFrom-Json
        if ($data.backendPid) {
            Stop-ProcessTree -ProcessId ([int]$data.backendPid) -Label "FastAPI backend"
            $stoppedAny = $true
        }
        if ($data.frontendPid) {
            Stop-ProcessTree -ProcessId ([int]$data.frontendPid) -Label "React/Vite frontend"
            $stoppedAny = $true
        }
    } catch {}
    Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
}

# Also safely stop any lingering project uvicorn/vite listener specifically on ports 8000 / 5173
foreach ($port in @(8000, 5173)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($conn in $conns) {
        $procInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $($conn.OwningProcess)" -ErrorAction SilentlyContinue
        if ($procInfo -and ($procInfo.CommandLine -match "app\.main:app|b2b-ai-marketplace|vite")) {
            Stop-ProcessTree -ProcessId ([int]$conn.OwningProcess) -Label "Project listener on port $port"
            $stoppedAny = $true
        }
    }
}

if (-not $Quiet) {
    if ($stoppedAny) {
        Write-Host ""
        Write-Host "Development servers stopped cleanly." -ForegroundColor Cyan
    } else {
        Write-Host "No running NexusB2B development servers were found." -ForegroundColor Yellow
    }
}
exit 0

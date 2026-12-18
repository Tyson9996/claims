# KP Claims Advisor - AGENT VERSION (shared / portable)
# Default ports: Backend :8003  |  Frontend :5177
# On a shared server, pick your own ports so you never share a backend with someone else:
#   .\start-agent.ps1 -BackendPort 8013 -FrontendPort 5187
# Requires: Python 3.13+ and Node.js LTS on PATH.
param(
  [int]$BackendPort  = 8003,
  [int]$FrontendPort = 5177
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

Write-Host ""
Write-Host "  KP Claims Advisor - AGENT VERSION" -ForegroundColor Magenta
Write-Host "  Backend :$BackendPort  |  Frontend :$FrontendPort" -ForegroundColor DarkGray
Write-Host ""

# Sanity: required tools must be on PATH
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
  Write-Host "ERROR: 'python' not found on PATH. Install Python 3.13+ and retry." -ForegroundColor Red; exit 1
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
  Write-Host "ERROR: 'npm' not found on PATH. Install Node.js LTS and retry." -ForegroundColor Red; exit 1
}

# Free the ports first, so re-running this script never stacks a second copy on top of the first.
# Only YOUR processes (same Windows session) are stopped. If another session already holds a port,
# stop and ask for different ports instead of silently sharing it.
$mySession = (Get-Process -Id $PID).SessionId

# Stop a process AND everything it spawned. uvicorn --reload / multiprocessing leaves a worker child
# holding the socket, so stopping only the listener can leave the OLD server still answering.
function Stop-ProcessTree([int]$rootId) {
  $all = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
  $ids = New-Object System.Collections.Generic.List[int]
  $queue = New-Object System.Collections.Generic.Queue[int]
  $queue.Enqueue($rootId)
  while ($queue.Count -gt 0) {
    $cur = $queue.Dequeue(); $ids.Add($cur)
    foreach ($c in ($all | Where-Object { $_.ParentProcessId -eq $cur })) { $queue.Enqueue([int]$c.ProcessId) }
  }
  foreach ($id in $ids) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
}

foreach ($port in @($BackendPort, $FrontendPort)) {
  $owners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique
  foreach ($procId in $owners) {
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if (-not $p) { Stop-ProcessTree $procId; continue }   # listener already gone - clear orphaned workers
    if ($p.SessionId -ne $mySession) {
      Write-Host "ERROR: port $port is in use by another Windows session (process $procId)." -ForegroundColor Red
      Write-Host "       Pick other ports, e.g. .\start-agent.ps1 -BackendPort 8013 -FrontendPort 5187" -ForegroundColor Red
      exit 1
    }
    # Walk up to the top python/node launcher of this server, then stop that whole tree.
    $top = $procId
    for ($i = 0; $i -lt 5; $i++) {
      $parentId = (Get-CimInstance Win32_Process -Filter "ProcessId=$top" -ErrorAction SilentlyContinue).ParentProcessId
      $parent = if ($parentId) { Get-Process -Id $parentId -ErrorAction SilentlyContinue }
      if ($parent -and $parent.ProcessName -in @('python', 'node') -and $parent.SessionId -eq $mySession) { $top = $parent.Id } else { break }
    }
    Stop-ProcessTree $top
    Start-Sleep -Seconds 1
    Write-Host "  Stopped your earlier copy on port $port (process $procId)." -ForegroundColor DarkGray
  }
}

# Backend
$backendCmd = @"
Set-Location '$root\backend'
if (-not (Test-Path .venv)) { python -m venv .venv }
.venv\Scripts\Activate.ps1
pip install -q -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host '[AGENT backend] Created .env from .env.example - add your API key (optional).' -ForegroundColor Yellow }
`$env:PYTHONIOENCODING='utf-8'
Write-Host '[AGENT backend] Starting on :$BackendPort...' -ForegroundColor Magenta
python -m uvicorn api.main:app --reload --port $BackendPort
"@
Start-Process powershell -ArgumentList "-NoExit", "-Command", $backendCmd

Start-Sleep -Seconds 4

# Frontend (uses npm from PATH - no hardcoded paths). Vite reads the ports from these env vars.
$frontendCmd = @"
Set-Location '$root\frontend'
`$env:CA_FRONTEND_PORT='$FrontendPort'
`$env:CA_BACKEND_PORT='$BackendPort'
if (-not (Test-Path node_modules)) { npm install --no-audit --no-fund }
Write-Host '[AGENT frontend] Starting on :$FrontendPort (API -> :$BackendPort)...' -ForegroundColor Magenta
npm run dev
"@
Start-Process powershell -ArgumentList "-NoExit", "-Command", $frontendCmd

Write-Host "  AGENT VERSION launched." -ForegroundColor Magenta
Write-Host "  http://localhost:$FrontendPort/claims-dtp/" -ForegroundColor Green
Write-Host ""

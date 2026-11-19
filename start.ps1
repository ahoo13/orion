# ORION MVP launcher: builds the UI if needed, then serves UI + API on http://127.0.0.1:8000
# Use -Lan to allow phones on the same Wi-Fi to open http://<this-PC-IP>:8000
param([switch]$Lan, [switch]$Rebuild)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$portableNode = "$env:LOCALAPPDATA\Programs\node-portable\node-v22.12.0-win-x64"
if (Test-Path $portableNode) { $env:Path = "$portableNode;$env:Path" }
python -c "import fastapi, uvicorn" 2>$null
if ($LASTEXITCODE -ne 0) { python -m pip install "fastapi==0.115.6" "uvicorn==0.32.1" "httpx==0.28.1" }
if ($Rebuild -or -not (Test-Path web\dist\index.html)) {
  Push-Location web; npm install --no-fund --no-audit; npm run build; Pop-Location
}
$hostAddr = if ($Lan) { "0.0.0.0" } else { "127.0.0.1" }
Write-Host "ORION running at http://127.0.0.1:8000  (Ctrl+C to stop)"
python -m uvicorn orion.api.main:app --host $hostAddr --port 8000

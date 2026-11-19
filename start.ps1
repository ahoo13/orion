# ORION launcher (no admin rights needed). Builds the UI once if needed, then starts ORION.
#   .\start.ps1          local only  -> http://127.0.0.1:8000
#   .\start.ps1 -Lan     also phones on the same Wi-Fi (access key printed in the window)
param([switch]$Lan, [switch]$Rebuild, [switch]$NoBrowser)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$portableNode = "$env:LOCALAPPDATA\Programs\node-portable\node-v22.12.0-win-x64"
if (Test-Path $portableNode) { $env:Path = "$portableNode;$env:Path" }

python -c "import fastapi, uvicorn, multipart" 2>$null
if ($LASTEXITCODE -ne 0) { python -m pip install --disable-pip-version-check -r requirements.txt }

if ($Rebuild -or -not (Test-Path web\dist\index.html)) {
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "Node.js is needed once to build the UI (web\dist missing)." }
  Push-Location web; npm install --no-fund --no-audit; npm run build; Pop-Location
}

$launchArgs = @("-m", "orion.launch")
if ($Lan) { $launchArgs += "--lan" }
if ($NoBrowser) { $launchArgs += "--no-browser" }
python @launchArgs
exit $LASTEXITCODE

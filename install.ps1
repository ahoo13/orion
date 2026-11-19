# Install / update ORION for this Windows user (no admin rights, no UAC).
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
# Copies the app to %LOCALAPPDATA%\ORION\app, installs Python packages for this user,
# builds the UI once and creates "ORION" shortcuts on the Desktop and in the Start menu.
# Your ledger/settings/backups live in %LOCALAPPDATA%\ORION and are never touched here.
param([switch]$WithOcr)
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
$home_ = Join-Path $env:LOCALAPPDATA "ORION"
$app = Join-Path $home_ "app"
New-Item -ItemType Directory -Force $app | Out-Null

Write-Host "Copying ORION to $app"
robocopy $src $app /MIR /NFL /NDL /NJH /NJS /NP `
  /XD .git node_modules data __pycache__ .claude `
  /XF *.pyc *.tsbuildinfo | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copy failed ($LASTEXITCODE)" }

Write-Host "Installing Python packages (user)"
python -m pip install --disable-pip-version-check -q -r (Join-Path $app "requirements.txt")
if ($WithOcr) { python -m pip install --disable-pip-version-check -q -r (Join-Path $app "requirements-ocr.txt") }

if (-not (Test-Path (Join-Path $app "web\dist\index.html"))) {
  $portableNode = "$env:LOCALAPPDATA\Programs\node-portable\node-v22.12.0-win-x64"
  if (Test-Path $portableNode) { $env:Path = "$portableNode;$env:Path" }
  Push-Location (Join-Path $app "web"); npm install --no-fund --no-audit; npm run build; Pop-Location
}

$shell = New-Object -ComObject WScript.Shell
$targets = @([Environment]::GetFolderPath("Desktop"), (Join-Path ([Environment]::GetFolderPath("Programs")) "ORION"))
New-Item -ItemType Directory -Force $targets[1] | Out-Null
foreach ($dir in $targets) {
  foreach ($s in @(@("ORION", "ORION.cmd", "ORION hedge calculator (this computer only)"),
                   @("ORION (phone access)", "ORION-LAN.cmd", "ORION with phone access on the same Wi-Fi"))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir "$($s[0]).lnk"))
    $lnk.TargetPath = Join-Path $app $s[1]
    $lnk.WorkingDirectory = $app
    $lnk.Description = $s[2]
    $lnk.Save()
  }
}
Write-Host ""
Write-Host "Installed. Double-click 'ORION' on the Desktop, then use http://127.0.0.1:8000"
Write-Host "Data folder: $home_"

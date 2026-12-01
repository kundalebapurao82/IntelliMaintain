# IntelliMaintain one-time setup (Windows PowerShell)
#   .\setup.ps1            -> Python venv, dependencies, dashboard build, certificates, database, ML training
#   .\setup.ps1 -DeepLearning   also trains the PyTorch model
param([switch]$DeepLearning, [switch]$NoVenv)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = "python"
if (-not $NoVenv) {
    if (-not (Test-Path ".venv")) { python -m venv .venv }
    $py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
}
& $py -m pip install --upgrade pip
& $py -m pip install -r backend\requirements.txt
if ($DeepLearning) { & $py -m pip install torch }

Push-Location frontend
npm install
npm run build
Pop-Location

Push-Location backend
if ($DeepLearning) { & $py run.py setup --dl } else { & $py run.py setup }
Pop-Location
Write-Host "`nDone. Start the system with .\start.ps1" -ForegroundColor Green

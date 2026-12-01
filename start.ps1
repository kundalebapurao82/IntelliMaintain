# Start broker + API/dashboard + virtual sensor fleet.  Use -NoSimulator with real hardware.
param([switch]$NoSimulator)
Set-Location (Join-Path $PSScriptRoot "backend")
$py = if (Test-Path "..\.venv\Scripts\python.exe") { "..\.venv\Scripts\python.exe" } else { "python" }
if ($NoSimulator) { & $py run.py start --no-simulator } else { & $py run.py start }

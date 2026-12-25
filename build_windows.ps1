param(
    [string]$VenvPath = "$env:USERPROFILE\.kobodl-venv"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path "$VenvPath\Scripts\python.exe")) {
    Write-Host "Creating virtual environment at $VenvPath..."
    python -m venv $VenvPath
}

$py = "$VenvPath\Scripts\python.exe"
Write-Host "Installing dependencies..."
& $py -m pip install -e ".[gui]" pyinstaller

Write-Host "Building KoboDownloader-windows.exe..."
& $py -m PyInstaller --noconfirm --workpath "$env:TEMP\kobodl-pyinstaller-build" --distpath dist kobodl-gui.spec

Write-Host ""
Write-Host "Build complete! Output: dist\KoboDownloader-windows.exe"

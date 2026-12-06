$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$Py = ".\.venv\Scripts\python.exe"
$PyInstaller = ".\.venv\Scripts\pyinstaller.exe"

Write-Host "1. Generating icons..."
& $Py tools\make_icon.py

Write-Host "2. Building HF-AP1.exe..."
if (Test-Path "dist\HF-AP1") { Remove-Item "dist\HF-AP1" -Recurse -Force }
& $PyInstaller --noconfirm --clean HF-AP1.spec

Write-Host "3. Packaging installer payload..."
New-Item -ItemType Directory -Force -Path "build" | Out-Null
$Payload = "build\HF-AP1-payload.zip"
if (Test-Path $Payload) { Remove-Item $Payload -Force }
Compress-Archive -Path "dist\HF-AP1\*" -DestinationPath $Payload -CompressionLevel Optimal

Write-Host "4. Building HF-AP1-Setup.exe..."
& $PyInstaller --noconfirm --clean --onefile --windowed `
    --name "HF-AP1-Setup" `
    --icon "assets\icon.ico" `
    --add-data "$Payload;." `
    --add-data "assets\icon.ico;assets" `
    installer\setup_app.py

Write-Host "Done! Outputs:"
Write-Host "  Portable folder: dist\HF-AP1\HF-AP1.exe"
Write-Host "  Windows Setup:   dist\HF-AP1-Setup.exe"

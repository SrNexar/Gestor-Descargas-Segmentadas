$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
python -m pip install --upgrade pip
python -m pip install requests pyinstaller
if (Test-Path dist) { Remove-Item dist -Recurse -Force }
if (Test-Path build) { Remove-Item build -Recurse -Force }
python -m PyInstaller --clean --noconfirm --onefile --windowed --name MiGestorDescargas --icon assets\gestor.ico --add-data "assets\gestor.ico;assets" app.py
python -m PyInstaller --clean --noconfirm --onefile --console --name MiGestorNativeHost --hidden-import tkinter --hidden-import tkinter.filedialog native_host\native_host.py
Copy-Item dist\MiGestorNativeHost.exe .\MiGestorNativeHost.exe -Force
Write-Host "Compilación terminada." -ForegroundColor Green
Write-Host "Ejecutable: $PSScriptRoot\dist\MiGestorDescargas.exe"
Write-Host "Conector:   $PSScriptRoot\MiGestorNativeHost.exe"

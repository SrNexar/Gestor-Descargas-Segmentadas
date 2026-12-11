$ErrorActionPreference = 'Stop'
$extensionDir = Join-Path $PSScriptRoot 'edge_extension'
$hostExe = Join-Path $PSScriptRoot 'MiGestorNativeHost.exe'
if (-not (Test-Path $extensionDir)) { throw "No se encuentra la carpeta edge_extension: $extensionDir" }
if (-not (Test-Path $hostExe)) { throw "No se encuentra MiGestorNativeHost.exe. Ejecuta primero CompilarWindows.ps1." }
Write-Host "1. Abre Edge y entra en edge://extensions" -ForegroundColor Cyan
Write-Host "2. Activa Modo de desarrollador y pulsa Cargar descomprimida." -ForegroundColor Cyan
Write-Host "3. Selecciona esta carpeta: $extensionDir" -ForegroundColor Yellow
$extensionId = Read-Host "Copia el ID de la extensión (32 letras a-p) y pégalo aquí"
if ($extensionId -notmatch '^[a-p]{32}$') { throw 'El ID no tiene el formato esperado de Edge (32 letras entre a y p).' }
$hostName = 'com.nexar.migestordescargas'
$manifestDir = Join-Path $env:LOCALAPPDATA 'MiGestorDescargas'
New-Item -ItemType Directory -Force -Path $manifestDir | Out-Null
$manifestPath = Join-Path $manifestDir 'native-host.json'
$manifest = [ordered]@{
  name = $hostName
  description = 'Conector de Mi Gestor de Descargas para Microsoft Edge'
  path = $hostExe
  type = 'stdio'
  allowed_origins = @("chrome-extension://$extensionId/")
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -Encoding UTF8 $manifestPath
$registryPath = "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\$hostName"
New-Item -Path $registryPath -Force | Out-Null
Set-Item -Path $registryPath -Value $manifestPath
Write-Host "\nIntegración registrada correctamente." -ForegroundColor Green
Write-Host "Reinicia Edge. Si ya estaba abierto, ciérralo completamente y vuelve a abrirlo."
Write-Host "La extensión se encuentra en: $extensionDir"

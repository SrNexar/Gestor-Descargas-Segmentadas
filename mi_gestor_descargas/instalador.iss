#define MyAppName "Mi Gestor de Descargas"
#define MyAppVersion "1.3.1"
#define MyAppExeName "MiGestorDescargas.exe"

[Setup]
AppId={{A21B0D70-96B5-4D8C-9B4D-41F3C6A7B123}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\Mi Gestor de Descargas
DefaultGroupName={#MyAppName}
OutputDir=instalador
OutputBaseFilename=InstalarMiGestorDescargas
SetupIconFile=assets\gestor.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "MiGestorNativeHost.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "RegistrarExtensionEdge.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "edge_extension\*"; DestDir: "{app}\edge_extension"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Mi Gestor de Descargas"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\Mi Gestor de Descargas"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\RegistrarExtensionEdge.ps1"""; Description: "Configurar integración con Microsoft Edge (requiere cargar primero la extensión)"; Flags: postinstall skipifsilent shellexec

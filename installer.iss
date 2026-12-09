; Inno Setup script: packs dist\Uziym into Uziym-Setup.exe (per-user install, no admin rights).
; Build:  iscc /DVersion=1.0.0 installer.iss
#ifndef Version
  #define Version "1.0.0"
#endif

[Setup]
AppId={{6B3E2A41-7D5C-4E8B-9A1F-3C2D1E0F9A77}
AppName=Uziym
AppVersion={#Version}
AppPublisher=Uziym
DefaultDirName={localappdata}\Programs\Uziym
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=Uziym-Setup
SetupIconFile=assets\uziym.ico
UninstallDisplayIcon={app}\Uziym.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "dist\Uziym\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{userprograms}\Uziym"; Filename: "{app}\Uziym.exe"
Name: "{userprograms}\Uziym setup (run again)"; Filename: "{app}\Uziym.exe"; Parameters: "--setup"
Name: "{userdesktop}\Uziym"; Filename: "{app}\Uziym.exe"; Tasks: desktopicon

[Registry]
; remove the "start at login" entry when Uziym is uninstalled (the app itself creates it)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Uziym"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\Uziym.exe"; Description: "Start Uziym now (the setup wizard opens first)"; Flags: nowait postinstall skipifsilent

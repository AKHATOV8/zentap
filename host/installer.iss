; Windows installer for ZenTap. Built by build_app.bat with Inno Setup 6.
[Setup]
AppId={{6F3C2B5E-8D41-4C7A-9E0B-2A7D51C3F9A4}
AppName=ZenTap
AppVersion=1.0
AppPublisher=ZenTap
DefaultDirName={autopf}\ZenTap
DefaultGroupName=ZenTap
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=ZenTap-Setup
SetupIconFile=icons\ZenTap.ico
UninstallDisplayIcon={app}\ZenTap.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\ZenTap.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\ZenTap"; Filename: "{app}\ZenTap.exe"
Name: "{autodesktop}\ZenTap"; Filename: "{app}\ZenTap.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ZenTap.exe"; Description: "{cm:LaunchProgram,ZenTap}"; Flags: nowait postinstall skipifsilent

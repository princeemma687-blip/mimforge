; Inno Setup script for Mimforge v2 (Windows installer)
#define AppName "Mimforge"
#define AppVersion "2.0.0"
#define AppPublisher "PrinceDevs"

[Setup]
AppId={{8F3B2E40-4D49-4D46-5632-000000000001}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\Mimforge
DefaultGroupName=Mimforge
OutputBaseFilename=Mimforge-Setup-2.0.0
OutputDir=..\dist
Compression=lzma
SolidCompression=yes
SetupIconFile=..\src\mimforge_v2\assets\mimforge.ico
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\Mimforge\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Mimforge"; Filename: "{app}\Mimforge.exe"; IconFilename: "{app}\Mimforge.exe"
Name: "{autodesktop}\Mimforge"; Filename: "{app}\Mimforge.exe"; IconFilename: "{app}\Mimforge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Mimforge.exe"; Description: "Launch Mimforge"; Flags: nowait postinstall skipifsilent

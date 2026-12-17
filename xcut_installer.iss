[Setup]
AppId={{8D6E4A2F-5C91-4B3C-A7E2-71F9B4E20911}
AppName=XCut
AppVersion=1.0.1
AppPublisher=TationX
DefaultDirName={localappdata}\Programs\XCut
DefaultGroupName=XCut
AllowNoIcons=yes
LicenseFile=LICENSE
OutputDir=installer_out
OutputBaseFilename=XCut-Setup
SetupIconFile=xcut_logo.ico
UninstallDisplayIcon={app}\XCut.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\XCut\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\XCut"; Filename: "{app}\XCut.exe"; IconFilename: "{app}\XCut.exe"
Name: "{autodesktop}\XCut"; Filename: "{app}\XCut.exe"; IconFilename: "{app}\XCut.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\XCut.exe"; Description: "{cm:LaunchProgram,XCut}"; Flags: nowait postinstall skipifsilent

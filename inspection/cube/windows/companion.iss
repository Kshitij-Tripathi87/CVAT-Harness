[Setup]
AppId=CVATHarnessInspection
AppName=CVAT Harness Inspection
AppVersion=0.1.0
DefaultDirName={localappdata}\Programs\CVATHarnessInspection
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputBaseFilename=CVAT-Harness-Inspection-Setup
UninstallDisplayIcon={app}\Companion.exe
CloseApplications=yes
RestartApplications=no

[Files]
Source: "Companion.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\extension\*"; DestDir: "{app}\extension"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\CVAT Harness Inspection"; Filename: "{app}\Companion.exe"
Name: "{userstartup}\CVAT Harness Inspection"; Filename: "{app}\Companion.exe"

[Run]
Filename: "{app}\Companion.exe"; Description: "Start CVAT Harness Inspection"; Flags: postinstall nowait skipifsilent

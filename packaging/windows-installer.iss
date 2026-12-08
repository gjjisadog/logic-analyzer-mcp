#ifndef PackageDir
  #error PackageDir must be supplied
#endif
#ifndef AppVersion
  #error AppVersion must be supplied
#endif
[Setup]
AppId={{D81FB2DA-334B-420C-85FC-79215069EB17}
AppName=Logic Analyzer MCP
AppVersion={#AppVersion}
AppPublisher=gjjisadog
AppPublisherURL=https://github.com/gjjisadog/logic-analyzer-mcp
DefaultDirName={localappdata}\SLogic16U3MCP
DefaultGroupName=SLogic16U3 MCP
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=SLogic16U3-MCP-Windows-x64-Setup-v{#AppVersion}
Compression=lzma2
SolidCompression=yes
LicenseFile={#PackageDir}\LICENSE
WizardStyle=modern
UninstallDisplayIcon={app}\slogic-mcp.exe
[Files]
Source: "{#PackageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\Installation guide"; Filename: "{app}\README-OFFLINE.txt"
Name: "{group}\MCP client configurations"; Filename: "{app}\configs"
[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\generate-config.ps1"""; Flags: runhidden waituntilterminated

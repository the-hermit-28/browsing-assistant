; Inno Setup 7 (64-bit) Installer Script for Browsing Assistant v1
; Builds an end-user Windows installer bundling:
;   1. PyInstaller --onedir backend (no Python or pip needed by end users)
;   2. Chrome MV3 extension/ folder (load unpacked via chrome://extensions)
;
; User-writable data (vault.db, presets_user.json, logs/) ALWAYS stays under:
;   %LOCALAPPDATA%\BrowsingAssistant\
; Uninstall intentionally leaves vault.db intact so user data is never silently deleted.

#define MyAppName "Browsing Assistant"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Browsing Assistant Course Project"
#define MyAppExeName "browsing-assistant-backend.exe"

[Setup]
AppId={{8F9C2B3D-4E5A-4B1C-9D2E-7A6B5C4D3E2F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\BrowsingAssistant
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\Output
OutputBaseFilename=BrowsingAssistant-Setup-{#MyAppVersion}-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\backend\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\browsing-assistant-backend\*"; DestDir: "{app}\backend"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\extension\*"; DestDir: "{app}\extension"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\backend\{#MyAppExeName}"
Name: "{group}\Extension Folder (Load Unpacked)"; Filename: "{app}\extension"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\backend\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\backend\{#MyAppExeName}"; Description: "Launch {#MyAppName} backend now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Stop running backend gracefully before removing files.
Filename: "{sys}\taskkill.exe"; Parameters: "/IM {#MyAppExeName} /F /T"; Flags: runhidden; RunOnceId: "StopBrowsingAssistant"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM {#MyAppExeName} /F /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    MsgBox(
      'Browsing Assistant has been uninstalled.' + #13#10 + #13#10 +
      'Your encrypted local data in %LOCALAPPDATA%\BrowsingAssistant\ (vault.db, presets_user.json, logs) was intentionally kept intact.' + #13#10 +
      'Delete that folder manually only if you no longer need your saved profile.',
      mbInformation, MB_OK
    );
  end;
end;

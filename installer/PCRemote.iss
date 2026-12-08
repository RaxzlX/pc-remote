; PC Remote installer (Inno Setup 6).
;
; Built by scripts/build.py, which passes the version and the PyInstaller
; folder build (--onedir) to package:
;   ISCC /DAppVersion=1.2.3 "/DSourceDir=..\dist\onedir\PC Remote" /DOutputDir=..\dist\release PCRemote.iss
;
; Installs per user into %LOCALAPPDATA%\Programs\PC Remote, so neither
; installing nor the in-app updater ever needs an admin prompt. App state
; (config, certificates, trusted phones) lives in %LOCALAPPDATA%\PC Remote
; and is left alone on upgrade; uninstalling asks whether to remove it.

#ifndef AppVersion
  #error AppVersion must be defined (/DAppVersion=x.y.z)
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\onedir\PC Remote"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist\release"
#endif

#define AppName "PC Remote"
#define AppExe "PC Remote.exe"
#define AppPublisher "RaxzlX"
#define AppMutex "PCRemote.AppMutex"

[Setup]
; Never change AppId: it is how upgrades find the existing install.
AppId={{6F0C9C1E-4B7A-4E0B-9D7E-2C1A5B8E3F41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/RaxzlX/pc-remote
AppSupportURL=https://github.com/RaxzlX/pc-remote/issues
AppUpdatesURL=https://github.com/RaxzlX/pc-remote/releases
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=PC-Remote-Setup-{#AppVersion}
SetupIconFile=..\src\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Drop the previous version's libraries so nothing stale is left behind.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Control this PC from your iPhone"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; Interactive installs offer to launch at the end.
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Silent installs started by the in-app updater pass /RELAUNCH to come back.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: ShouldRelaunch

[UninstallDelete]
; "Start with Windows" is a shortcut the app makes itself.
Type: files; Name: "{userstartup}\{#AppName}.lnk"

[Code]
function ShouldRelaunch: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/RELAUNCH') = 0 then
      Result := True;
end;

{ The updater starts this setup and then quits the app; give it time to go.
  Interactive installs ask the user to close it instead of failing later. }
function WaitForAppToClose(Silent: Boolean): Boolean;
var
  Tries: Integer;
begin
  Result := True;
  Tries := 0;
  while CheckForMutexes('{#AppMutex}') do
  begin
    if Silent then
    begin
      if Tries >= 60 then
        Exit;           { 30 s: carry on and let CloseApplications deal with it }
      Sleep(500);
      Tries := Tries + 1;
    end
    else if MsgBox('PC Remote is running. Close it, then click OK to continue.',
                   mbInformation, MB_OKCANCEL) = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
  end;
end;

function InitializeSetup: Boolean;
begin
  Result := WaitForAppToClose(WizardSilent);
end;

function InitializeUninstall: Boolean;
begin
  Result := WaitForAppToClose(UninstallSilent);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\{#AppName}');
    if DirExists(DataDir) and not UninstallSilent then
      if MsgBox('Also remove your PC Remote settings, certificate and the ' +
                'list of trusted phones?' + #13#10#13#10 +
                'Keep them if you plan to reinstall.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;

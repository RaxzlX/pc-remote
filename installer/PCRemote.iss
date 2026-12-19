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

; Xbox mode needs the ViGEmBus driver (BSD-3-Clause, nefarius/ViGEmBus).
; Setup downloads its official installer when the driver is missing; the
; hash pins the exact file, so a changed download is refused. /qn installs
; without its wizard; the only thing the user sees is the admin prompt.
#define VigemUrl "https://github.com/nefarius/ViGEmBus/releases/download/v1.22.0/ViGEmBus_1.22.0_x64_x86_arm64.exe"
#define VigemSha256 "89220a7865076b342892f98865f3499fb7c4cfd673159e89d352c360fd014c6a"
#define VigemFile "ViGEmBus_Setup.exe"
#define VigemParams "/qn /norestart"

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
; Only offered when the driver is missing. Needs internet and an admin prompt.
Name: "vigembus"; Description: "Download and install the Xbox controller driver (ViGEmBus, needs an admin prompt)"; GroupDescription: "Game controller:"; Check: ShouldOfferVigem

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
const
  VigemDeclinedKey = 'Software\{#AppName}';
  VigemDeclinedValue = 'VigemDeclined';
  ERROR_CANCELLED = 1223;

function VigemInstalled: Boolean;
begin
  Result := RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\ViGEmBus');
end;

{ Interactive installs always offer the driver when it is missing. Silent
  upgrades from the in-app updater offer it too, unless the user already
  said no to the admin prompt once: don't ask again on every update. }
function ShouldOfferVigem: Boolean;
begin
  Result := not VigemInstalled;
  if Result and WizardSilent then
    Result := not RegValueExists(HKCU, VigemDeclinedKey, VigemDeclinedValue);
end;

procedure RememberVigemDeclined;
begin
  RegWriteDWordValue(HKCU, VigemDeclinedKey, VigemDeclinedValue, 1);
end;

procedure VigemFailed(const Why: String);
begin
  Log('ViGEmBus: ' + Why);
  if not WizardSilent then
    MsgBox('The Xbox controller driver was not installed: ' + Why + #13#10#13#10 +
           'Everything else in PC Remote works without it. To use Xbox mode, ' +
           'install ViGEmBus from github.com/nefarius/ViGEmBus/releases.',
           mbInformation, MB_OK);
end;

procedure InstallVigem;
var
  Setup: String;
  ResultCode: Integer;
begin
  WizardForm.StatusLabel.Caption := 'Downloading the Xbox controller driver...';
  try
    DownloadTemporaryFile('{#VigemUrl}', '{#VigemFile}', '{#VigemSha256}', nil);
  except
    VigemFailed('the download failed (' + GetExceptionMessage + ').');
    Exit;
  end;

  WizardForm.StatusLabel.Caption := 'Installing the Xbox controller driver...';
  Setup := ExpandConstant('{tmp}\{#VigemFile}');
  { Its Advanced Installer bootstrapper runs as the invoking user, and a
    silent (/qn) per-machine install cannot raise UAC by itself, so start
    it elevated: this is the one admin prompt. }
  if not ShellExec('runas', Setup, '{#VigemParams}', '', SW_SHOW,
                   ewWaitUntilTerminated, ResultCode) then
  begin
    if ResultCode = ERROR_CANCELLED then
    begin
      RememberVigemDeclined;
      VigemFailed('the admin prompt was cancelled.');
    end
    else
      VigemFailed('its installer could not start (' + SysErrorMessage(ResultCode) + ').');
  end
  else if VigemInstalled then
    Log('ViGEmBus: installed')
  else if (ResultCode = 0) or (ResultCode = 3010) then
    Log('ViGEmBus: installer finished (code ' + IntToStr(ResultCode) + ')')
  else
  begin
    RememberVigemDeclined;
    VigemFailed('its installer exited with code ' + IntToStr(ResultCode) + '.');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('vigembus') then
    InstallVigem;
end;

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

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

#ifndef MySourceDir
  #define MySourceDir "..\dist\BlindPilot"
#endif

#ifndef MyOutputDir
  #define MyOutputDir "..\artifacts"
#endif

#define MyAppName "BlindPilot"
#define MyAppPublisher "serrebidev"
#define MyAppURL "https://github.com/serrebidev/BlindPilot"
#define MyAppExeName "BlindPilot.exe"

[Setup]
AppId={{E182A4E0-0D4C-478C-9FC0-7C1EC064949E}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
; The installer's own icon, so the downloaded setup.exe shows the app
; rather than Inno Setup's stock picture. Relative to this file, like LicenseFile.
SetupIconFile=..\packaging\BlindPilot.ico
OutputDir={#MyOutputDir}
OutputBaseFilename=BlindPilot-Setup-x64
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; force, not yes. Anything Restart Manager finds here is holding a file we are
; about to overwrite and has already declined to close, so close it. This is
; what the in-app updater has always passed on the command line.
; /NOFORCECLOSEAPPLICATIONS restores the polite prompt.
CloseApplications=force
RestartApplications=no
SetupLogging=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} installer
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}

[Files]
Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
; Checked by default: reaching the app from the desktop is one keystroke,
; and UsePreviousTasks keeps this choice across silent in-app updates.
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
; blindpilot:// session links (Copy Session Link) open in BlindPilot, for
; this user only; uninstalling removes the key.
Root: HKCU; Subkey: "Software\Classes\blindpilot"; ValueType: string; ValueName: ""; ValueData: "URL:BlindPilot session link"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\blindpilot"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\blindpilot\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
{ /RELAUNCH=1 comes from BlindPilot itself, on a computer that does not let its
  own update script run. BlindPilot has closed for this update, so it is opened
  again however the installation ended, and a failure is left where the next
  start reads it out. }
var
  Installed: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
    Installed := True;
end;

procedure DeinitializeSetup();
var
  Code: Integer;
  Lines: TArrayOfString;
  Folder, Argument: String;
begin
  if ExpandConstant('{param:RELAUNCH|0}') <> '1' then
    exit;
  Folder := ExpandConstant('{param:DIR}');
  if Installed then
    Argument := '--updated'
  else
  begin
    SetArrayLength(Lines, 2);
    Lines[0] := 'The update could not be installed.';
    Lines[1] := ExpandConstant('{log}');
    SaveStringsToUTF8File(ExpandConstant('{param:STATUSFILE}'), Lines, False);
  end;
  ShellExec('', AddBackslash(Folder) + '{#MyAppExeName}', Argument, ExpandConstant('{win}'),
    SW_SHOWNORMAL, ewNoWait, Code);
end;

; Inno Setup script: packs dist\windowseat into one Windowseat-Setup.exe.
; Build:  iscc /DAppVersion=0.1.0 installer\windowseat.iss
; Installs for the current user only. No admin rights, no UAC prompt.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6F1B7A52-3C1D-4E8B-9A0F-57D3C2B6E9A1}
AppName=Windowseat
AppVersion={#AppVersion}
AppVerName=Windowseat {#AppVersion}
AppPublisher=Windowseat
DefaultDirName={localappdata}\Programs\Windowseat
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ChangesEnvironment=yes
OutputDir=..\dist
OutputBaseFilename=Windowseat-Setup
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
UninstallDisplayName=Windowseat
UninstallDisplayIcon={app}\WindowseatApp.exe
CloseApplications=yes

[Files]
Source: "..\dist\windowseat\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Starter config. Never overwrites the user's own, and is left in place on uninstall.
Source: "config.default.yaml"; DestDir: "{%USERPROFILE}\.windowseat"; DestName: "config.yaml"; Flags: onlyifdoesntexist uninsneveruninstall

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut"; Flags: unchecked
Name: "startup"; Description: "Start Windowseat when Windows starts"; Flags: unchecked

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Windowseat"; ValueData: """{app}\WindowseatApp.exe"" --tray"; Tasks: startup; Flags: uninsdeletevalue
; Add the app folder to this user's PATH so `windowseat` works in any new terminal.
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NeedsAddPath(ExpandConstant('{app}'))

[Icons]
Name: "{userprograms}\Windowseat\Windowseat"; Filename: "{app}\WindowseatApp.exe"
Name: "{userprograms}\Windowseat\Windowseat command prompt"; Filename: "{cmd}"; Parameters: "/k windowseat --help"; WorkingDir: "{%USERPROFILE}"
Name: "{userprograms}\Windowseat\Uninstall Windowseat"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Windowseat"; Filename: "{app}\WindowseatApp.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\WindowseatApp.exe"; Description: "Start Windowseat now"; Flags: postinstall nowait skipifsilent

[Code]
function NeedsAddPath(Dir: string): Boolean;
var
  Paths: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Paths) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Paths) + ';') = 0;
end;

procedure RemovePath(Dir: string);
var
  Paths: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Paths) then
    exit;
  P := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Paths) + ';');
  if P = 0 then
    exit;
  if P = 1 then
    Delete(Paths, 1, Length(Dir) + 1)   { first entry: remove it and the ';' after it }
  else
    Delete(Paths, P - 1, Length(Dir) + 1);  { remove the ';' before it and the entry }
  RegWriteExpandStringValue(HKCU, 'Environment', 'Path', Paths);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    { Stop the app and the Windows-MCP helper it started. }
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /t /im WindowseatApp.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Windowseat');
    { Files are still in place here, so the app can delete its own saved keys. }
    if (not UninstallSilent) and
       (MsgBox('Also delete your saved AI keys and usage history?' + #13#10 +
               'Choose No to keep them for a later reinstall.',
               mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES) then
      Exec(ExpandConstant('{app}\windowseat.exe'), 'forget-all --yes', '', SW_HIDE,
           ewWaitUntilTerminated, Code);
    RemovePath(ExpandConstant('{app}'));
  end;
end;

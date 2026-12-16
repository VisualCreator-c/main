#ifndef JarvisVersion
#error JarvisVersion must be supplied by build_windows.ps1
#endif
[Setup]
AppId=JarvisAIClosedTest
AppName=JarvisAI
AppVersion={#JarvisVersion}
DefaultDirName={localappdata}\Programs\JarvisAI
DefaultGroupName=JarvisAI
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
DisableDirPage=no
ArchitecturesAllowed=x64compatible
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\JarvisAI.exe
SetupIconFile=..\src\jarvisai\assets\JarvisAI.ico
OutputDir=..\dist\installer
OutputBaseFilename=JarvisAI-Setup-{#JarvisVersion}
Compression=lzma2
SolidCompression=yes
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Files]
Source: "..\dist\JarvisAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\JarvisAI"; Filename: "{app}\JarvisAI.exe"
Name: "{userdesktop}\JarvisAI"; Filename: "{app}\JarvisAI.exe"; Tasks: desktopicon
[CustomMessages]
russian.DeleteUserData=Удалить настройки, чаты и модели JarvisAI из папки %APPDATA%\JarvisAI?
english.DeleteUserData=Delete settings, chats and models from %APPDATA%\JarvisAI?
[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
    if MsgBox(CustomMessage('DeleteUserData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{userappdata}\JarvisAI'), True, True, True);
end;

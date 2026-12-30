; Compiled with tools/build_installer.py. User data lives outside {app}.
[Setup]
AppId=BackdropCraft.Desktop
AppName=BackdropCraft
AppVersion={#ProductVersion}
AppVerName=BackdropCraft {#ProductVersion}
AppPublisher=BackdropCraft
AppPublisherURL=https://github.com/pengd215/BackdropCraft
AppSupportURL=https://github.com/pengd215/BackdropCraft/issues
AppUpdatesURL=https://github.com/pengd215/BackdropCraft/releases
VersionInfoVersion={#FileVersion}
VersionInfoProductVersion={#FileVersion}
VersionInfoProductTextVersion={#ProductVersion}
VersionInfoDescription=BackdropCraft 安装向导
VersionInfoCopyright=Copyright (C) 2026 BackdropCraft contributors
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
DefaultDirName={localappdata}\Programs\BackdropCraft\Desktop
ShowLanguageDialog=no
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
DisableReadyPage=yes
DisableFinishedPage=no
WizardStyle=modern
SetupIconFile=..\src\backdropcraft\assets\backdropcraft.ico
WizardImageFile={#Inputs}\side.bmp
WizardSmallImageFile={#Inputs}\top.bmp
WizardImageStretch=yes
UninstallDisplayName=BackdropCraft
UninstallDisplayIcon={app}\BackdropCraft.exe
SetupMutex=BackdropCraft.Desktop.Installer
CloseApplications=no
RestartApplications=no
UsePreviousTasks=yes
Compression=lzma2/fast
SolidCompression=yes
SetupLogging=yes
UninstallLogging=yes

[Languages]
Name: zh; MessagesFile: "compiler:Default.isl,{#Inputs}\ChineseSimplified.isl"
Name: en; MessagesFile: "compiler:Default.isl"

[Messages]
zh.WelcomeLabel1=安装 BackdropCraft
#ifdef ModelSource
zh.WelcomeLabel2=此安装包包含快速和高清两种抠图模型，无需另外下载模型。%n%n已有同名模型不会被覆盖。首次打开时请选择模式，阅读实验模型说明后启用。%n%n若缺少 WebView2，安装运行时仍需联网。安装前请退出正在运行的 BackdropCraft。%n%n版本 {#ProductVersion}  ·  GPLv3
#else
zh.WelcomeLabel2=在这台电脑上为商品图换背景、加水印，或按产品文件夹批量出图。%n%n只为当前用户安装，已有设置、模型和任务记录会保留。请先退出正在运行的 BackdropCraft。%n%n安装后首次使用时，请联网选择并下载抠图模型。%n%n版本 {#ProductVersion}  ·  GPLv3
#endif
zh.FinishedHeadingLabel=BackdropCraft 已安装
#ifdef ModelSource
zh.FinishedLabel=从桌面或开始菜单打开 BackdropCraft。%n%n打开模型设置，选择高清或快速模式，确认说明后启用。已启用过的模型会继续使用。%n%n卸载应用时会保留模型、任务记录和设置。
#else
zh.FinishedLabel=从桌面或开始菜单打开 BackdropCraft。%n%n首次试用建议选择快速模式（约 4.4 MB）。也可在工作台选择本地已有的模型。%n%n以后可从 Windows 设置里的“应用”卸载 BackdropCraft。
#endif
zh.ConfirmUninstall=确定要卸载 BackdropCraft 吗？%n%n将保留原图、成图、已下载的模型、设置和任务记录。
#ifdef ModelSource
en.WelcomeLabel2=Includes Fast and HD models. Existing model files will be kept.%n%nSelect a model and review the experimental model notice on first use. WebView2 may require an internet connection.%n%nPlease exit BackdropCraft before continuing.%n%nVersion {#ProductVersion}  ·  GPLv3
#else
en.WelcomeLabel2=Replace backgrounds, add watermarks and process product folders on this PC.%n%nSetup installs for your account and keeps existing models, settings and jobs. Exit BackdropCraft before continuing.%n%nSelect a model for download on first launch.%n%nVersion {#ProductVersion}  ·  GPLv3
#endif
#ifdef ModelSource
en.FinishedLabel=Open BackdropCraft from the desktop or Start menu. Choose the Fast or HD model and confirm the notice to enable it. Uninstalling keeps your models, history and settings.
#else
en.FinishedLabel=Open BackdropCraft from the desktop or Start menu. Try the Fast model (4.4 MB) on first launch, or select a local model.%n%nYou can uninstall BackdropCraft from Windows Settings under Apps.
#endif
en.ConfirmUninstall=Uninstall BackdropCraft? Photos, output files, downloaded models, settings and jobs will be kept.

[CustomMessages]
zh.Launch=打开 BackdropCraft
en.Launch=Open BackdropCraft
zh.Running=BackdropCraft 仍在运行。请先完成任务，从托盘菜单选择“退出”（或关闭窗口并选择退出），然后点击“重试”继续安装；点击“取消”将退出安装。
en.Running=BackdropCraft is still running. Finish pending work, exit from the tray menu (or close the window and choose exit), then click Retry to continue; click Cancel to abort setup.
zh.RunningUninstall=BackdropCraft 仍在运行。请先完成任务并从托盘菜单退出，然后再卸载。
en.RunningUninstall=BackdropCraft is still running. Finish pending work and exit from the tray menu before uninstalling.
zh.Runtime=独立窗口需要 Microsoft Edge WebView2 运行时。是否现在联网从微软下载安装？
en.Runtime=The desktop window requires Microsoft Edge WebView2 Runtime. Download and install it from Microsoft now?
zh.RuntimeFailed=未检测到 WebView2。请检查网络后重试，或先从微软官网安装 Evergreen Runtime。%nhttps://developer.microsoft.com/microsoft-edge/webview2/
en.RuntimeFailed=WebView2 was not detected. Check your connection and retry, or install the Evergreen Runtime first.%nhttps://developer.microsoft.com/microsoft-edge/webview2/
zh.InstallingRuntime=正在安装 Microsoft Edge WebView2，请保持联网…
en.InstallingRuntime=Installing Microsoft Edge WebView2. Stay connected to the internet…
zh.Framework=请先通过 Windows 更新安装 .NET Framework 4.6.2 或更高版本。
en.Framework=Install .NET Framework 4.6.2 or newer via Windows Update first.

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Inputs}\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

#ifdef ModelSource
; Never overwrite an existing local weight or remove user data on uninstall.
Source: "{#ModelSource}\u2netp.onnx"; DestDir: "{localappdata}\BackdropCraft\models"; Flags: onlyifdoesntexist uninsneveruninstall ignoreversion
Source: "{#ModelSource}\u2net.onnx"; DestDir: "{localappdata}\BackdropCraft\models"; Flags: onlyifdoesntexist uninsneveruninstall ignoreversion
Source: "{#Inputs}\MODEL-NOTICE.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "U2NET-LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
Name: "{userdesktop}\BackdropCraft"; Filename: "{app}\BackdropCraft.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userprograms}\BackdropCraft"; Filename: "{app}\BackdropCraft.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\BackdropCraft.exe"; WorkingDir: "{app}"; Description: "{cm:Launch}"; Flags: nowait postinstall skipifsilent

[Code]
const
  EdgeKey = 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

function Running: Boolean;
var
  Locator, WMI, Matches: Variant;
begin
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    WMI := Locator.ConnectServer('.', 'root\CIMV2');
    Matches := WMI.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name="BackdropCraft.exe" OR Name="BackdropCraft.Window.exe"');
    Result := Matches.Count > 0;
  except
    Log('Process query failed: ' + GetExceptionMessage);
    Result := FileExists(ExpandConstant('{app}\BackdropCraft.exe'));
  end;
end;

function HasRuntime(Root: Integer): Boolean;
var
  Value: String;
  Version: Int64;
begin
  Result := RegQueryStringValue(Root, EdgeKey, 'pv', Value) and
    StrToVersion(Value, Version) and (Version > 0);
end;

function Ready: Boolean;
begin
  Result := HasRuntime(HKCU) or HasRuntime(HKLM32) or HasRuntime(HKLM64);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
  Release: Cardinal;
begin
  if Running then begin
    if WizardSilent then begin
      Result := CustomMessage('Running');
      exit;
    end;
    while Running do
      if SuppressibleMsgBox(CustomMessage('Running'), mbConfirmation, MB_RETRYCANCEL, IDRETRY) = IDCANCEL then begin
        Result := CustomMessage('Running');
        exit;
      end;
    Result := '';
  end;
  Result := CustomMessage('Framework');
  if not RegQueryDWordValue(HKLM32, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full',
    'Release', Release) or (Release < 394802) then exit;
  if not Ready then begin
    Result := CustomMessage('RuntimeFailed');
    if SuppressibleMsgBox(CustomMessage('Runtime'), mbConfirmation, MB_YESNO, IDNO) <> IDYES then exit;
    WizardForm.PreparingLabel.Caption := CustomMessage('InstallingRuntime');
    WizardForm.PreparingLabel.Update;
    ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install',
      '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then exit;
    Log(Format('WebView2 setup exit code %d', [ExitCode]));
    if not Ready then exit;
  end;
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  Result := not Running;
  if not Result then SuppressibleMsgBox(CustomMessage('RunningUninstall'), mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Command: String;
begin
  if Step = usPostUninstall then
    if RegQueryStringValue(HKCU, RunKey, 'BackdropCraft', Command) and
      (CompareText(Command, ExpandConstant('"{app}\BackdropCraft.exe" --autostart')) = 0) then
      RegDeleteValue(HKCU, RunKey, 'BackdropCraft');
end;

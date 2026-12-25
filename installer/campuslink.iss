; 捷连校园 CampusLink 安装脚本（Inno Setup 6）
#define MyAppName "捷连校园"
#define MyAppNameEn "CampusLink"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "CampusLink"
#define MyAppExeName "CampusLink.exe"
#define MyAppId "{{A7E4C2F1-9B3D-4E62-8F5A-1C0D7B6E2F43}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName} {#MyAppNameEn}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppNameEn} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppCopyright=永久免费 · 无订阅 · 无广告 · 无内购
VersionInfoVersion={#MyAppVersion}.0
VersionInfoDescription={#MyAppName} {#MyAppNameEn} 校园网一键认证助手 安装程序
VersionInfoProductName={#MyAppName} {#MyAppNameEn}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\CampusLink
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=CampusLink-Setup-{#MyAppVersion}
SetupIconFile=..\assets\campuslink.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppNameEn}
LicenseFile=..\LICENSE.txt
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
AppMutex=CampusLink_SingleInstance
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chinese"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist_build\CampusLink\CampusLink.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist_build\CampusLink\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion isreadme
Source: "..\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "校园网一键认证助手"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "校园网一键认证助手"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

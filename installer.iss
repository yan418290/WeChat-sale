; 黑虎AI签单王 · Windows 安装程序（Inno Setup 6）
; 构建：ISCC.exe /DAPPVERSION=1.2.0 installer.iss
; 只安装应用文件到 Program Files，用户数据在 %LOCALAPPDATA%\黑虎AI签单王，
; 升级覆盖安装不会触碰用户数据。
#define APPNAME "黑虎AI签单王"
#define APPID "{{8F4C6D31-9A2E-4B57-B1C8-3D6E0A5F7C42}}"

[Setup]
AppId={#APPID}
AppName={#APPNAME}
AppVersion={#APPVERSION}
AppPublisher=黑虎AI
DefaultDirName={autopf}\{#APPNAME}
DefaultGroupName={#APPNAME}
DisableProgramGroupPage=yes
; 版本号来自 ISCC /DAPPVERSION，与发布 tag 对应
OutputDir=dist
OutputBaseFilename={#APPNAME}-{#APPVERSION}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
UninstallDisplayName={#APPNAME}

[Languages]
; ChineseSimplified.isl 由 CI 构建时从 jrsoftware 官方仓库下载到脚本同目录
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "dist\{#APPNAME}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs replacesameversion ignoreversion

[Icons]
Name: "{group}\{#APPNAME}"; Filename: "{app}\{#APPNAME}.exe"
Name: "{autodesktop}\{#APPNAME}"; Filename: "{app}\{#APPNAME}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#APPNAME}.exe"; Description: "立即运行 {#APPNAME}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 卸载只清应用目录，用户数据保留；如需彻底清理请手动删除 %LOCALAPPDATA%\黑虎AI签单王
Type: filesandordirs; Name: "{app}\resources"

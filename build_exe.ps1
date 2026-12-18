# 黑虎AI 签单王 · 免安装版构建脚本
# 用法：powershell -ExecutionPolicy Bypass -File build_exe.ps1
param(
    [string]$Python = "",
    [string]$Name = "黑虎AI签单王"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# 解释器随项目走：优先用项目内虚拟环境，其次用项目根目录内置解释器，最后才找系统 python
if (-not $Python) {
    $candidates = @(
        (Join-Path $root ".build\venv\Scripts\python.exe")
    )
    $bundled = Get-ChildItem (Join-Path $root ".python") -Directory -Filter "cpython-*" -ErrorAction SilentlyContinue
    foreach ($d in $bundled) { $candidates += (Join-Path $d.FullName "python.exe") }
    foreach ($c in $candidates) {
        if (Test-Path $c) { $Python = $c; break }
    }
}

if (-not $Python -or -not (Test-Path $Python)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "未找到 Python，请用 -Python 指定解释器路径" }
    $Python = $cmd.Source
}

$venvDir = Join-Path $root ".build\venv"

# 统一把依赖装进项目 venv 的 site-packages（标准布局）：pywin32 的
# pywintypes/pythoncom 在 pip --target 目录布局下 PyInstaller 定位不到
if ($Python -notlike "$venvDir*") {
    if (-not (Test-Path (Join-Path $venvDir "pyvenv.cfg"))) {
        & $Python -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw "创建 venv 失败：$venvDir" }
    }
    $Python = Join-Path $venvDir "Scripts\python.exe"
}
if (-not (Test-Path $Python)) { throw "venv 解释器不存在：$Python" }
Write-Host "使用解释器：$Python"

# 解释器可能由 uv 管理、没有 pip，缺失时回退 uv（装入该环境 site-packages）
# 这些命令会把进度/警告写到 stderr，$ErrorActionPreference=Stop 下会被当成
# NativeCommandError 中断脚本，因此这一段临时放宽，失败一律看退出码
function Install-Packages([string[]]$packages) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Python -m pip --version *> $null
        if ($LASTEXITCODE -eq 0) {
            & $Python -m pip install @packages -i https://pypi.org/simple --no-warn-script-location
        } else {
            & uv pip install --python $Python @packages --no-warn-script-location
        }
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败：$($packages -join ' ')" }
}

# 全量安装构建所需依赖（已装齐时 pip 秒过，无需按目录判重）
Install-Packages @(
    "pyinstaller", "pywebview", "pythonnet",
    "httpx", "anytree",
    "uiautomation", "wxauto4", "pywin32",
    "rapidocr_onnxruntime", "onnxruntime"
)

& $Python -m PyInstaller --noconfirm --clean --onedir --noconsole --name $Name `
    --collect-all webview `
    --collect-all pythonnet `
    --collect-all clr_loader `
    --hidden-import clr `
    --collect-all wxauto4 `
    --hidden-import wxauto4 `
    --collect-all httpx `
    --hidden-import httpx `
    --collect-all anytree `
    --hidden-import anytree `
    --collect-all uiautomation `
    --hidden-import uiautomation `
    --collect-all rapidocr_onnxruntime `
    --hidden-import rapidocr_onnxruntime `
    --collect-all onnxruntime `
    --add-data "copilot/assets;copilot/assets" `
    --icon "copilot/assets/logo.ico" `
    launcher.py
if ($LASTEXITCODE -ne 0) { throw "打包失败" }

$dist = Join-Path $root "dist\$Name"
$resDir = Join-Path $dist "resources"
New-Item -ItemType Directory -Force -Path $resDir | Out-Null
Copy-Item (Join-Path $root "refer\trade-chat-coach-skills-main") (Join-Path $resDir "trade-chat-coach-skills-main") -Recurse -Force
Copy-Item (Join-Path $root "config.example.json") (Join-Path $dist "config.example.json") -Force
New-Item -ItemType Directory -Force -Path (Join-Path $dist "data") | Out-Null

Write-Host "构建完成：$dist\$Name.exe"

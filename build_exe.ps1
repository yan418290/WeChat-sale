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
Write-Host "使用解释器：$Python"

$pylibs = Join-Path $root ".build\pylibs"

# 项目内解释器由 uv 管理，可能没有 pip，缺失时改用 uv 安装到 .build\pylibs
# 这些命令会把进度/警告写到 stderr，$ErrorActionPreference=Stop 下会被当成
# NativeCommandError 中断脚本，因此这一段临时放宽，失败一律看退出码
function Install-ToPylibs([string[]]$packages) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Python -m pip --version *> $null
        $hasPip = ($LASTEXITCODE -eq 0)
        if ($hasPip) {
            & $Python -m pip install --target $pylibs @packages -i https://pypi.org/simple --no-warn-script-location
        } else {
            & uv pip install --target $pylibs --python $Python @packages --no-warn-script-location
        }
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败：$($packages -join ' ')" }
}

if (-not (Test-Path (Join-Path $pylibs "PyInstaller"))) {
    New-Item -ItemType Directory -Force -Path $pylibs | Out-Null
    Install-ToPylibs @("pyinstaller")
}
# 原生窗口依赖：pywebview + pythonnet（WebView2 后端）
if (-not (Test-Path (Join-Path $pylibs "webview"))) {
    Install-ToPylibs @("pywebview", "pythonnet")
}
# 业务依赖：CI/全新环境上不存在，必须显式安装（本地 .build\pylibs 可能已有）
if (-not (Test-Path (Join-Path $pylibs "httpx"))) {
    Install-ToPylibs @("httpx", "anytree")
}
if (-not (Test-Path (Join-Path $pylibs "uiautomation"))) {
    Install-ToPylibs @("uiautomation", "wxauto4", "pywin32")
}
if (-not (Test-Path (Join-Path $pylibs "rapidocr_onnxruntime"))) {
    Install-ToPylibs @("rapidocr_onnxruntime", "onnxruntime")
}
$env:PYTHONPATH = $pylibs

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

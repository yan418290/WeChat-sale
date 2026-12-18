#!/usr/bin/env bash
# 黑虎AI签单王 · macOS 构建脚本（Intel / Apple Silicon 通用，按架构各跑一次）
# 用法：bash build_mac.sh [版本号，如 1.2.0]
set -euo pipefail
cd "$(dirname "$0")"

NAME="黑虎AI签单王"
VERSION="${1:-0.0.0-dev}"
PY="python3"

echo "使用解释器：$($PY --version 2>&1)"

# macOS 依赖：pywebview 会自动带上 pyobjc（WKWebView 后端）
# 不安装 pythonnet / wxauto4 / uiautomation / rapidocr —— 均为 Windows 专属，
# 个微/企微自动采集在 mac 上不可用，仅保留文件桥（filebridge）能力
$PY -m pip install --quiet --disable-pip-version-check \
    pyinstaller pywebview httpx anytree

rm -rf "dist/$NAME.app" "dist/$NAME-mac.dmg"

$PY -m PyInstaller --noconfirm --clean --windowed --name "$NAME" \
    --collect-all webview \
    --collect-all httpx \
    --collect-all anytree \
    --add-data "copilot/assets:copilot/assets" \
    --osx-bundle-identifier "com.heihu.aiqiandanwang" \
    launcher.py

APP="dist/$NAME.app"
[ -d "$APP" ] || { echo "打包失败：未生成 $APP" >&2; exit 1; }

# 随包资源：话术库 + 示例配置（放到可执行文件同级，launcher 按 base/resources 查找）
MACOS_DIR="$APP/Contents/MacOS"
mkdir -p "$MACOS_DIR/resources"
cp -R "refer/trade-chat-coach-skills-main" "$MACOS_DIR/resources/trade-chat-coach-skills-main"
cp config.example.json "$MACOS_DIR/"

# 应用图标：由 logo.png 生成 icns（无 png 时跳过，用默认图标）
if [ -f "copilot/assets/logo.png" ] && command -v iconutil >/dev/null; then
    ICONSET="$(mktemp -d)/logo.iconset"
    mkdir -p "$ICONSET"
    SRC="copilot/assets/logo.png"
    for s in 16 32 64 128 256 512; do
        sips -z $s $s "$SRC" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
        d=$((s * 2))
        sips -z $d $d "$SRC" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
    done
    iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/logo.icns"
fi

# 磁盘映像
hdiutil create -volname "$NAME" -srcfolder "$APP" -ov -format UDZO \
    "dist/$NAME-${VERSION}-mac.dmg"

echo "构建完成：$APP"
echo "DMG：dist/$NAME-${VERSION}-mac.dmg"

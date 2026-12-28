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
    pyinstaller pywebview httpx anytree pycryptodome

rm -rf "dist/$NAME.app" "dist/$NAME-mac.dmg"

# 把 wxkit（微信 4.x 本地记录读取工具）打进安装包，用户端免首次下载；下载失败不阻断构建
TOOL_DIR=".build/tools/wxkit"
mkdir -p "$TOOL_DIR"
case "$(uname -m)" in
    arm64) WXKIT_ASSET="wxkit-aarch64-apple-darwin.tar.gz"; WXKIT_SHA="2e5063c92afd35135ec8ab47e1543c82ec67c5c4240f73852352760b97b42607" ;;
    *)     WXKIT_ASSET="wxkit-x86_64-apple-darwin.tar.gz"; WXKIT_SHA="e519b76d8999f1bf6bc8280ae54ffa63471bc0e5eb7ceb65c43040c5e6d9db9e" ;;
esac
if [ ! -f "$TOOL_DIR/wxkit" ]; then
    WXKIT_TGZ="$TOOL_DIR/$WXKIT_ASSET"
    if curl -fL --retry 2 --max-time 240 -o "$WXKIT_TGZ" \
        "https://github.com/liusheng22/wxkit/releases/download/v0.10.1/$WXKIT_ASSET" \
        && echo "$WXKIT_SHA  $WXKIT_TGZ" | shasum -a 256 -c - >/dev/null 2>&1; then
        mkdir -p "$TOOL_DIR/unpack"
        tar -xzf "$WXKIT_TGZ" -C "$TOOL_DIR/unpack"
        FOUND="$(find "$TOOL_DIR/unpack" -type f -name wxkit | head -n 1)"
        if [ -n "$FOUND" ]; then
            mv "$FOUND" "$TOOL_DIR/wxkit"
            chmod +x "$TOOL_DIR/wxkit"
        fi
        rm -rf "$TOOL_DIR/unpack" "$WXKIT_TGZ"
    else
        echo "警告：wxkit 下载失败（应用运行时仍可自动下载）" >&2
        rm -f "$WXKIT_TGZ"
    fi
fi
EXTRA_DATA=()
if [ -f "$TOOL_DIR/wxkit" ]; then
    EXTRA_DATA=(--add-binary "$TOOL_DIR/wxkit:copilot/extract/tools")
fi

$PY -m PyInstaller --noconfirm --clean --windowed --name "$NAME" \
    --collect-all webview \
    --collect-all httpx \
    --collect-all anytree \
    --hidden-import Crypto \
    --hidden-import Crypto.Cipher \
    --hidden-import Crypto.Cipher.AES \
    --collect-submodules copilot.extract.vendor.wecom \
    --add-data "copilot/assets:copilot/assets" \
    --add-data "copilot/extract/vendor:copilot/extract/vendor" \
    ${EXTRA_DATA[@]+"${EXTRA_DATA[@]}"} \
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

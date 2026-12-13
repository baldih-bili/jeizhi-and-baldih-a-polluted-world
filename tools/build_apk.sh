#!/usr/bin/env bash
# 《RBMK显示屏》Android APK 一键构建（必须在 Linux 上运行）
# python-for-android 不支持 Windows；WSL / Docker / Ubuntu 均可。
# 用法：bash tools/build_apk.sh          # debug APK
#       WURAN_APK_RELEASE=1 bash tools/build_apk.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== 环境检查 =="
for cmd in python3 git unzip zip javac; do
  command -v "$cmd" >/dev/null || { echo "缺少 $cmd，请先安装"; exit 1; }
done
python3 --version
javac -version

# 国内网络访问 git 服务常因 HTTP/2 断流（curl 92 / RPC failed / EOF / exit 128）。
# 强制 HTTP/1.1 + 大缓冲 + 不压缩 + 关闭低速超时，显著提高克隆成功率。
git config --global http.version HTTP/1.1
git config --global http.postBuffer 524288000
git config --global core.compression 0
git config --global http.lowSpeedLimit 0
git config --global http.lowSpeedTime 999999
echo "== Git 已设为 HTTP/1.1 + 大缓冲（规避 curl 92 断流）=="

# python-for-android 安装自身依赖时固定用 `pip install --user`；在 venv 里这会
# 直接报 "Can not perform a '--user' install. User site-packages are not visible"。
# 因此按 buildozer 官方推荐装到「用户目录」(--user)，不要再用 venv。
echo "== 安装 buildozer / Cython 到用户目录（--user）=="
python3 -m pip install --user --upgrade pip 2>/dev/null || true
if ! python3 -m pip install --user -q "Cython<3" buildozer virtualenv 2>/tmp/wuran-pip.err; then
  # Ubuntu 23+ 的外建环境可能要求 --break-system-packages
  cat /tmp/wuran-pip.err >&2
  echo "== 重试：加 --break-system-packages =="
  python3 -m pip install --user --break-system-packages -q "Cython<3" buildozer virtualenv
fi
USER_BIN="$(python3 -m site --user-base)/bin"
export PATH="$USER_BIN:$PATH"
command -v buildozer >/dev/null || { echo "buildozer 未安装成功，请把 $USER_BIN 加入 PATH"; exit 1; }
command -v cython >/dev/null || { echo "cython 未安装成功"; exit 1; }

# 隐私守卫：玩家昵称档案绝不能进包
if grep -q 'player_profile.json' buildozer.spec && grep -q 'exclude_patterns.*player_profile.json' buildozer.spec; then
  echo "== 隐私守卫：player_profile.json 已排除 =="
else
  echo "错误：buildozer.spec 未排除 data/player_profile.json"; exit 1
fi

# 预克隆 python-for-android：buildozer 内部克隆无 --depth、无重试，一旦断流整个构建
# 就 exit 128。这里先备好，buildozer 检测到目录存在且 URL 匹配就直接复用。
# 源站用 Gitee 镜像（GitHub 在国内常不可达），失败依次重试 3 次。
P4A_DIR="$ROOT/.buildozer/android/platform/python-for-android"
P4A_URL="https://gitee.com/mirrors/python-for-android.git"
if [ -d "$P4A_DIR/.git" ]; then
  echo "== p4a 已缓存：$P4A_DIR =="
else
  mkdir -p "$(dirname "$P4A_DIR")"
  ok=0
  for attempt in 1 2 3; do
    echo "== 预克隆 python-for-android（第 $attempt/3 次，源：Gitee 镜像）=="
    rm -rf "$P4A_DIR"
    if git clone -b master --single-branch "$P4A_URL" "$P4A_DIR"; then
      ok=1
      break
    fi
  done
  [ "$ok" = "1" ] || { echo "错误：python-for-android 预克隆失败，请检查网络"; exit 1; }
fi

echo "== 开始 Buildozer 构建（首次会下载 Android SDK/NDK，约 1~2GB）=="
if [ "${WURAN_APK_RELEASE:-0}" = "1" ]; then
  buildozer -v android release
else
  buildozer -v android debug
fi

APK=$(ls -t bin/*.apk 2>/dev/null | head -1 || true)
[ -n "$APK" ] || { echo "构建结束但未找到 bin/*.apk"; exit 1; }
mkdir -p dist
VER=$(sed -n 's/^VERSION *= *"\([^"]*\)".*/\1/p' src/core/version.py | head -1)
TARGET="dist/wuran-${VER}-android.apk"
cp "$APK" "$TARGET"
echo "== 产物：$TARGET =="

# 二次隐私体检：解包列表里不能出现昵称档案
if unzip -l "$TARGET" | grep -q 'player_profile.json'; then
  echo "错误：APK 内发现 player_profile.json，请检查 source.exclude_patterns"; exit 1
fi
echo "== 隐私体检通过 =="

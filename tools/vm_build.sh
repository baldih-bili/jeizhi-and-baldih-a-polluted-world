#!/usr/bin/env bash
# 在 Ubuntu VM 里一键构建 APK。
# 会从「当前脚本所在项目」复制一份干净源码到 $HOME 下的临时目录再构建，
# 避免共享文件夹（vboxsf/hgfs）的软链接与权限问题；产物拷回原项目 dist/。
#
# 用法：
#   bash tools/vm_build.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# 固定工作目录：.buildozer（SDK/NDK/p4a）与 .apk-venv 缓存可跨次复用，
# 避免每次随机临时目录导致几百 MB 依赖反复重下、也反复踩到 GitHub 断流。
WORK="${WURAN_APK_WORKDIR:-$HOME/wuran-apk-build}"
mkdir -p "$WORK"
echo "== 工作目录（固定，缓存可复用）：$WORK =="

echo "== 安装系统依赖（需要 sudo）=="
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  git zip unzip openjdk-17-jdk python3-venv python3-pip \
  build-essential autoconf automake libtool pkg-config \
  zlib1g-dev libncurses5-dev libncursesw5-dev libffi-dev libssl-dev \
  cmake patch make ccache

echo "== 复制源码到 VM 本地磁盘 =="
tar -C "$SRC" \
  --exclude=.git --exclude=.venv --exclude=dist --exclude=shots \
  --exclude=update --exclude=smoke_out --exclude=_lz --exclude=.workbuddy \
  --exclude=.buildozer --exclude=.apk-venv --exclude=bin \
  -cf - . | tar -C "$WORK" -xf -

echo "== 构建 =="
cd "$WORK"
bash tools/build_apk.sh

mkdir -p "$SRC/dist"
cp -v "$WORK"/dist/*.apk "$SRC/dist/"
echo "== 完成：APK 已拷回 $SRC/dist/ =="
echo "== 构建缓存保留在 $WORK（下次直接复用 SDK/NDK/p4a，无需重下）=="

# Android APK 构建说明

## 当前状态（2026-11-24）

- 游戏源码已完成移动端适配：触屏摇杆/按钮、Android 可写路径、自动更新降级、IME 导入修复。
- 构建配置已就绪：`buildozer.spec`、`p4a-recipes/pygame-ce/__init__.py`（pygame-ce 2.5.8 交叉编译配方）、`tools/build_apk.sh`、GitHub Actions 与 Gitee Go 流水线。
- **本机是 Windows，无法直接产出 APK**：`python-for-android` 只支持 Linux，且本环境 WSL 被执行策略拦截、无 Docker。请在 Linux / WSL / CI 上执行下面一条命令。

## 一键构建（Linux）

```bash
cd <项目根目录>
bash tools/build_apk.sh
```

脚本会：把 buildozer/Cython<3 装到**用户目录**（`pip --user`，不能用 venv——p4a 内部固定 `--user` 安装，venv 会报 `User site-packages are not visible`）→ 强制 git HTTP/1.1 → 预克隆 p4a（Gitee 镜像，带重试）→ 检查隐私排除项 → `buildozer -v android debug` → 把产物复制为 `dist/wuran-<版本>-android.apk` → 解包体检确认无 `player_profile.json`。

注：p4a 源已改为 Gitee 镜像（`buildozer.spec` 的 `p4a.url`），规避国内访问 GitHub 时的 HTTP/2 断流（`curl 92` / `exit 128`）。若构建中途断网，重跑即可——p4a 与 SDK/NDK 都缓存在 `.buildozer/`，不会重下。

**Ubuntu 虚拟机（共享文件夹）**：为避免 vboxsf/hgfs 的软链接与权限问题，先 `git clone` 到 VM 本地磁盘，再执行一键脚本（它会自动装系统依赖）：

```bash
git clone https://gitee.com/jiezhi-bililbli/a-polluted-world.git ~/wuran
cd ~/wuran
bash tools/vm_build.sh
```

若只能用共享目录，也可在共享目录的项目里直接执行 `bash tools/vm_build.sh`；脚本自己会把干净源码复制到 `$HOME` 下的临时目录再构建，并把 APK 拷回共享目录的 `dist/`。VM 建议分配 ≥4GB 内存、≥30GB 磁盘并开启 NAT 网络。

首次构建会自动下载 Android SDK/NDK（约 1~2GB），务必留足磁盘和时间。若本机已有 SDK，可先导出：

```bash
export ANDROIDSDK=/path/to/android-sdk
export ANDROIDNDK=/path/to/android-ndk
export ANDROIDAPI=34
```

安装到手机：

```bash
adb install -r dist/wuran-7.3-android.apk
```

## CI

- **GitHub Actions**：`.github/workflows/build-apk.yml`，推送 `v*` 标签或手动触发，产物为本 Actions 的 artifact `wuran-android-apk`。
- **Gitee Go**：`.workflow/apk.yml`，需在 Gitee 仓库开通 Gitee Go 并启用该流水线；同样支持手动触发。若你的 Gitee Go 版本提供 shell 步骤，可把 `build@golang` 换成 `build@shell`（脚本内容不变）。

> 两个流水线都只构建 debug APK（可直接安装）。发布用 `WURAN_APK_RELEASE=1 bash tools/build_apk.sh` 生成 release 包，但**需要自己准备签名密钥**，buildozer 默认用 debug 签名。

## 触屏操作

逻辑分辨率固定 1280×720，由 SDL 的 `SCALED|FULLSCREEN` 适配任意手机屏幕。

| 区域 | 操作 |
| --- | --- |
| 左下圆盘 | 虚拟摇杆移动；右侧「冲」键冲刺 |
| 右下大圆「火」 | 开火（支持蓄力）；右半屏任意处按住也能瞄准+开火 |
| 「交」/「换」/「枪」/「扫」 | 交互 / 换弹 / 切枪（滚轮同款） / 辐射扫描 |
| 「包」/「Ⅱ」 | 背包 / 暂停 |
| 其它区域 | 合成鼠标点击/拖拽，菜单、机关拼图等原样可用 |

实现位置：`src/core/mobile_input.py`，只把触摸翻译成键鼠事件与轴输入，不复制游戏逻辑。`data/settings.json` 的 `window.touch.force=true` 可在桌面强制开启触屏层做测试。

## 已知限制

1. **中文输入**：Android 没有 Windows IMM 通道，聊天只能依赖 SDL 的 TEXTINPUT/TEXTEDITING；部分输入法预编辑不可见，上屏可能延迟。
2. **联机**：使用同一 Wi-Fi 的 TCP/UDP 广播；部分路由器开启 AP 隔离会找不到房间，可直连 IP 规避。
3. **自动更新**：移动端完全禁用（原逻辑校验 Windows PE 的 `MZ` 头，下载 exe 也无法安装）。新版本需手动重装 APK。
4. **性能**：24k 行 Python + SDL2 在低端机上帧率可能偏低；`data/settings.json` 的 fps 可在构建前调低。
5. **隐私**：`data/player_profile.json` 已在 `buildozer.spec` 明确排除，脚本还会对最终 APK 解包体检。
6. **包体**：约 17MB 美术 + 34 段音频 + Python/SDL2 运行库，预计 APK 30~60MB。

## 常见构建问题

- `pygame-ce` 配方下载失败 → 检查 `https://github.com/pygame-community/pygame-ce/archive/refs/tags/2.5.8.tar.gz` 可达性。
- `NDK/API mismatch` → 固定 `android.api=34` / `android.ndk=27c` / `android.ndk_api=21`，清理 `.buildozer` 后重建。
- `No module named android` → `requirements` 里保留 `pyjnius`（`android.storage` 来自它）。
- 字体/贴图缺失 → 检查 `source.include_exts` 是否含 `png,wav,mp3,json`。

"""自动更新：检查版本 → 下载 → 替换自身（**替换完不自动重启**）。

**为什么替换完不自动拉起新进程**：
两个 `RBMK显示屏.exe` 短时间并存（旧进程还没退干净、新进程已监听 50021/UDP
发现端口）会抢端口、抢存档句柄，联机路径最容易在这里出错。所以更新完成后游戏
直接退出，由玩家自己重新打开——多按一次双击，换掉一整类时序 bug。

**为什么不用 .bat 去 taskkill 再替换**（这是最容易想到、也最容易翻车的做法）：

1. 强杀进程会丢掉收尾工作 —— 正在写的存档、socket 关闭、mixer 退出、
   显示模式复位。游戏自己退出才是干净的。
2. `taskkill /IM RBMK显示屏.exe` 是按**进程名**匹配的，玩家开着两个实例
   （比如一个联机房主 + 一个客户端）时会一起被杀。
3. 中文路径写进 .bat 会乱码：.bat 默认按 ANSI(GBK) 解码，用 UTF-8 写就变成
   一堆乱码路径，替换直接失败；`chcp 65001` 也救不了文件本身的解码方式。
4. 杀软对「杀掉进程 + 覆盖 exe」这套动作极其敏感，十个有九个被拦。

**这里的顺序反过来：先让游戏自己体面退出，替换放在退出之后。**

- 首选**不借助任何外部进程**：Windows 允许对**运行中**的 exe 改名
  （本机实测 `notepad.exe` → `RENAME_RUNNING: ok` / `COPY_OVER: ok`），
  于是 `自己 → xxx.exe.old` →「新包拷回原名」→「自己退出」。
- 改名失败（杀软锁文件 / 只读目录 / UAC 提权目录）才退到
  **PowerShell `-EncodedCommand`** 助手：它先等本进程 PID 消失，再替换。
  用 PowerShell 而不是 .bat，正是因为参数走 base64/UTF-16，中文路径零风险。
- 两条路都失败 → 不硬来：把新包路径摆到界面上，让玩家手动替换。

安全与回滚：
- 下载先写 `xxx.part`，校验（PE 头 / 大小 / 可选 sha256）通过才改成正式文件名；
- 替换前把旧 exe 留成 `.old`，中途失败自动回滚；
- 下次启动顺手删掉 `.old` 与残留 `.part`。
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

from src.core.paths import is_frozen, writable_dir
from src.core.version import VERSION

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# 状态机（只用于界面文案与按钮行为，别在别处复用它做逻辑判断）
S_IDLE = "idle"                # 还没查过
S_CHECKING = "checking"
S_LATEST = "latest"            # 已是最新
S_AVAILABLE = "available"      # 有新版本，等下载
S_DOWNLOADING = "downloading"
S_READY = "ready"              # 新包已就绪，可替换
S_ERROR = "error"
S_UNCONFIGURED = "unconfigured"   # 没配更新源（只能打开下载页）


def parse_version(text):
    """'5.1' / 'v5.1.2' / '被染的世界5.0.exe' → (5, 1, 2)。解析不出返回 ()。"""
    if not text:
        return ()
    import re
    m = re.search(r"(\d+)(?:[.．](\d+))?(?:[.．](\d+))?", str(text))
    if not m:
        return ()
    return tuple(int(x) for x in m.groups() if x is not None)


def version_tuple(text=VERSION):
    return parse_version(text)


def is_newer(remote, local=VERSION):
    """远端版本是否比本地新（缺位的段按 0 比）。"""
    a, b = parse_version(remote), parse_version(local)
    if not a:
        return False
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def _exe_path():
    """当前可执行文件路径（源码运行返回空串：那种情况不能自替换）。"""
    if not is_frozen():
        return ""
    return os.path.abspath(sys.executable)


def encode_url(url):
    """把 URL 里的中文/空格百分号编码，但保留已有的 %XX。

    为什么要这一步：`RBMK显示屏6.0.exe` 这种名字放进 URL 后，
    urllib 会把整个 URL 当 ASCII 编码发请求 → 直接 `UnicodeEncodeError`。
    实测（本机自测服务）确实炸过，所以所有请求入口都先过这一层。
    """
    from urllib.parse import quote, urlsplit, urlunsplit
    try:
        p = urlsplit(str(url))
        if not p.scheme:
            return str(url)
        path = quote(p.path, safe="/%:@&=+$,~!*'()")
        query = quote(p.query, safe="=&%:@+$,/~!*'()?")
        return urlunsplit((p.scheme, p.netloc, path, query, p.fragment))
    except ValueError:
        return str(url)


class UpdateInfo:
    """一条可用的更新：版本 / 直链 / 大小 / 哈希 / 说明。"""

    __slots__ = ("version", "url", "size", "sha256", "notes", "name")

    def __init__(self, version, url, size=0, sha256="", notes="", name=""):
        self.version = str(version or "")
        self.url = str(url or "")
        self.size = int(size or 0)
        self.sha256 = str(sha256 or "").lower()
        self.notes = str(notes or "")
        self.name = str(name or "") or f"wuran-{self.version}.exe"

    def __repr__(self):
        return f"<UpdateInfo {self.version} {self.size}B>"


class Updater:
    """一个实例常驻 GameManager；所有网络动作都在后台线程里跑。

    线程只写 `state / progress / info / message` 几个简单属性（GIL 下安全），
    界面读它们画状态；**不要**从线程里碰 pygame。
    """

    def __init__(self, config, game=None):
        self.config = config
        self.game = game
        cfg = (config.get("update.json") or {}) if config is not None else {}
        # Android 上自动更新没有任何意义：校验的是 Windows PE（MZ）头，下载下来的 exe
        # 也装不了。整条链路（含设置界面的按钮）在移动端直接禁用。
        mobile = sys.platform in ("android", "ios")
        self.enabled = bool(cfg.get("enabled", True)) and not mobile
        self.check_on_start = bool(cfg.get("check_on_start", True)) and not mobile
        self.check_delay = float(cfg.get("check_delay", 1.0))
        self.timeout = float(cfg.get("timeout", 8.0))
        self.auto_download = bool(cfg.get("auto_download", False))
        self.manifest_url = str(cfg.get("manifest_url", "") or "")
        self.download_page = str(cfg.get("download_page", "") or "")
        self.page_password = str(cfg.get("page_password", "") or "")

        self.state = S_IDLE if self.manifest_url else S_UNCONFIGURED
        self.message = ""
        self.info = None            # UpdateInfo
        self.progress = 0.0         # 0..1
        self.downloaded = ""        # 已下好的新包绝对路径
        self._raw_cfg = cfg
        self._thread = None
        self._delay_left = self.check_delay
        self._start_checked = False
        self.ensure_user_config()

    # ------------------------------------------------------------ 首次落地
    def ensure_user_config(self):
        """把包内的默认 update.json 复制到 exe 所在目录，**只写一次**。

        目的是「换更新源不用重新打包」：`Config.load()` 优先读可写目录里的同名
        文件，所以发布后直接改 exe 旁边的 `data/update.json` 就能生效。
        源码运行时不动（源文件本身就是可编辑的）。
        """
        if not is_frozen() or not self._raw_cfg:
            return
        dst = os.path.join(writable_dir(), "data", "update.json")
        if os.path.exists(dst):
            return
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8") as f:
                json.dump(self._raw_cfg, f, ensure_ascii=False, indent=2)
            self._log(f"已生成可编辑的更新配置：{dst}")
        except OSError as e:
            self._log(f"生成更新配置失败：{e}")

    # ------------------------------------------------------------ 工具
    @property
    def busy(self):
        return self.state in (S_CHECKING, S_DOWNLOADING)

    @property
    def available(self):
        return self.state in (S_AVAILABLE, S_DOWNLOADING, S_READY)

    @property
    def ready(self):
        return self.state == S_READY

    def _update_dir(self):
        d = os.path.join(writable_dir(), "update")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return d

    def _set(self, state, message=""):
        self.state = state
        self.message = message

    # ------------------------------------------------------------ 启动清理
    def cleanup(self):
        """删掉上一次更新留下的 .old 与半截 .part（失败无所谓，纯清理）。"""
        exe = _exe_path()
        if exe:
            old = exe + ".old"
            if os.path.exists(old):
                try:
                    os.remove(old)
                except OSError:
                    pass
        # 更新换了文件名时，旧包不在 exe+'.old'，按上次记的清单删
        pending = self._cleanup_file()
        if os.path.exists(pending):
            try:
                with open(pending, encoding="utf-8") as f:
                    items = json.load(f) or []
            except (OSError, ValueError):
                items = []
            left = []
            for item in items if isinstance(items, list) else []:
                try:
                    if os.path.exists(item):
                        os.remove(item)
                except OSError:
                    left.append(item)       # 还被占着（联机另一实例）就留着下次再删
            try:
                if left:
                    with open(pending, "w", encoding="utf-8") as f:
                        json.dump(left, f, ensure_ascii=False, indent=1)
                else:
                    os.remove(pending)
            except OSError:
                pass
        upd = self._update_dir()
        try:
            for name in os.listdir(upd):
                if name.endswith(".part"):
                    try:
                        os.remove(os.path.join(upd, name))
                    except OSError:
                        pass
        except OSError:
            pass

    # ------------------------------------------------------------ 每帧
    def tick(self, dt):
        """开场延时自动检查一次（只在主菜单，不打扰对局）。"""
        if not self.enabled or not self.check_on_start or self._start_checked:
            return
        if not self.manifest_url and not self.download_page:
            self._start_checked = True
            return
        game = self.game
        if game is not None:
            # 只在这几个「闲着」的界面自动查：对局里查更新毫无意义还会抢带宽
            try:
                from src.core.game_state import GameState
                if game.machine.current_name not in (GameState.MENU, GameState.LAN,
                                                     GameState.ROOM):
                    return
            except Exception:
                pass
        self._delay_left -= dt
        if self._delay_left > 0:
            return
        self._start_checked = True
        self.check_async()

    # ------------------------------------------------------------ 检查
    def check_async(self):
        if self.busy:
            return False
        if not self.manifest_url:
            self._set(S_UNCONFIGURED, "没有配置更新源 · 按 Enter 打开下载页")
            return False
        self._set(S_CHECKING, "正在检查更新…")
        self._thread = threading.Thread(target=self._check_worker, daemon=True)
        self._thread.start()
        return True

    def _check_worker(self):
        try:
            raw = self._http_get(self.manifest_url)
            data = json.loads(raw.decode("utf-8", "ignore"))
            if not isinstance(data, dict):
                raise ValueError("清单格式不对")
            ver = str(data.get("version", "") or "")
            url = str(data.get("url", "") or "")
            if not ver or not url:
                raise ValueError("清单缺 version / url")
            if not is_newer(ver):
                self._set(S_LATEST, f"已是最新版本 v{VERSION}")
                return
            self.info = UpdateInfo(ver, url, data.get("size", 0),
                                   data.get("sha256", ""),
                                   data.get("notes", ""),
                                   data.get("name", ""))
            self._set(S_AVAILABLE, f"发现新版本 v{ver}")
            if self.auto_download:
                self.download_async()
        except Exception as e:          # noqa: BLE001 网络/JSON 什么都可能出错
            self._set(S_ERROR, f"检查失败：{type(e).__name__}")
            self._log(f"检查更新失败：{e}")

    # ------------------------------------------------------------ 下载
    def download_async(self):
        if self.busy or self.info is None:
            return False
        self._set(S_DOWNLOADING, f"正在下载 v{self.info.version}…")
        self.progress = 0.0
        self._thread = threading.Thread(target=self._download_worker, daemon=True)
        self._thread.start()
        return True

    def _download_worker(self):
        info = self.info
        if info is None:
            self._set(S_ERROR, "没有可下载的版本")
            return
        name = os.path.basename(info.name or f"wuran-{info.version}.exe")
        if not name.lower().endswith(".exe"):
            name += ".exe"
        part = os.path.join(self._update_dir(), name + ".part")
        final = os.path.join(self._update_dir(), name)
        try:
            req = urllib.request.Request(encode_url(info.url),
                                         headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=max(15.0, self.timeout * 4)) as r:
                total = int(r.headers.get("Content-Length") or info.size or 0)
                got = 0
                with open(part, "wb") as f:
                    while True:
                        chunk = r.read(64 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        if total > 0:
                            self.progress = min(0.999, got / total)
                size = got
            if info.size and abs(size - info.size) > 1024:
                raise ValueError(f"大小不符（{size} ≠ {info.size}）")
            self._verify_exe(part, info.sha256)
            os.replace(part, final)
            self.downloaded = final
            self.progress = 1.0
            self._set(S_READY, f"v{info.version} 已下载 · 按 Enter 立即更新")
        except Exception as e:          # noqa: BLE001
            self.progress = 0.0
            self._set(S_ERROR, f"下载失败：{type(e).__name__}")
            self._log(f"下载失败：{e}")
            try:
                if os.path.exists(part):
                    os.remove(part)
            except OSError:
                pass

    def _verify_exe(self, path, sha256=""):
        """PE 头 + 大小下限 + 可选 sha256。防的是「下回来的是个 HTML 错误页」。"""
        size = os.path.getsize(path)
        if size < 4 * 1024 * 1024:
            raise ValueError(f"文件太小（{size} B），大概是错误页")
        with open(path, "rb") as f:
            head = f.read(2)
        if head != b"MZ":
            raise ValueError("不是 Windows 可执行文件")
        if sha256:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for blk in iter(lambda: f.read(1 << 20), b""):
                    h.update(blk)
            if h.hexdigest().lower() != sha256.lower():
                raise ValueError("sha256 校验失败")

    # ------------------------------------------------------------ 替换（默认不重启）
    def apply_update(self, restart=False):
        """把下好的新包换到当前 exe 的位置。返回 (ok, 提示文案)。

        **默认 restart=False：替换完就让游戏退出，由玩家自己重新打开。**
        原因：更新后自动拉起新进程，会和还没退干净的旧进程/联机会话抢端口与
        存档句柄，联机路径也容易出错；让玩家手动重开最稳。

        分三级：
        1. 进程内改名 + 拷贝（实测可行，零外部进程）；
        2. 失败 → PowerShell 助手：等本进程退出后再换；
        3. 再失败 → 只提示路径，让玩家手动替换（绝不半途而废地动文件）。
        """
        exe = _exe_path()
        new = self.downloaded
        if not exe:
            return False, "源码运行时不能自动替换，请直接拉取新代码"
        if not new or not os.path.exists(new):
            return False, "还没有下载好的更新包"
        # 更新后落到哪个文件名：**用下载包自己的名字**（wuran-7.6.exe），
        # 这样玩家文件夹里看到的名字一定带新版本号，不会出现「叫 7.3 实际是 7.5」。
        target = self._target_exe(exe, new)
        same = os.path.normcase(os.path.abspath(target)) == \
            os.path.normcase(os.path.abspath(exe))
        old = (target if same else exe) + ".old"
        try:
            if os.path.exists(old):
                os.remove(old)
        except OSError:
            pass
        try:
            os.replace(exe, old)            # 运行中的 exe 也可以改名
            try:
                self._install_package(new, target)
            except OSError:
                # 拷贝失败：立刻把旧包放回去，别留一个没有 exe 的目录
                try:
                    os.replace(old, exe)
                except OSError:
                    pass
                raise
            try:
                if os.path.normcase(os.path.abspath(new)) != \
                        os.path.normcase(os.path.abspath(target)):
                    os.remove(new)
            except OSError:
                pass
            if not same:
                # 文件名变了：下一次启动按 exe+'.old' 已经找不到这份旧包，先记账
                self._remember_cleanup(old)
            if restart:
                subprocess.Popen([target], cwd=os.path.dirname(target), close_fds=True)
            self._set(S_LATEST, "更新已就位 · 请重新打开游戏")
            self._log(f"更新完成（进程内替换 → {os.path.basename(target)}）")
            return True, ("更新完成，请重新打开游戏" if not restart
                          else "更新完成，正在重启")
        except OSError as e:
            self._log(f"进程内替换失败：{e}，改用后台助手")
        if self._spawn_helper(exe, new, old, target=target, restart=restart):
            self._set(S_LATEST, "正在退出并替换…")
            return True, ("即将退出并替换，完成后请重新打开游戏" if not restart
                          else "即将退出，替换后自动重启")
        return False, f"自动替换失败，请手动用 {os.path.basename(new)} 覆盖 {os.path.basename(exe)}"

    @staticmethod
    def _target_exe(exe, new):
        """新包应该落在哪个路径：沿用下载包的文件名（保底补 .exe）。"""
        name = os.path.basename(new) or os.path.basename(exe)
        if not name.lower().endswith(".exe"):
            name += ".exe"
        return os.path.join(os.path.dirname(exe), name)

    def _install_package(self, new, target):
        """把新包放到 target。同盘优先用 os.replace（原子、不占双份空间）。"""
        same = os.path.normcase(os.path.abspath(new)) == os.path.normcase(os.path.abspath(target))
        if same:
            return                          # 已经是目标文件，别自己删自己
        try:
            os.replace(new, target)
            return
        except OSError:
            pass
        self._copy_exe(new, target)
        try:
            os.remove(new)
        except OSError:
            pass

    # ------------------------------------------------------------ 旧包记账
    def _cleanup_file(self):
        return os.path.join(self._update_dir(), "cleanup.json")

    def _remember_cleanup(self, path):
        """记下「下次启动要删的旧 exe」。

        文件名变了以后 `exe + '.old'` 找不到上一份旧包，只能先写个清单。
        """
        try:
            p = self._cleanup_file()
            items = []
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        items = json.load(f) or []
                except (OSError, ValueError):
                    items = []
            if not isinstance(items, list):
                items = []
            if path not in items:
                items.append(path)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def apply_and_restart(self, restart=True):
        """旧名字的兼容入口（设置界面早期调用过）。"""
        return self.apply_update(restart=restart)

    def _copy_exe(self, src, dst):
        """拷贝并尽量保留属性；一次性读完再落盘，避免半个文件。"""
        with open(src, "rb") as f:
            data = f.read()
        with open(dst, "wb") as f:
            f.write(data)
        try:
            os.chmod(dst, 0o755)
        except OSError:
            pass

    def _spawn_helper(self, exe, new, old, target=None, restart=False):
        """PowerShell 编码命令：等本进程退出 → 替换（可选重启）。

        路径通过 base64/UTF-16 传递，中文目录不会乱码（.bat 会）。
        `target` 是更新后要落到的文件名（默认沿用原 exe 名）。
        """
        if os.name != "nt":
            return False
        target = target or exe
        q = lambda p: str(p).replace("'", "''")     # noqa: E731  PS 单引号转义
        script = (
            f"$pid0={os.getpid()}\n"
            "try { while (Get-Process -Id $pid0 -ErrorAction Stop) "
            "{ Start-Sleep -Milliseconds 300 } } catch { }\n"
            "Start-Sleep -Milliseconds 500\n"
            f"try {{ if (Test-Path '{q(old)}') {{ Remove-Item '{q(old)}' -Force }} }} catch {{ }}\n"
            f"try {{ if (Test-Path '{q(exe)}') {{ Move-Item '{q(exe)}' '{q(old)}' -Force }} }} catch {{ }}\n"
            f"try {{ Move-Item '{q(new)}' '{q(target)}' -Force }} catch {{ }}\n"
            + (f"if (Test-Path '{q(target)}') {{ Start-Process '{q(target)}' }}\n"
               if restart else "")
        )
        try:
            enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive",
                 "-WindowStyle", "Hidden", "-EncodedCommand", enc],
                cwd=os.path.dirname(exe), close_fds=True)
            return True
        except OSError as e:
            self._log(f"后台助手启动失败：{e}")
            return False

    # ------------------------------------------------------------ 手动更新
    def open_page(self):
        """打开下载页（蓝奏云）。自动更新没配源时，这条路永远可用。"""
        url = self.download_page
        if not url:
            return False
        try:
            import webbrowser
            webbrowser.open(url)
            self._log(f"打开下载页：{url}")
            return True
        except Exception as e:          # noqa: BLE001
            self._log(f"打开浏览器失败：{e}")
            return False

    # ------------------------------------------------------------ 内部
    def _http_get(self, url):
        req = urllib.request.Request(encode_url(url), headers={
            "User-Agent": UA,
            # Gitee / GitHub raw 都吃这一套；带个 Accept 更像正常客户端
            "Accept": "application/json, */*",
        })
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read()

    def _log(self, text):
        game = self.game
        try:
            if game is not None and getattr(game, "log", None) is not None:
                game.log.add("SYS", f"[更新] {text}")
        except Exception:
            pass

    # ------------------------------------------------------------ 界面文案
    def status_text(self):
        """设置界面那一行右边显示什么 —— **只讲状态，不讲按什么键**。

        「按 Enter 干什么」由 `action_text()` 单独给，两者分开放是因为
        中文状态串一长就会和右侧提示撞在一起（1080 宽下只够 250px）。
        """
        st = self.state
        if st == S_CHECKING:
            return "检查中…"
        if st == S_DOWNLOADING:
            return f"下载中 {int(self.progress * 100)}%"
        if st == S_AVAILABLE:
            return f"v{self.info.version} 可用" if self.info else "可更新"
        if st == S_READY:
            return f"v{self.info.version} 已就绪" if self.info else "已就绪"
        if st == S_LATEST:
            return f"已是最新 v{VERSION}"
        if st == S_ERROR:
            return "检查失败"
        if st == S_UNCONFIGURED:
            return "未配置更新源"
        return "未检查"

    def action_text(self):
        """那一行右边的小提示：按 Enter 会发生什么。"""
        st = self.state
        if st == S_AVAILABLE:
            return "Enter 下载"
        if st == S_READY:
            return "Enter 更新并退出"
        if st == S_UNCONFIGURED:
            return "Enter 打开下载页"
        if st == S_ERROR:
            return "Enter 重试"
        if st in (S_CHECKING, S_DOWNLOADING):
            return "稍等…"
        if st == S_LATEST:
            return "Enter 重新检查"
        return "Enter 检查"

"""外部下载器引导（v7.22）：先取 aria2，重启后用它接管分片下载。

## 为什么需要「引导 + 重启」

src/core/video_assets.py 的实测结论：源站按 TCP 连接限速 ~1.95MB/s、且完全忽略
`Range`。所以提速只能靠**分片级并发**（很多条连接各下一个 4MB 分片）。

内置的分片并发器已经能做到这一点（8→24 连接自适应）。aria2 的价值在于：

* 成熟的重试 / 退避 / 多源 / 预分配；
* 将来接入**支持 Range 的镜像**时，单文件也能 `-x16` 并行（内置器要另写）；
* 玩家与社区对它的信任度。

但这些都要先「有 aria2」——于是第一次启动时：

```
单连接下 aria2c.exe(5.6MB, ~3s) → sha256 校验 → bin/aria2c.exe
    → 写 data/relaunch.json → 游戏自己重启 → BOOT 探活 → aria2 接管下载
```

**为什么要重启**：aria2 是一个独立进程，而我们眼下正在用内置下载器跑着同一个
下载任务。两条路同时写同一批分片文件会互相踩；切换的干净时机是「新一次启动」。

## 路径安全（最容易踩的坑）

重启**只走这一条路**：`Popen([sys.executable], cwd=exe 目录)`，argv 为空，
意图放 `data/relaunch.json`。绝不生成 .bat、绝不 `cmd /c start`、绝不 `os.startfile`、
绝不 `os.execv`。原因见 `relaunch()` 的注释与 docs/方案-下载加速与aria2接入.md。

## 约束

* 探活（`aria2c --version`）不过就删掉、回退内置下载器，7 天内不再试；
* 重启次数 ≤ 2（写进标记），避免「无限自启」；
* 只在 BOOT 阶段重启（此时还没绑任何端口），把「建不了房」的风险面压到 0；
* Android 无 aria2，整体禁用。
"""

import json
import os
import subprocess
import sys
import threading
import time

from src.core.paths import is_android, resource_dir, writable_dir
from src.core.video_assets import download_one, video_dir, CHUNK

APP_DIR = ""                    # 由 GameManager 注入口令？不需要，全部现算
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

RELAUNCH_NAME = "relaunch.json"
STATE_NAME = "downloader.json"
RETRY_DAYS = 7


def _bin_dir():
    return os.path.join(writable_dir(), "bin")


def _data_dir():
    return os.path.join(writable_dir(), "data")


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default if default is not None else {}


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Aria2Engine:
    """把 aria2c 当成「分片下载执行器」，进度靠扫目录算出来（不启用 RPC）。

    不启用 `--enable-rpc` 是刻意的：RPC 要开本地端口，会和防火墙/端口占用打架，
    而我们的分片本身就是离散文件，扫一眼目录就知道完成了多少。
    """

    def __init__(self, path):
        self.path = path
        self.proc = None

    def available(self):
        return bool(self.path) and os.path.isfile(self.path)

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:                      # noqa: BLE001
                try:
                    p.kill()
                except Exception:
                    pass

    # ---- 主流程 ---------------------------------------------------
    def run(self, va, todo):
        """在 va 的后台线程里同步跑：返回「是否把待下分片全拿到」。"""
        tasks = va.pending_shards()
        if not tasks:
            return True
        d = video_dir()
        lst_dir = os.path.join(d, ".aria2")
        try:
            os.makedirs(lst_dir, exist_ok=True)
        except OSError:
            return False
        lst = os.path.join(lst_dir, "shards.txt")
        with open(lst, "w", encoding="utf-8", newline="\n") as f:
            for t in tasks:
                f.write(f"{t['url']}\n  out={t['name']}\n  dir={d}\n")
        args = [
            self.path,
            "--no-conf",                       # 不读玩家全局配置，行为可复现
            "--enable-rpc=false",
            f"--dir={d}",
            f"--input-file={lst}",
            f"--max-concurrent-downloads={max(4, int(va.conns))}",
            "--split=1", "--max-connection-per-server=1",   # 源不支持 Range
            "--min-split-size=4M",
            "--continue=false",
            "--auto-save-interval=0",
            "--file-allocation=none",
            "--auto-file-renaming=false", "--allow-overwrite=true",
            "--max-tries=5", "--retry-wait=1",
            "--lowest-speed-limit=0",
            "--summary-interval=0", "--console-log-level=warn",
            "--http-accept-gzip=false",
        ]
        try:
            self.proc = subprocess.Popen(
                args, cwd=d, close_fds=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError as e:
            va._emit("log", f"aria2 启动失败（{e}），回退内置下载器")
            return False

        base = getattr(va, "_base", 0)
        try:
            while True:
                rc = self.proc.poll()
                got = self._scan(va, tasks, base)
                va.done = min(va.total, got) if va.total else got
                va._emit("done", va.done)
                if rc is not None:
                    break
                if va._stop:
                    self.stop()
                    return False
                time.sleep(0.2)
        finally:
            self.proc = None
        left = self._remaining(va, tasks)
        if left:
            va._emit("log", f"aria2 结束（剩余 {left / 1048576:.1f}MB 未完成），回退内置下载器")
            return False
        return True

    # ---- 进度 -----------------------------------------------------
    def _scan(self, va, tasks, base):
        d = video_dir()
        have = 0
        for t in tasks:
            try:
                if os.path.getsize(os.path.join(d, t["name"])) == t["size"]:
                    have += t["size"]
                    continue
            except OSError:
                pass
            # 在飞的也算进去：界面别一格一格跳
            try:
                part = os.path.getsize(os.path.join(d, t["name"] + ".aria2"))
            except OSError:
                part = 0
            have += min(part, t["size"]) if part else 0
        return base + have

    def _remaining(self, va, tasks):
        d = video_dir()
        left = 0
        for t in tasks:
            try:
                if os.path.getsize(os.path.join(d, t["name"])) == t["size"]:
                    continue
            except OSError:
                pass
            left += t["size"]
        return left


class Downloader:
    """aria2 的引导 / 探活 / 重启调度。全部失败也只是一句「用内置的」。"""

    def __init__(self, game):
        self.game = game
        self.state = "idle"        # idle / download / ready / failed
        self.error = ""
        self.progress = 0.0
        self.detail = ""
        self._thread = None
        self._probe = None         # None=未探活，True/False=结果
        self.marker = _read_json(os.path.join(writable_dir(), "data", RELAUNCH_NAME), None)

    # ---- 路径 -----------------------------------------------------
    @property
    def exe_path(self):
        name = str((self.game.video_assets.dl_cfg or {}).get("name", "aria2c.exe"))
        return os.path.join(_bin_dir(), name)

    @property
    def cfg(self):
        return self.game.video_assets.dl_cfg or {}

    def source_url(self):
        va = self.game.video_assets
        name = self.cfg.get("name", "aria2c.exe")
        base = va.base if va.base.endswith("/") else va.base + "/"
        return base + name

    # ---- 探活 -----------------------------------------------------
    def probe(self, force=False):
        if is_android():
            self._probe = False
            return False
        if self._probe is not None and not force:
            return self._probe
        path = self.exe_path
        if not os.path.isfile(path) or os.path.getsize(path) < 1 << 20:
            self._probe = False
            return False
        want = str(self.cfg.get("sha256", "") or "")
        if want:
            from src.core.video_assets import _sha256
            try:
                if _sha256(path).lower() != want.lower():
                    self._drop_bin("sha256 不符")
                    self._probe = False
                    return False
            except OSError:
                self._probe = False
                return False
        try:
            r = subprocess.run(
                [path, "--version"], capture_output=True, timeout=6,
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
            out = (r.stdout or b"") + (r.stderr or b"")
            ok = b"aria2 version" in out.lower()
        except (OSError, subprocess.SubprocessError):
            ok = False
        if not ok:
            self._drop_bin("探活失败")
        self._probe = ok
        return ok

    def _drop_bin(self, why):
        try:
            os.remove(self.exe_path)
        except OSError:
            pass
        st = _read_json(os.path.join(_data_dir(), STATE_NAME), {})
        st.update({"disabled_why": why, "disabled_at": time.time()})
        _write_json(os.path.join(_data_dir(), STATE_NAME), st)
        self._log(f"aria2 不可用（{why}），使用内置下载器")

    def disabled_recently(self):
        st = _read_json(os.path.join(_data_dir(), STATE_NAME), {})
        t = float(st.get("disabled_at", 0) or 0)
        return bool(t) and (time.time() - t) < RETRY_DAYS * 86400

    # ---- 引导 -----------------------------------------------------
    @property
    def ready(self):
        return self.state == "ready" and self.probe()

    def ensure_async(self):
        """后台把 aria2 下回来（与素材下载并行，互不抢）。"""
        if is_android() or not self.cfg:
            return False
        if self._thread is not None and self._thread.is_alive():
            return False
        if self.ready:
            self.state = "ready"
            return False
        if self.disabled_recently():
            self.state = "failed"
            return False
        self.state = "download"
        self.error = ""
        self._thread = threading.Thread(target=self._worker, name="aria2-boot", daemon=True)
        self._thread.start()
        return True

    def _worker(self):
        try:
            os.makedirs(_bin_dir(), exist_ok=True)
            self.detail = "获取加速下载器"
            download_one(self.source_url(), self.exe_path,
                         int(self.cfg.get("size", 0) or 0),
                         str(self.cfg.get("sha256", "") or ""),
                         on_bytes=lambda n: setattr(
                             self, "progress", min(1.0, n / max(1, int(self.cfg.get("size", 1))))),
                         timeout=20, retries=2)
            if self.probe(force=True):
                self.state = "ready"
                self.progress = 1.0
                self.detail = "加速下载器已就绪"
                self._log("加速下载器（aria2）已就绪 · 重启后生效")
            else:
                self.state = "failed"
        except Exception as e:                     # noqa: BLE001
            self.state = "failed"
            self.error = f"{type(e).__name__}"
            self._log(f"获取 aria2 失败：{type(e).__name__}")

    # ---- 重启标记 -------------------------------------------------
    def _marker_path(self):
        return os.path.join(writable_dir(), "data", RELAUNCH_NAME)

    def take_marker(self):
        """启动时消费「要切成 aria2」的标记：返回可用的引擎，否则 None。"""
        mk = _read_json(self._marker_path(), None)
        self.marker = mk
        if not mk:
            return None
        try:
            os.remove(self._marker_path())
        except OSError:
            pass
        if int(mk.get("attempt", 1)) > 2:
            self._log("重启尝试次数超限，使用内置下载器")
            return None
        if not self.probe():
            self._log("重启后 aria2 探活失败，回退内置下载器")
            return None
        return Aria2Engine(self.exe_path)

    def pending_marker(self):
        mk = _read_json(self._marker_path(), None)
        return bool(mk)

    # ---- 重启 -----------------------------------------------------
    def relaunch(self, why="aria2"):
        """从游戏内部重启自己。**不传 argv、不换 cwd、不换环境。**

        为什么这么讲究（每一条都对应一类真实故障）：

        * `cwd=exe 目录`：`paths.writable_dir()` 冻结后按 `sys.executable` 算，
          但 `video/`、`saves/`、`data/` 的旧相对逻辑都依赖工作目录一致；
          cwd 一变，玩家就会「存档没了 / 素材要重下」。
        * argv 为空：玩家快捷方式、Steam 启动参数、`WURAN_SELFTEST` 之类的历史
          参数会被带进新进程 → 新进程直接跑自检或进测试模式。
        * 清洗 `WURAN_LAN_PORT` / `WURAN_LAN_DISC_PORT`：不清就会绑到测试端口，
          表现为「联机大厅看不到房间 / 加不进房间」。
        * `os._exit(0)` 前必须 `_cleanup()`：网络 socket 未释放，新进程建
          房时 `EADDRINUSE`，同样是「建不了房」。
        * 不用 `os.execv`：Windows 上原地替换进程对已加载的 SDL/音频句柄不可靠。
        * 不用 .bat / `cmd /c start` / `os.startfile`：工作目录与父进程不确定，
          还可能被安全软件拦一道。
        """
        g = self.game
        attempt = int((_read_json(self._marker_path(), {}) or {}).get("attempt", 0)) + 1
        from src.core.version import VERSION
        _write_json(self._marker_path(), {
            "why": why, "at": time.time(), "attempt": attempt, "version": VERSION,
        })
        self._log(f"准备重启以启用 {why}（第 {attempt} 次）")
        self._cleanup()
        frozen = getattr(sys, "frozen", False)
        if frozen:
            cmd = [sys.executable]
            cwd = os.path.dirname(os.path.abspath(sys.executable))
        else:
            root = resource_dir()
            cmd = [sys.executable, os.path.join(root, "main.py")]
            cwd = root
        env = os.environ.copy()
        for k in ("WURAN_SELFTEST", "WURAN_LAN_PORT", "WURAN_LAN_DISC_PORT",
                  "PYTHONPATH", "PYTHONHOME"):
            env.pop(k, None)
        flags = 0
        if os.name == "nt":
            flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(cmd, cwd=cwd, env=env, close_fds=True,
                             creationflags=flags)
        except OSError as e:
            self._log(f"重启失败：{e}（继续用内置下载器）")
            try:
                os.remove(self._marker_path())
            except OSError:
                pass
            return False
        import pygame
        pygame.quit()
        os._exit(0)
        return True

    def _cleanup(self):
        """按序释放：先网络，再音频，再日志，最后图形。

        顺序反了最容易翻车：图形先关，UDP 发现线程可能还抱着 socket 多活
        几百毫秒，新进程 `bind(50021)` 直接失败 → 房主建不了房。
        """
        g = self.game
        try:
            if g is not None and getattr(g, "lan", None) is not None:
                g.lan.shutdown()
        except Exception:                          # noqa: BLE001
            pass
        try:
            g.audio.stop_all()
        except Exception:                          # noqa: BLE001
            pass
        try:
            g.log.info("进程重启（切换下载器）")
        except Exception:                          # noqa: BLE001
            pass

    def _log(self, text):
        try:
            self.game.log.add("SYS", text)
        except Exception:                          # noqa: BLE001
            pass

"""房主端：TCP 服务端 + 房间状态权威（C/S 里的 S）。

线程模型：
- 主线程（游戏循环）只调 `update()`：accept 新连接、从 `inbox` 取消息、broadcast。
- 每个连接两条守护线程：读线程（recv → 切帧 → 塞 inbox）与写线程（send_q → sendall）。
  这样任何一端的网络卡顿都只堵住自己那条线程，绝不会拖住渲染。

房间权威：谁进来了、第几号位、准没准备，全部由这里说了算，客户端只是展示。
"""

import hashlib
import queue
import socket
import threading
import time

from src.net import protocol as P


def _hash_password(text):
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _Conn:
    """一条客户端连接：读线程 + 写线程 + 发送队列。"""

    def __init__(self, sock, addr, pid, inbox):
        self.sock = sock
        self.addr = addr
        self.pid = pid
        self.inbox = inbox
        self.send_q = queue.Queue(maxsize=512)
        self.alive = True
        self.last_seen = time.monotonic()
        self._buf = b""
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._writer = threading.Thread(target=self._write_loop, daemon=True)
        self._reader.start()
        self._writer.start()

    def send(self, pkt):
        if not self.alive:
            return
        try:
            self.send_q.put_nowait(P.frame(pkt))
        except queue.Full:
            self.kill()                  # 对端长期不收包：直接断开，别让队列无限长

    def _read_loop(self):
        while self.alive:
            try:
                data = self.sock.recv(16384)
            except OSError:
                break
            if not data:
                break
            self.last_seen = time.monotonic()
            self._buf += data
            pkts, self._buf = P.unpack(self._buf)
            for pkt in pkts:
                self.inbox.put((self.pid, pkt))
        self.alive = False

    def _write_loop(self):
        while self.alive:
            try:
                data = self.send_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.sock.sendall(data)
            except OSError:
                break
        self.alive = False

    def send_now(self, pkt):
        """同步发送（仅用于「拒绝后立即断开」这类必须保证送达的包）。"""
        try:
            self.sock.sendall(P.frame(pkt))
            return True
        except OSError:
            return False

    def kill(self):
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class LanHost:
    """房主端房间：开房、接纳玩家、维护准备状态、对外广播全量状态。"""

    def __init__(self, config, nickname):
        self.config = config
        rc = config.get("net.json").get("room", {})
        nc = config.get("net.json").get("net", {})
        self.port = int(rc.get("port", 50021))
        self.max_players = int(rc.get("max_players", 4))
        self.default_name = rc.get("default_room_name", "房间")
        self.nickname = nickname
        self.heartbeat_timeout = float(nc.get("heartbeat_timeout", 8.0))

        self.listener = None
        self.conns = {}                  # pid -> _Conn
        self.inbox = queue.Queue()       # 各读线程投递的 (pid, pkt)，主线程消费
        self.players = {}                # pid -> {"pid","name","slot","ready","host"}
        self.room_name = self.default_name
        self.password_hash = ""
        self.running = False
        self.error = ""
        self._next_slot = 2              # 房主占 1 号位
        self._last_state_broadcast = 0.0
        self.dirty = False               # 状态变了，下次 update 广播
        self.start_requested = False     # 第三阶段用

        # 开局流程（第三阶段）：idle → loading（等人加载完）→ countdown（3s）
        #                   → started（本帧进图）→ playing（对局中，第四阶段）
        self.match_phase = "idle"
        self.video_intro = ""          # 这一局用哪段启动视频（房主掷骰，随 START 下发；空=不播）
        self.countdown_seconds = 3.0
        self.cd_left = 0.0
        self.rtp = set()                 # 已上报 Ready_To_Play 的 pid
        self.cancel_reason = ""
        self._self_cd = None             # 房主自己那份 COUNTDOWN 包（UI 走同一路径）

        # ---- 第四阶段：对局内同步 ----
        # 回调全部由 LanSession 注入，网络层不认识 GameManager（换引擎也不用改这里）
        self.hooks = {}                  # input / shot / vitals / pick / region
        self.snapshot_fn = None          # () -> [pkt]：高频快照
        self.world_fn = None             # () -> pkt：全量世界
        self.snapshot_hz = 15.0
        self.world_resync = 6.0
        self._snap_acc = 0.0
        self._snap_seq = 0
        self._world_acc = 0.0
        self.stats = {"sent": 0, "recv": 0, "bytes_out": 0, "bytes_in": 0}
        self.midjoin_fn = None           # () -> dict：对局中给新玩家下发当前区域/落点

    # ---------------------------------------------------------- 生命周期
    def start(self, room_name="", password=""):
        self.room_name = (room_name or self.default_name)[:24]
        self.password_hash = _hash_password(password)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("", self.port))
            s.listen(8)
            s.setblocking(False)
        except OSError as e:
            self.error = f"TCP 端口 {self.port} 不可用：{e}"
            return False
        self.listener = s
        self.running = True
        self.players = {
            "p1": {"pid": "p1", "name": self.nickname, "slot": 1,
                   "ready": False, "host": True},
        }
        self._next_slot = 2
        self.dirty = True
        self.error = ""
        return True

    def stop(self):
        for c in list(self.conns.values()):
            c.kill()
        self.conns.clear()
        self.players.clear()
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass
        self.listener = None
        self.running = False
        self.error = ""

    # ---------------------------------------------------------- 主线程轮询
    def update(self, dt=0.0):
        if not self.running:
            return
        self._accept_new()
        self._drain_inbox()
        self._check_timeouts()
        if self.match_phase == "countdown":
            self.cd_left -= dt
            if self.cd_left <= 0:
                self.cd_left = 0.0
                self.match_phase = "started"
        if self.dirty:
            self.broadcast_state()
            self.dirty = False
        if self.match_phase == "playing":
            self._pump_sync(dt)

    def _accept_new(self):
        for _ in range(8):
            try:
                sock, addr = self.listener.accept()
            except (BlockingIOError, OSError):
                return
            sock.settimeout(None)
            pid = self._alloc_pid()
            if pid is None:
                try:
                    sock.sendall(P.frame({"t": P.PKT_REJECT, "reason": "房间已满"}))
                    sock.close()
                except OSError:
                    pass
                continue
            conn = _Conn(sock, addr, pid, self.inbox)
            self.conns[pid] = conn

    def _alloc_pid(self):
        for n in range(2, self.max_players + 1):
            pid = f"p{n}"
            if pid not in self.conns:
                return pid
        return None

    def _drain_inbox(self):
        while True:
            try:
                pid, pkt = self.inbox.get_nowait()
            except queue.Empty:
                return
            conn = self.conns.get(pid)
            if conn is None:
                continue
            if not P.version_ok(pkt):
                conn.send_now({"t": P.PKT_REJECT, "reason": "协议版本不一致，请使用同一版本游戏"})
                conn.kill()
                self.conns.pop(pid, None)
                continue
            self._handle(pid, conn, pkt)

    def _handle(self, pid, conn, pkt):
        t = pkt["t"]
        if t == P.PKT_HELLO:
            self._on_hello(pid, conn, pkt)
        elif t == P.PKT_READY:
            player = self.players.get(pid)
            if player is not None and not player["host"]:
                player["ready"] = bool(pkt.get("ready", True))
                self.dirty = True
        elif t == P.PKT_LEAVE:
            self._drop(pid, "主动退出")
        elif t == P.PKT_HEARTBEAT:
            conn.send({"t": P.PKT_HEARTBEAT_ACK, "ts": pkt.get("ts", 0)})
        elif t == P.PKT_START:
            # 只有房主能开局：客户端发来的 START 一律忽略
            pass
        elif t == P.PKT_RTP:
            self.on_ready_to_play(pid)
        elif t == P.PKT_INPUT:
            self.stats["recv"] += 1
            self._hook("input", pid, pkt)
        elif t == P.PKT_SHOT:
            self._hook("shot", pid, pkt)
        elif t == P.PKT_VITALS:
            self._hook("vitals", pid, pkt)
        elif t == P.PKT_PICK:
            self._hook("pick", pid, pkt)
        elif t == P.PKT_DROP:
            self._hook("drop", pid, pkt)
        elif t == P.PKT_REGION:
            self._hook("region", pid, pkt)
        elif t == P.PKT_DOOR:
            self._hook("door", pid, pkt)
        elif t == P.PKT_PZ_SOLVE:
            self._hook("pz_solve", pid, pkt)
        elif t == P.PKT_PZ_BUSY:
            self._hook("pz_busy", pid, pkt)
        elif t == P.PKT_JOINED_MAP:
            self._hook("joined_map", pid, pkt)
        elif t == P.PKT_MIDJOIN_REQ:
            # 房间界面点「进入对局」：对局确实在打才放人，否则忽略（客户端会提示）
            if self.match_phase == "playing" and pid in self.players:
                self._hello_mid_join(pid, conn)
        elif t == P.PKT_CHAT:
            self._hook("chat", pid, pkt)
        elif t == P.PKT_REACTOR_OP:
            self._hook("reactor_op", pid, pkt)

    def _hook(self, name, pid, pkt):
        fn = self.hooks.get(name)
        if fn is None:
            return
        try:
            fn(pid, pkt)
        except Exception as e:            # 业务回调炸了不能拖垮网络线程/主循环
            print(f"[LAN] 主机回调 {name} 异常: {e}")

    # ---------------------------------------------------------- 开局流程
    def start_match(self, countdown=3.0, video=""):
        """房主点「开始游戏」：进入 loading，广播 START，等各端回 RTP。

        `video`：这一局开场播哪段启动视频（`mt_start` / `mt_start2` / 空）。
        结果随 START 一起下发，客户端据此**跟随房主**（不各自掷骰子），
        保证全队看到同一段。
        """
        if not self.running or not self.can_start():
            return False
        self.match_phase = "loading"
        self.countdown_seconds = float(countdown)
        self.cd_left = 0.0
        self.cancel_reason = ""
        self.video_intro = str(video or "")
        self.rtp = {"p1"}                    # 房主自己本地加载，不用等网络
        for conn in list(self.conns.values()):
            conn.send({"t": P.PKT_START, "countdown": self.countdown_seconds,
                       "vid": self.video_intro})
        self._maybe_countdown()
        return True

    def on_ready_to_play(self, pid):
        if self.match_phase != "loading":
            return
        self.rtp.add(pid)
        self._maybe_countdown()

    def _maybe_countdown(self):
        if self.match_phase != "loading" or not self.players:
            return
        if self.rtp >= set(self.players.keys()):
            self.match_phase = "countdown"
            self.cd_left = self.countdown_seconds
            pkt = {"t": P.PKT_COUNTDOWN, "seconds": self.countdown_seconds}
            self._self_cd = pkt
            for conn in list(self.conns.values()):
                conn.send(pkt)

    def cancel_countdown(self, reason="有玩家离开，倒计时取消"):
        if self.match_phase in ("loading", "countdown"):
            self.match_phase = "cancelled"
            self.cancel_reason = reason
            for conn in list(self.conns.values()):
                conn.send({"t": P.PKT_COUNTDOWN_CANCEL, "reason": reason})

    def match_view(self):
        """给 UI 的统一视图（房主/客户端共用）。"""
        return {"phase": self.match_phase, "seconds": self.cd_left,
                "total": self.countdown_seconds, "reason": self.cancel_reason,
                "loaded": len(self.rtp), "need": len(self.players),
                "players": self.player_list()}

    # ---------------------------------------------------------- 第四阶段：对局
    def begin_play(self):
        """倒计时归零、本端已进图：切到对局同步阶段。"""
        self.match_phase = "playing"
        self.cd_left = 0.0
        self._snap_acc = 0.0
        self._world_acc = 0.0
        self.rtp = set(self.players.keys())
        payload = {"t": P.PKT_ROSTER, "ps": self.roster()}
        for conn in list(self.conns.values()):
            conn.send(payload)
        self.send_world()

    def roster(self):
        """编号 + 昵称 + 专属颜色。颜色由配置按 1~4 号位固定分配，不随加入顺序漂移。"""
        colors = self.color_table()
        out = []
        for p in self.player_list():
            out.append({"pid": p["pid"], "slot": p["slot"], "name": p["name"],
                        "host": bool(p.get("host")), "ready": bool(p.get("ready")),
                        "color": colors.get(p["slot"], [180, 190, 200])})
        return out

    def color_table(self):
        if getattr(self, "_colors", None) is None:
            cfg = self.config.get("net.json").get("colors", {})
            self._colors = {i: list(cfg.get(f"p{i}", [180, 190, 200])) for i in range(1, 5)}
        return self._colors

    def send_world(self):
        """全量世界（敌人 + 掉落物）：开局、换区、周期校准都发这一包。"""
        if self.world_fn is None:
            return
        try:
            pkt = self.world_fn()
        except Exception as e:
            print(f"[LAN] 世界快照失败: {e}")
            return
        if not pkt:
            return
        for conn in list(self.conns.values()):
            conn.send(pkt)

    def broadcast_event(self, kind, **kw):
        """事件包：命中 / 击杀 / 掉落 / 出生（低频、只在发生时才发）。"""
        from src.net import sync as S
        pkt = S.event(kind, **kw)
        for conn in list(self.conns.values()):
            conn.send(pkt)

    def send_to(self, pid, pkt):
        conn = self.conns.get(pid)
        if conn is not None:
            conn.send(pkt)

    def _pump_sync(self, dt):
        """按固定频率推快照。dt 用模拟时间，卡帧也不会补发爆量。"""
        if self.snapshot_fn is None:
            return
        self._snap_acc += dt
        self._world_acc += dt
        interval = 1.0 / max(1.0, self.snapshot_hz)
        if self._snap_acc >= interval:
            self._snap_acc = 0.0 if self._snap_acc > interval * 3 else self._snap_acc - interval
            try:
                pkts = self.snapshot_fn()
            except Exception as e:
                print(f"[LAN] 快照失败: {e}")
                pkts = []
            if pkts:
                self._snap_seq += 1
                for conn in list(self.conns.values()):
                    for pkt in pkts:
                        conn.send(pkt)
                self.stats["sent"] += 1
        if self._world_acc >= self.world_resync:
            self._world_acc = 0.0
            self.send_world()

    def _on_hello(self, pid, conn, pkt):
        # 对局正在载入 / 倒计时：这时候挤进来会让「人数对不上却已经开了」
        if self.match_phase in ("loading", "countdown"):
            conn.send_now({"t": P.PKT_REJECT,
                           "reason": "对局正在载入，请等开打后再加入"})
            conn.kill()
            self.conns.pop(pid, None)
            return
        if self.password_hash:
            if _hash_password(str(pkt.get("password", ""))) != self.password_hash:
                conn.send_now({"t": P.PKT_REJECT, "reason": "密码错误"})
                conn.kill()
                self.conns.pop(pid, None)
                return
        nickname = str(pkt.get("nickname", "玩家"))[:12] or "玩家"
        for p in self.players.values():
            if p["name"] == nickname:
                nickname = f"{nickname}2"
                break
        slot = self._next_slot
        self._next_slot = min(self.max_players + 1, slot + 1)
        self.players[pid] = {"pid": pid, "name": nickname, "slot": slot,
                             "ready": False, "host": False}
        conn.send({"t": P.PKT_WELCOME, "you": pid,
                   "room": self.room_name, "locked": bool(self.password_hash)})
        self.dirty = True
        # 对局已经开打：把当前区域 / 落点 / 阶段 / 房间设置一次性下发，
        # 客户端据此直接加载那张图，不再经过房间页与倒计时。
        if self.match_phase == "playing":
            self._hello_mid_join(pid, conn)

    def _hello_mid_join(self, pid, conn):
        info = None
        if self.midjoin_fn is not None:
            try:
                info = self.midjoin_fn()
            except Exception as e:        # 拿不到世界信息就别放人进来
                print(f"[LAN] 中途加入信息获取失败: {e}")
                info = None
        if not info:
            conn.send_now({"t": P.PKT_REJECT,
                           "reason": "房主已开局，本房间不接受中途加入"})
            conn.kill()
            self.conns.pop(pid, None)
            self.players.pop(pid, None)
            self.dirty = True
            return
        conn.send({"t": P.PKT_MIDJOIN, **info, "roster": self.roster()})
        self.broadcast_roster()

    def broadcast_roster(self):
        """名单变化（中途加入 / 离开）时补一包，已有的客户端 HUD 才会多出一行。"""
        pkt = {"t": P.PKT_ROSTER, "ps": self.roster()}
        for conn in list(self.conns.values()):
            conn.send(pkt)

    def _check_timeouts(self):
        now = time.monotonic()
        for pid, conn in list(self.conns.items()):
            if not conn.alive:
                self._drop(pid, "连接断开")
            elif now - conn.last_seen > self.heartbeat_timeout:
                self._drop(pid, "心跳超时")

    def _drop(self, pid, reason=""):
        conn = self.conns.pop(pid, None)
        if conn is not None:
            conn.kill()
        player = self.players.pop(pid, None)
        if player is not None and not player["host"]:
            self.dirty = True
            self.last_drop = {"pid": pid, "name": player["name"], "reason": reason}
            # 对局中有人掉线：补一包名单，别人 HUD 上那一行才会消失
            if self.match_phase == "playing":
                self.broadcast_roster()
            # 加载/倒计时阶段有人走 → 取消开局，避免「人数对不上却已经开了」
            if self.match_phase in ("loading", "countdown"):
                self.cancel_countdown(f"「{player['name']}」离开了房间，开局已取消")

    # ---------------------------------------------------------- 状态
    def broadcast_state(self):
        payload = {"t": P.PKT_STATE, "room": self.room_name,
                   "locked": bool(self.password_hash),
                   "max": self.max_players,
                   "players": self.player_list(),
                   "can_start": self.can_start(),
                   "phase": self.match_phase}
        # 房主自己也收一份，UI 才能用同一条渲染路径
        self._self_state = payload
        for conn in list(self.conns.values()):
            conn.send(payload)

    def player_list(self):
        return sorted(self.players.values(),
                      key=lambda p: p["slot"])

    def can_start(self):
        players = self.players
        return bool(players) and all(p["ready"] for p in players.values())

    def set_self_ready(self, ready):
        me = self.players.get("p1")
        if me is not None:
            me["ready"] = bool(ready)
            self.dirty = True

    def kick_all(self, reason=""):
        for conn in list(self.conns.values()):
            conn.send({"t": P.PKT_REJECT, "reason": reason or "房主解散了房间"})
            conn.kill()
        self.conns.clear()
        self.players = {k: v for k, v in self.players.items() if v["host"]}
        self.dirty = True

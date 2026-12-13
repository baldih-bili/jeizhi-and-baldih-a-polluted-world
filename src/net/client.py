"""客户端：连房主、收房间状态（C/S 里的 C）。

连接过程是**异步**的：点「加入」后立刻返回，界面显示「连接中…」，
真正的三次握手在后台线程里跑。这样即使对方没开机、网线拔了，
最多也只是超时后弹一行提示，主循环照常 60 帧。
"""

import queue
import socket
import threading
import time

from src.net import protocol as P

STATUS_IDLE = "idle"
STATUS_CONNECTING = "connecting"     # 正在建 TCP 连接
STATUS_HANDSHAKING = "handshaking"   # 已连上，等 WELCOME
STATUS_JOINED = "joined"
STATUS_REJECTED = "rejected"         # 密码错 / 满员 / 版本不符
STATUS_FAILED = "failed"             # 连不上
STATUS_CLOSED = "closed"             # 连上了又断


class LanClient:
    def __init__(self, config, nickname):
        nc = config.get("net.json").get("net", {})
        cfg = config.get("net.json").get("room", {})
        self.timeout = float(nc.get("socket_timeout", 4.0))
        self.hb_interval = float(nc.get("heartbeat_interval", 2.0))
        self.nickname_max = int(cfg.get("nickname_max", 12))

        self.nickname = nickname
        self.status = STATUS_IDLE
        self.message = ""
        self.my_pid = None
        self.state = {}                  # 最近一次 STATE 包
        self.room_name = ""
        self.host_addr = ""
        self.target_ip = ""
        # 开局流程（第三阶段）：loading → countdown → started → playing / cancelled
        self.match = {"phase": "idle", "seconds": 0.0, "total": 8.0,
                      "reason": "", "loaded": 0, "need": 0}
        self.cd_left = 0.0

        # 第四阶段：对局内同步状态（由主线程消费，收包线程只负责塞队列）
        self.snapshot = None          # 最近一条 SM 包
        self.snap_seq = -1
        self.world_pkt = None         # 最近一条 WORLD 包（待应用）
        self.roster = []              # ROSTER 名单
        self.events = []              # 待处理的 EV 事件
        self.damage_taken = []        # 被怪物打到（DMG 定向包）
        self.mid_join = None          # 中途加入信息（房主对局已开打时下发）
        self.stats = {"recv": 0, "sent": 0, "bytes_in": 0, "bytes_out": 0}
        self.last_ack = 0.0           # 最近一次收到快照的本地时间（用于判定卡住）

        self.sock = None
        self.inbox = queue.Queue()
        self.send_q = queue.Queue(maxsize=256)
        self._alive = False
        self._last_hb = 0.0
        self._lock = threading.Lock()

    # ---------------------------------------------------------- 连接
    def begin_connect(self, ip, port, password="", room_name="", nickname=None):
        """立刻返回，后台线程负责连；进度看 `status`。"""
        self.reset()
        self.room_name = room_name
        self.host_addr = f"{ip}:{port}"
        self.target_ip = ip
        if nickname is not None:
            self.nickname = nickname
        self.status = STATUS_CONNECTING
        self.message = "正在连接房主…"
        threading.Thread(target=self._connect_worker,
                         args=(ip, int(port), password), daemon=True).start()

    def _connect_worker(self, ip, port, password):
        try:
            sock = socket.create_connection((ip, port), timeout=self.timeout)
        except OSError as e:
            self.message = f"连接失败：{e}"
            self.status = STATUS_FAILED
            return
        sock.settimeout(None)
        with self._lock:
            self.sock = sock
            self._alive = True
        try:
            sock.sendall(P.frame({"t": P.PKT_HELLO,
                                  "nickname": self.nickname,
                                  "password": password}))
        except OSError as e:
            self.message = f"握手失败：{e}"
            self.status = STATUS_FAILED
            self._shutdown()
            return
        self.status = STATUS_HANDSHAKING
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._write_loop, daemon=True).start()

    def _read_loop(self):
        buf = b""
        while True:
            with self._lock:
                if not self._alive or self.sock is None:
                    return
                sock = self.sock
            try:
                data = sock.recv(16384)
            except OSError:
                break
            if not data:
                break
            buf += data
            pkts, buf = P.unpack(buf)
            for pkt in pkts:
                self.inbox.put(pkt)
        if self.status in (STATUS_JOINED, STATUS_HANDSHAKING):
            self.status = STATUS_CLOSED
            self.message = "与房主的连接已断开"

    def _write_loop(self):
        while True:
            with self._lock:
                if not self._alive or self.sock is None:
                    return
                sock = self.sock
            try:
                data = self.send_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                sock.sendall(data)
            except OSError:
                return

    def _shutdown(self):
        with self._lock:
            self._alive = False
            sock, self.sock = self.sock, None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def reset(self):
        self._shutdown()
        self.status = STATUS_IDLE
        self.message = ""
        self.my_pid = None
        self.state = {}
        self.match = {"phase": "idle", "seconds": 0.0, "total": 8.0,
                      "reason": "", "loaded": 0, "need": 0}
        self.cd_left = 0.0
        self.snapshot = None
        self.snap_seq = -1
        self.world_pkt = None
        self.roster = []
        self.events = []
        self.damage_taken = []
        self.mid_join = None
        while True:
            try:
                self.inbox.get_nowait()
            except queue.Empty:
                break

    # ---------------------------------------------------------- 主线程轮询
    def update(self, dt=0.0):
        while True:
            try:
                pkt = self.inbox.get_nowait()
            except queue.Empty:
                break
            self._handle(pkt)

        if self.status == STATUS_JOINED:
            now = time.monotonic()
            if now - self._last_hb >= self.hb_interval:
                self.send({"t": P.PKT_HEARTBEAT, "ts": now})
                self._last_hb = now

        # 倒计时由本地推进（房主下发的是起始秒数，各端同时起跑）
        if self.match.get("phase") == "countdown":
            self.cd_left -= dt
            self.match["seconds"] = max(0.0, self.cd_left)
            if self.cd_left <= 0:
                self.match["phase"] = "started"

    def _handle(self, pkt):
        if not P.version_ok(pkt):
            self.status = STATUS_REJECTED
            self.message = "协议版本不一致，请使用同一版本游戏"
            self._shutdown()
            return
        t = pkt["t"]
        if t == P.PKT_WELCOME:
            self.my_pid = pkt.get("you", "p2")
            self.room_name = pkt.get("room", self.room_name)
            self.status = STATUS_JOINED
            self.message = ""
        elif t == P.PKT_REJECT:
            self.status = STATUS_REJECTED
            self.message = str(pkt.get("reason", "被房主拒绝"))
            self._shutdown()
        elif t == P.PKT_STATE:
            self.state = pkt
        elif t == P.PKT_START:
            self.message = "房主已开始游戏"
            players = self.state.get("players", [])
            self.match = {"phase": "loading", "seconds": 0.0,
                          "total": float(pkt.get("countdown", 3.0)),
                          "reason": "", "loaded": 0, "need": len(players),
                          "vid": str(pkt.get("vid") or "")}
        elif t == P.PKT_COUNTDOWN:
            self.cd_left = float(pkt.get("seconds", 8.0))
            self.match = {**self.match, "phase": "countdown",
                          "seconds": self.cd_left, "total": self.cd_left}
        elif t == P.PKT_COUNTDOWN_CANCEL:
            self.match = {**self.match, "phase": "cancelled",
                          "seconds": 0.0,
                          "reason": str(pkt.get("reason", "开局已取消"))}
        # ---- 第四阶段 ----
        elif t == P.PKT_SNAPSHOT:
            seq = pkt.get("s", 0)
            # 乱序/重复包直接丢（TCP 本身有序，但这是廉价保险）
            if isinstance(seq, int) and seq >= self.snap_seq:
                self.snap_seq = seq
                self.snapshot = pkt
                self.stats["recv"] += 1
                self.last_ack = time.monotonic()
        elif t == P.PKT_EVENT:
            if len(self.events) < 256:
                self.events.append(pkt)
        elif t == P.PKT_WORLD:
            self.world_pkt = pkt
        elif t == P.PKT_ROSTER:
            self.roster = list(pkt.get("ps", []))
        elif t == P.PKT_MIDJOIN:
            # 房主在对局中接纳我们：带上当前区域 / 落点 / 阶段 / 房间设置
            self.mid_join = dict(pkt)
            if isinstance(pkt.get("roster"), list):
                self.roster = list(pkt["roster"])
        elif t == P.PKT_DAMAGE:
            self.damage_taken.append(pkt)

    # ---------------------------------------------------------- 发送
    def send(self, pkt):
        try:
            self.send_q.put_nowait(P.frame(pkt))
            return True
        except queue.Full:
            return False

    def set_ready(self, ready):
        return self.send({"t": P.PKT_READY, "ready": bool(ready)})

    def send_ready_to_play(self):
        """本地地图加载完 → 告诉房主可以开局。"""
        return self.send({"t": P.PKT_RTP})

    def send_joined_map(self):
        """中途加入：本地已经把房主所在的地图加载好了，请推世界 / 名单。"""
        return self.send({"t": P.PKT_JOINED_MAP})

    def request_midjoin(self):
        """房间界面点「进入对局」：请房主把当前对局信息（区域/落点/阶段）下发给我。"""
        return self.send({"t": P.PKT_MIDJOIN_REQ})

    # ---------------------------------------------------------- 第四阶段：上报
    def begin_play(self):
        self.match = {**self.match, "phase": "playing", "seconds": 0.0}

    def send_input(self, x, y, aim, moving, sprint=False):
        """高频包：坐标 / 朝向 / 是否在走。约 20 Hz，别在别处再调。"""
        return self.send({"t": P.PKT_INPUT, "x": round(x, 1), "y": round(y, 1),
                          "a": round(aim, 3), "m": 1 if moving else 0,
                          "sp": 1 if sprint else 0})

    def send_shot(self, x, y, angle, weapon_id):
        """事件包：本地开了一枪，请房主做伤害判定。"""
        return self.send({"t": P.PKT_SHOT, "x": round(x, 1), "y": round(y, 1),
                          "a": round(angle, 3), "w": weapon_id or ""})

    def send_vitals(self, hp, rad, ammo, mag, alive=True):
        """低频包：只在数值变了才发（调用方负责去重）。"""
        return self.send({"t": P.PKT_VITALS, "hp": round(hp, 1), "rad": round(rad, 1),
                          "am": int(ammo), "mg": int(mag), "al": 1 if alive else 0})

    def request_pick(self, uid):
        return self.send({"t": P.PKT_PICK, "uid": int(uid)})

    def request_drop(self, item_id, amount=1, x=0.0, y=0.0, uid=0):
        """通告房主「我在 (x, y) 丢下了一件物品」。

        掉落物**不再由房主生成**：客户机本地已经造好了（`uid` 是本机分配的唯一号），
        这里只是把位置与编号告诉房主，让房主和其他队友也能看见/捡到。
        """
        return self.send({"t": P.PKT_DROP, "iid": str(item_id), "amt": int(amount),
                          "x": round(float(x), 1), "y": round(float(y), 1),
                          "u": int(uid)})

    def send_region(self, region_id):
        return self.send({"t": P.PKT_REGION, "reg": region_id})

    def request_advance(self):
        """到了出口：请求房主按难度判定是否可以全队前进。"""
        return self.send({"t": P.PKT_DOOR})

    def send_puzzle_solved(self, puzzle_id):
        """我这边解开了机关 —— 交给房主裁定并广播给所有人。"""
        return self.send({"t": P.PKT_PZ_SOLVE, "id": str(puzzle_id)})

    def send_puzzle_busy(self, puzzle_id, busy=True):
        """开始/结束操作某个机关（占用）：别人看到「XXX 正在操作机关」。"""
        return self.send({"t": P.PKT_PZ_BUSY, "id": str(puzzle_id),
                          "b": 1 if busy else 0})

    def send_chat(self, text):
        """发一条聊天：交给房主校验后广播，保证所有人看到的顺序一致。"""
        return self.send({"t": P.PKT_CHAT, "text": str(text)[:120]})

    def send_reactor_op(self, op, idx=0, value=0.0):
        """反应堆控制台操作上报：拉杆值 / 开关 / 引爆手续 / 逃生申请。

        房主权威：本机乐观生效（UI 即时反馈），真实状态以下一帧快照为准。
        """
        return self.send({"t": P.PKT_REACTOR_OP, "op": str(op),
                          "i": int(idx), "val": round(float(value), 3)})

    # ---------------------------------------------------------- 队列消费
    def take_events(self, limit=64):
        out, self.events = self.events[:limit], self.events[limit:]
        return out

    def take_damage(self):
        out, self.damage_taken = self.damage_taken, []
        return out

    def leave(self):
        if self.status == STATUS_JOINED:
            self.send({"t": P.PKT_LEAVE})
            time.sleep(0.02)             # 给写线程一个发送窗口（极短，不阻塞主循环）
        self._shutdown()
        self.status = STATUS_IDLE
        self.my_pid = None
        self.state = {}
        self.match = {"phase": "idle", "seconds": 0.0, "total": 8.0,
                      "reason": "", "loaded": 0, "need": 0}
        self.cd_left = 0.0
        self.mid_join = None

    # ---------------------------------------------------------- 查询
    @property
    def is_joined(self):
        return self.status == STATUS_JOINED

    @property
    def is_busy(self):
        return self.status in (STATUS_CONNECTING, STATUS_HANDSHAKING)

    def players(self):
        return list(self.state.get("players", []))

    def me(self):
        pid = self.my_pid
        for p in self.players():
            if p.get("pid") == pid:
                return p
        return None

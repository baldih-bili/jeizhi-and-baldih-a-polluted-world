"""局域网发现：UDP 广播公告 + 客户端监听 + Ping 延迟测量。

**为什么客户端不绑固定端口**：本机双开（房主 + 客户端在同一台机器）时，
两个进程绑同一个 UDP 端口在 Windows 上行为不确定，容易抢包。
所以只让**房主**绑 `discovery.port`，客户端 bind 到随机端口后主动询问，
房主把公告单播回客户端的来源地址——这样同一台机器开几个客户端都不打架。

**广播回环**：部分 Windows 网卡配置下 255.255.255.255 不会回环到本机进程，
因此发询问时同时单播一份到 127.0.0.1；房主回包也按来源地址回，天然覆盖本机测试。
"""

import socket
import time
import uuid

from src.net import protocol as P


def _now():
    return time.monotonic()


class LanBeacon:
    """房主端的 UDP 存在感：定时公告房间 + 应答 DISCOVER / PING。

    全部非阻塞：`update()` 由主线程每帧调用，只做「到点就发」「有多少收多少」。
    """

    def __init__(self, config):
        cfg = config.get("net.json").get("discovery", {})
        self.port = int(cfg.get("port", 50020))
        self.broadcast_addr = cfg.get("broadcast_addr", "255.255.255.255")
        self.interval = float(cfg.get("announce_interval", 1.0))
        self.magic = cfg.get("magic", "HELIOS9-LAN")
        self.room_id = uuid.uuid4().hex[:12]
        self.sock = None
        self.error = ""
        self._last = 0.0
        self.state_provider = None      # callable() -> dict
        self.announce_count = 0

    # ---------------------------------------------------------- 生命周期
    def start(self, state_provider):
        self.state_provider = state_provider
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind(("", self.port))
            s.setblocking(False)
            self.sock = s
            self.error = ""
            self.announce_now()
            return True
        except OSError as e:
            self.error = f"UDP 端口 {self.port} 不可用：{e}"
            self.sock = None
            return False

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    # ---------------------------------------------------------- 公告
    def _payload(self):
        st = self.state_provider() if self.state_provider else {}
        return P.dumps({
            "t": P.PKT_ROOM,
            "rid": self.room_id,
            "name": st.get("name", ""),
            "host": st.get("host", ""),
            "port": int(st.get("port", 0)),
            "players": int(st.get("players", 1)),
            "max": int(st.get("max", 4)),
            "locked": bool(st.get("locked", False)),
            "playing": bool(st.get("playing", False)),
            "magic": self.magic,
        })

    def announce_now(self):
        if self.sock is None:
            return
        data = self._payload()
        for target in ((self.broadcast_addr, self.port), ("127.0.0.1", self.port)):
            try:
                self.sock.sendto(data, target)
            except OSError:
                pass
        self._last = _now()
        self.announce_count += 1

    # ---------------------------------------------------------- 轮询
    def update(self):
        if self.sock is None:
            return
        now = _now()
        if now - self._last >= self.interval:
            self.announce_now()
        # 把本轮到达的询问全部处理掉（非阻塞，收空即止）
        for _ in range(64):
            try:
                data, addr = self.sock.recvfrom(4096)
            except (BlockingIOError, OSError):
                break
            pkt = P.loads(data)
            if pkt is None or pkt.get("magic") != self.magic:
                continue
            if pkt["t"] == P.PKT_DISCOVER:
                try:
                    self.sock.sendto(self._payload(), addr)
                except OSError:
                    pass
            elif pkt["t"] == P.PKT_PING:
                try:
                    self.sock.sendto(
                        P.dumps({"t": P.PKT_PONG, "ts": pkt.get("ts", 0),
                                 "magic": self.magic}), addr)
                except OSError:
                    pass


class RoomBrowser:
    """客户端端的房间列表：定时询问、收公告、算 Ping、超时清理。"""

    def __init__(self, config):
        cfg = config.get("net.json").get("discovery", {})
        self.port = int(cfg.get("port", 50020))
        self.broadcast_addr = cfg.get("broadcast_addr", "255.255.255.255")
        self.interval = float(cfg.get("announce_interval", 1.0))
        self.timeout = float(cfg.get("room_timeout", 4.0))
        self.ping_interval = float(cfg.get("ping_interval", 1.5))
        self.magic = cfg.get("magic", "HELIOS9-LAN")
        self.sock = None
        self.error = ""
        self.rooms = {}                  # rid -> dict
        self._last_ask = 0.0
        self._last_ping = 0.0

    # ---------------------------------------------------------- 生命周期
    def start(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind(("", 0))              # 随机端口，避免与房主/其他客户端抢
            s.setblocking(False)
            self.sock = s
            self.error = ""
            self.ask()
            return True
        except OSError as e:
            self.error = f"UDP 初始化失败：{e}"
            self.sock = None
            return False

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.rooms.clear()

    # ---------------------------------------------------------- 询问
    def ask(self):
        if self.sock is None:
            return
        data = P.dumps({"t": P.PKT_DISCOVER, "magic": self.magic})
        for target in ((self.broadcast_addr, self.port), ("127.0.0.1", self.port)):
            try:
                self.sock.sendto(data, target)
            except OSError:
                pass
        self._last_ask = _now()

    def _ping_all(self):
        if self.sock is None:
            return
        now = _now()
        for room in self.rooms.values():
            pkt = P.dumps({"t": P.PKT_PING, "ts": now, "magic": self.magic})
            try:
                self.sock.sendto(pkt, (room["ip"], self.port))
                room["ping_sent"] = now
            except OSError:
                pass

    def update(self):
        if self.sock is None:
            return
        now = _now()
        if now - self._last_ask >= self.interval:
            self.ask()
        if now - self._last_ping >= self.ping_interval:
            self._ping_all()
            self._last_ping = now

        for _ in range(128):
            try:
                data, addr = self.sock.recvfrom(4096)
            except (BlockingIOError, OSError):
                break
            pkt = P.loads(data)
            if pkt is None or pkt.get("magic") != self.magic:
                continue
            if pkt["t"] == P.PKT_ROOM:
                rid = pkt.get("rid") or f"{addr[0]}:{pkt.get('port')}"
                old = self.rooms.get(rid, {})
                self.rooms[rid] = {
                    "rid": rid,
                    "ip": addr[0],
                    "name": str(pkt.get("name", "未命名房间"))[:32],
                    "host": str(pkt.get("host", ""))[:16],
                    "port": int(pkt.get("port", 0)),
                    "players": int(pkt.get("players", 1)),
                    "max": int(pkt.get("max", 4)),
                    "locked": bool(pkt.get("locked", False)),
                    "playing": bool(pkt.get("playing", False)),
                    "seen": now,
                    "ping": old.get("ping"),          # 保留上一轮测得的延迟
                    "ping_sent": old.get("ping_sent", 0.0),
                }
            elif pkt["t"] == P.PKT_PONG:
                ts = float(pkt.get("ts", 0.0))
                rtt = max(0.0, (now - ts) * 1000.0)
                # PONG 只带时间戳，用它反查是哪个房间（最近的 ping_sent 匹配）
                for room in self.rooms.values():
                    if abs(room.get("ping_sent", -1e9) - ts) < 1e-6:
                        room["ping"] = int(round(rtt))
                        break

        # 超时清理
        dead = [rid for rid, r in self.rooms.items() if now - r["seen"] > self.timeout]
        for rid in dead:
            self.rooms.pop(rid, None)

    # ---------------------------------------------------------- 查询
    def snapshot(self):
        """给 UI 的稳定快照：按房间名排序。"""
        return sorted(self.rooms.values(), key=lambda r: (r["name"], r["ip"]))

    def is_empty(self):
        return not self.rooms

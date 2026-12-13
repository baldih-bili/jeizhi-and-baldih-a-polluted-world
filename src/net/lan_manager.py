"""联机会话门面：把「发现 / 房主 / 客户端 / 对局同步」收在一个对象里。

界面与游戏逻辑只跟这层打交道，不直接碰 socket：
    g.lan.open_lobby()            # 进联机大厅：开始扫描局域网
    g.lan.create_room(name, pwd)  # 开房（同时挂上 UDP 公告）
    g.lan.join_room(room, pwd)    # 异步连房主
    g.lan.update(dt)              # 主循环每帧调一次，绝不阻塞
    g.lan.enter_match()           # 倒计时结束、本端已进图
    g.lan.tick(dt)                # 对局中每帧：上报输入 / 消费快照 / 插值

生命周期由状态切换驱动：离开大厅/房间时调 close_*，退出游戏时调 shutdown。

**第四阶段的边界**：网络层只负责「搬运」。谁是权威、怎么算伤害，全在
GameManager 里；这里只把「某一方说了什么」翻译成回调。
"""

import time

from src.core.game_state import GameState
from src.entities.drop import Drop
from src.entities.remote_player import RemotePlayer
from src.net import discovery, profile, sync as S
from src.net import protocol as P
from src.net.chat import ChatLog
from src.net.client import LanClient, STATUS_CLOSED, STATUS_FAILED, STATUS_REJECTED
from src.net.host import LanHost

MODE_OFF = "off"
MODE_LOBBY = "lobby"      # 只看房间列表
MODE_HOST = "host"        # 自己是房主（公告 + TCP 服务）
MODE_CLIENT = "client"    # 自己是纯客户端


class _PeerTarget:
    """给敌人 AI 用的「可攻击目标」替身（远端玩家）。

    `Enemy.update()` 只认 `.x/.y/.health`，用这个壳子喂进去，
    房主端的怪物就会真的去追远端玩家，而不是永远只盯着房主自己。
    """

    __slots__ = ("x", "y", "health", "net_pid")

    def __init__(self, x, y, health, net_pid):
        self.x = float(x)
        self.y = float(y)
        self.health = float(health)
        self.net_pid = net_pid


def _vid_key(v):
    """START 包里的 `vid` → 视频 key。

    新版发的是 key 字符串；老版本发 1/0，一律当默认启动动画处理，避免跨版本
    联机时被当成「不走视频」。
    """
    if isinstance(v, str):
        return v.strip()
    return "mt_start" if v else ""


class LanSession:
    def __init__(self, config, game=None):
        self.config = config
        self.game = game
        self.mode = MODE_OFF
        self.browser = None
        self.host = None
        self.client = None
        self.beacon = None
        self.last_error = ""
        # 临时昵称覆盖（测试 / 单局改名用；None 表示读玩家档案）
        self.nickname_override = None

        rc = config.get("net.json").get("room", {})
        self.nickname_max = int(rc.get("nickname_max", 12))
        self.room_port = int(rc.get("port", 50021))
        self.max_players = int(rc.get("max_players", 4))

        sc = config.get("net.json").get("sync", {})
        self.input_hz = float(sc.get("input_hz", 20))
        self.snapshot_hz = float(sc.get("snapshot_hz", 15))
        self.vitals_hz = float(sc.get("vitals_hz", 4))
        self.interp_rate = float(sc.get("interp_rate", 14.0))
        self.snap_distance = float(sc.get("snap_distance", 420.0))
        self.enemy_radius = float(sc.get("enemy_sync_radius", 1900.0))
        self.max_enemies = int(sc.get("max_enemies", 72))
        self.max_items = int(sc.get("max_items", 90))
        self.world_resync = float(sc.get("world_resync", 6.0))
        self.follow_region = bool(sc.get("follow_host_region", True))

        # ---- 第四阶段：对局状态 ----
        self.in_game = False
        self.match_started_at = 0.0
        self.peers = {}          # pid -> sync.NetPlayer（远端，不含自己）
        self.remote_by = {}      # pid -> entities.RemotePlayer（渲染）
        self.net_enemies = {}    # nid -> Enemy（客户端的远端敌人视图）
        self.net_items = {}      # uid -> Drop
        self._nid = 1
        self._uid = 1
        self._local_drop_seq = 0   # 客机本地丢弃物的编号（负数 uid 空间）
        self._known_nids = {}
        self._known_uids = {}
        self._input_rate = S.SyncRate(self.input_hz)
        self._vital_rate = S.SyncRate(self.vitals_hz)
        self._last_vitals = None
        self._region_sent = ""
        self._region_follow_cd = 0.0
        self._roster_key = ()
        self.latency_ms = 0.0    # 由快照到达间隔粗略估计（仅作参考）

        # ---- 第五阶段：准备阶段（集结区）/ 难度 / 机关同步 ----
        mc = config.get("net.json").get("match", {}) or {}
        self.warmup_region = str(mc.get("warmup_region", "arena"))
        self.first_region = str(mc.get("first_region", "pipe_entrance"))
        self.difficulties = list(mc.get("difficulties") or ["easy", "normal", "hard"])
        self.default_difficulty = str(mc.get("difficulty", "easy"))
        self.death_policies = list(mc.get("death_policies") or ["respawn", "next_region"])
        self.default_death_policy = str(mc.get("death_policy", "respawn"))
        self.allow_mid_join = bool(mc.get("allow_mid_join", True))
        self.respawn_delay = float(mc.get("respawn_delay", 3.0))
        self.respawn_invuln = float(mc.get("respawn_invuln", 1.5))
        # 「下一张地图复活」的兜底：队伍卡住/已经到最后一关时，别让人永远躺着
        self.next_region_timeout = float(mc.get("next_region_timeout", 90.0))
        self.pvp_scale = float(mc.get("pvp_damage_scale", 1.0))
        self.puzzle_busy_radius = float(mc.get("puzzle_busy_radius", 90.0))

        # 开场演出：纯本地计时，标志只用于「大家同时看到」与「中途加入跳过」
        self.intro_pending = False    # 本端还要播入场演出
        self.intro_done = False       # 本端已经演过（含中途加入的「不播」）
        self.intro_sync_at = None     # 收到「开演」信号的本机时刻（用于对齐时间轴）

        # ---- 第七阶段：分图探索 ----
        # `team_latest_zone` 由房主维护（「任意队友首次进入更远的区域」就更新，
        # 只前进不后退）；`host_zone` 是从快照里读到的房主所在地图。
        # `solo` 表示本端主动离队（走了返回门），此时不再被动跟随房主换区。
        self.team_latest_zone = ""
        self.host_zone = ""
        self.solo = False
        self.zone_history = []        # 本端经过区域的历史栈（返回门 / 归队都走它）

        self.run_phase = "warmup"     # warmup=集结区试枪 / run=正式推进
        self.difficulty = self.default_difficulty
        self.death_policy = self.default_death_policy
        self.arrived = set()          # 本轮已抵达出口的 pid
        self.spectating = False       # 本端在旁观等待队友
        self.puzzle_busy = {}         # puzzle_id -> pid（谁正在操作）
        self.pz_solved = set()        # 已解机关 id（客户端从 PZ 事件同步）
        # 聊天（第六阶段）：房主权威，客户端发的消息由房主校验后回广播
        self.chat_log = ChatLog(config)
        self._chat_last = {}          # pid -> 上一次发消息的墙钟（防刷屏）

    # ---------------------------------------------------------- 昵称
    @property
    def nickname(self):
        if self.nickname_override:
            return str(self.nickname_override)[:self.nickname_max]
        return profile.get_nickname(self.nickname_max)

    def set_nickname(self, name):
        return profile.set_nickname(name, self.nickname_max)

    def has_nickname(self):
        return bool(self.nickname)

    # ---------------------------------------------------------- 大厅
    def open_lobby(self):
        self.close_room()
        self.close_client()
        if self.browser is None:
            self.browser = discovery.RoomBrowser(self.config)
            self.browser.start()
        self.mode = MODE_LOBBY
        return self.browser

    def watch_rooms(self):
        """主菜单常驻的「附近房间」扫描：只开 UDP 发现，不碰房主/客户端。

        和 `open_lobby()` 的区别：这里**不会** close_room / close_client，
        所以从大厅退回主菜单时，正在开的房不会被自己关掉。
        """
        if self.browser is None:
            self.browser = discovery.RoomBrowser(self.config)
            self.browser.start()
        return self.browser

    def stop_watching(self):
        """停掉主菜单的房间扫描（对局中 / 进出其它界面时调用）。"""
        if self.host is not None or self.client is not None:
            return                      # 正在开房/连房，别动
        self.close_lobby()

    def close_lobby(self):
        if self.browser is not None:
            self.browser.close()
            self.browser = None

    def rooms(self):
        return self.browser.snapshot() if self.browser else []

    def refresh_rooms(self):
        if self.browser:
            self.browser.ask()

    # ---------------------------------------------------------- 房主
    def create_room(self, room_name="", password=""):
        """开房。返回 (ok, 错误文本)。"""
        self.close_client()
        self.close_lobby()
        self.close_room()
        host = LanHost(self.config, self.nickname or "房主")
        if not host.start(room_name, password):
            self.last_error = host.error
            return False, host.error
        self.host = host
        self.mode = MODE_HOST
        self._wire_host()

        beacon = discovery.LanBeacon(self.config)

        def _state():
            h = self.host
            if h is None:
                return {}
            return {"name": h.room_name, "host": self.nickname,
                    "port": h.port, "players": len(h.players),
                    "max": h.max_players, "locked": bool(h.password_hash),
                    "playing": h.match_phase == "playing"}

        if not beacon.start(_state):
            self.last_error = beacon.error
            # UDP 起不来不影响开房本身，同机/直连仍然可用
        self.beacon = beacon
        return True, ""

    def close_room(self):
        self._teardown_match()
        if self.beacon is not None:
            self.beacon.close()
            self.beacon = None
        if self.host is not None:
            self.host.stop()
            self.host = None
        if self.mode == MODE_HOST:
            self.mode = MODE_OFF

    # ---------------------------------------------------------- 客户端
    def join_room(self, room, password="", password_input=""):
        """异步加入。返回 client 对象，进度看 client.status。"""
        self.close_lobby()
        self.close_room()
        self.close_client()
        client = LanClient(self.config, self.nickname or "玩家")
        self.client = client
        self.mode = MODE_CLIENT
        client.begin_connect(room["ip"], room["port"], password,
                             room_name=room.get("name", ""))
        return client

    def close_client(self):
        self._teardown_match()
        if self.client is not None:
            self.client.leave()
            self.client = None
        if self.mode == MODE_CLIENT:
            self.mode = MODE_OFF

    # ---------------------------------------------------------- 房间视图
    def room_view(self):
        """房间准备界面要用的统一数据（房主与客户端走同一条渲染路径）。"""
        if self.host is not None:
            return {
                "room": self.host.room_name,
                "players": self.host.player_list(),
                "can_start": self.host.can_start(),
                "is_host": True,
                "max": self.host.max_players,
                "locked": bool(self.host.password_hash),
                "my_pid": "p1",
                "phase": self.host.match_phase,
            }
        if self.client is not None:
            st = self.client.state or {}
            return {
                "room": st.get("room", self.client.room_name),
                "players": st.get("players", []),
                "can_start": bool(st.get("can_start", False)),
                "is_host": False,
                "max": st.get("max", self.max_players),
                "locked": bool(st.get("locked", False)),
                "my_pid": self.client.my_pid,
                "phase": st.get("phase", "idle"),
            }
        return {"room": "", "players": [], "can_start": False,
                "is_host": False, "max": self.max_players,
                "locked": False, "my_pid": None, "phase": "idle"}

    def request_midjoin(self):
        """房间界面「进入对局」：请房主下发当前对局信息。"""
        if self.client is not None:
            return self.client.request_midjoin()
        return False

    def player_color(self, slot):
        cfg = self.config.get("net.json").get("colors", {})
        return tuple(cfg.get(f"p{slot}", [180, 190, 200]))

    # ---------------------------------------------------------- 开局流程
    def start_match(self):
        """房主点「开始游戏」：广播 START，全体切到加载场景。"""
        if self.host is None:
            return False
        sec = float(self.config.get("net.json").get("net", {}).get("countdown", 3.0))
        return self.host.start_match(sec, video=self._pick_video_intro())

    def _pick_video_intro(self):
        """联机开场的启动动画：**固定用视频**，不再走原版 INTRO 演出。

        房主掷一次骰子，从 `video.json::startup_pool` 里等概率挑一段
        （默认 A / B 各 50%），结果随 START 下发，成员跟随 —— 不各自掷，
        保证全队看的是同一段。

        池里素材缺失（没下完 / 没解码器）的段自动跳过；一段都不可用才返回 ""，
        调用方会退回原版 INTRO，总比让人对着黑屏强。
        """
        import random
        g = self.game
        if g is None or not getattr(g, "video_enabled", None) or not g.video_enabled():
            return ""
        cfg = self.config.get("video.json") or {}
        pool = [str(k) for k in (cfg.get("startup_pool") or [])]
        ready = [k for k in pool if g.video_ready(k)]
        if not ready:
            return ""
        return random.choice(ready)

    def video_intro_planned(self):
        """这一局开场用哪段视频（房主自己 / 客户端收到的 START 标记）。

        返回视频 key（`mt_start` / `mt_start2` …），空串表示不走视频（回退原版 INTRO）。
        """
        if self.host is not None:
            return _vid_key(getattr(self.host, "video_intro", ""))
        if self.client is not None:
            return _vid_key((self.client.match or {}).get("vid"))
        return ""

    def report_loaded(self):
        """本地地图加载完 → 上报 Ready_To_Play（房主本地记一笔即可）。"""
        if self.host is not None:
            self.host.on_ready_to_play("p1")
            return True
        if self.client is not None:
            return self.client.send_ready_to_play()
        return False

    def match_view(self):
        if self.host is not None:
            return self.host.match_view()
        if self.client is not None:
            mv = dict(self.client.match)
            return mv
        return {"phase": "idle", "seconds": 0.0, "total": 3.0,
                "reason": "", "loaded": 0, "need": 0, "players": []}

    def cancel_match(self, reason="开局已取消"):
        if self.host is not None:
            self.host.cancel_countdown(reason)

    # ==================================================== 第四阶段：对局
    def my_pid(self):
        if self.host is not None:
            return "p1"
        if self.client is not None:
            return self.client.my_pid
        return None

    def is_host_match(self):
        return self.in_game and self.host is not None

    def is_client_match(self):
        return self.in_game and self.client is not None

    def roster_list(self):
        """[{pid,slot,name,host,color}]，房主/客户端走同一份结构。"""
        if self.host is not None:
            return self.host.roster()
        if self.client is not None:
            raw = self.client.roster or (self.client.state or {}).get("players", [])
            out = []
            for p in raw:
                slot = int(p.get("slot", 1) or 1)
                out.append({"pid": p.get("pid"), "slot": slot,
                            "name": p.get("name", "玩家"),
                            "host": bool(p.get("host")),
                            "color": list(self.player_color(slot))})
            return out
        return []

    def intro_begin(self):
        """本端开演：记下起点，供慢加载的一端对齐时间轴。"""
        self.intro_sync_at = time.monotonic()

    def intro_age(self):
        """距离「开演信号」过去了多久（秒）。没收到信号就是 0。"""
        if self.intro_sync_at is None:
            return 0.0
        return max(0.0, time.monotonic() - self.intro_sync_at)

    def intro_finished(self):
        """本端入场演出播完（由 GameManager.finish_intro 调用）。"""
        self.intro_pending = False
        self.intro_done = True

    # ---------------------------------------------------------- 进 / 出对局
    def enter_match(self, mid=False):
        """倒计时归零、本端已切进 PLAYING 时调用一次。

        `mid=True`：中途加入。此时不重置难度/阵亡策略，也不回集结区，
        阶段、难度、策略全部沿用房主在该包（MJ）里下发的值。
        """
        g = self.game
        if g is None:
            return
        self.in_game = True
        self.match_started_at = time.monotonic()
        self._nid, self._uid = 1, 1
        self._local_drop_seq = 0
        self._known_nids, self._known_uids = {}, {}
        self._region_sent = g.region_mgr.current_id or ""
        self._input_rate.acc = 0.0
        self._vital_rate.acc = 0.0
        self._last_vitals = None
        if self.host is not None:
            self.host.begin_play()
        if self.client is not None:
            self.client.begin_play()
        self.puzzle_busy.clear()
        self.pz_solved.clear()
        self.spectating = False
        if mid:
            self.intro_pending = False        # 中途加入不播
            self.intro_done = True
        else:
            self.intro_pending = True
            self.intro_done = False
        if mid and self.client is not None:
            mj = self.client.mid_join or {}
            phase = str(mj.get("phase", "run") or "run")
            self.run_phase = "warmup" if phase == "warmup" else "run"
            if mj.get("diff") in self.difficulties:
                self.difficulty = mj["diff"]
            if mj.get("pol") in self.death_policies:
                self.death_policy = mj["pol"]
            self.arrived = set(mj.get("arrived") or [])
            # 我已经站在图里了：请房主把世界与名单推过来
            self.client.send_joined_map()
            g.log.add("NET", f"中途加入对局 region={g.region_mgr.current_id} "
                             f"phase={self.run_phase} diff={self.difficulty}")
        else:
            # 新一轮对局：回到集结区试枪阶段，清掉上一轮的到达/机关状态
            self.run_phase = "warmup"
            self.arrived.clear()
            if self.host is not None:
                self.difficulty = self.default_difficulty
                self.death_policy = self.default_death_policy
        self._rebuild_players()
        # 分图探索：开局所有人都在同一张图，进度 = 当前图
        # （中途加入的人跟着房主下发的 tz 走）
        here = g.region_mgr.current_id or ""
        tz = ""
        if mid and self.client is not None:
            tz = str((self.client.mid_join or {}).get("tz", "") or "")
        self.team_latest_zone = tz or here
        self.host_zone = here
        self.solo = False
        self.zone_history = [here] if here else []
        if not mid:
            # 房主：以自己的开演时刻为锚点；客户端：如果已经先收到房主的 intro 包，
            # 就保留那个锚点（这样它加载慢了几秒也能从房主的进度接着演）。
            if self.host is not None or self.intro_sync_at is None:
                self.intro_begin()
        if self.host is not None and not mid:
            # 让客户端也知道「该演入场了」；即使这一包丢了，各端也会在
            # 加载结束的那一刻自己开演（本地计时、7 秒必结束），不会卡黑屏。
            self.host.broadcast_event("intro", n=len(g.intro_players()))
        g.log.add("NET", f"进入对局 role={'房主' if self.host is not None else '客户端'} "
                         f"region={g.region_mgr.current_id} "
                         f"peers={len(self.peers)} world="
                         f"{g.camera.bounds[0]:.0f}x{g.camera.bounds[1]:.0f}")

    # ================================================ 第五阶段：准备 / 难度 / 机关
    def is_warmup(self):
        """是否处在「集结区试枪」阶段（可 PvP、死亡后场中复活）。"""
        return self.in_game and self.run_phase == "warmup"

    def is_run(self):
        return self.in_game and self.run_phase == "run"

    # ================================================ 分图探索（第七阶段）
    def my_zone(self):
        g = self.game
        return (g.region_mgr.current_id or "") if g is not None else ""

    def _zone_index(self, rid):
        """区域的「推进序号」：越大越靠后。集结区（warmup）恒为 -1。

        不能用地区数组下标直接比 —— 集结区排在数组最后但逻辑上在**最前**，
        拿它当基准会让「集结区 → 管道入口」被判成「后退」而拒绝更新。
        """
        g = self.game
        if g is None or not rid:
            return -1
        defs = g.region_mgr.region_defs
        info = next((r for r in defs if r["id"] == rid), None)
        if info is None or info.get("arena") or rid == self.warmup_region:
            return -1
        return next((i for i, r in enumerate(defs) if r["id"] == rid), -1)

    def note_zone(self, rid):
        """记一笔「本端经过/进入了哪张图」，供返回门与调试用。

        压栈时去掉与栈顶重复的项：同一张图连刷几次不会把栈撑爆。
        """
        rid = str(rid or "")
        if not rid:
            return
        if self.zone_history and self.zone_history[-1] == rid:
            return
        self.zone_history.append(rid)
        if len(self.zone_history) > 32:
            del self.zone_history[0]

    def zone_back(self):
        """弹出并返回「上一个经过的区域」（没有就返回空串）。"""
        here = self.my_zone()
        while self.zone_history:
            rid = self.zone_history.pop()
            if rid and rid != here:
                return rid
        return ""

    def same_zone(self):
        """本端是否和队伍最新进度在同一张图（不知道进度时按「是」处理）。"""
        tz = self.team_latest_zone
        return (not tz) or self.my_zone() == tz

    @property
    def split_world(self):
        """本端和**房主**不在同一张图：该地图由本端自己权威模拟。

        联机的地图状态是「谁在那张图，谁就在本机算」。房主缺席的地图如果还
        靠房主算，客户端既收不到敌人也打不死怪（悬空坐标）。所以分图时：
        敌人 AI / 子弹伤害 / 拾取 / 机关全部走本地，房主只保留各图的
        累计状态（已解机关、敌人存根），回到那张图时自然接上。
        """
        if not self.in_game or self.client is None:
            return False
        hz = self.host_zone
        return bool(hz) and hz != self.my_zone()

    def _note_team_zone(self, rid):
        """更新「团队最新进度地图」：只前进不后退，变了就广播。"""
        rid = str(rid or "")
        if not rid:
            return False
        if self._zone_index(rid) <= self._zone_index(self.team_latest_zone):
            return False
        self.team_latest_zone = rid
        if self.host is not None:
            self.host.broadcast_event("tz", reg=rid)
        g = self.game
        if g is not None:
            g.log.add("NET", f"团队进度 → {rid}")
        return True

    def regroup(self, force=False):
        """按 Enter 归队：传送到「团队最新进度地图」的出生点。

        同图时什么都不做（只提示「你已与队友汇合」），避免误触瞬移。
        """
        g = self.game
        if g is None or not self.in_game:
            return False
        if g.fading():
            return False
        tz = self.team_latest_zone
        if not tz:
            g.toast("还没有可归队的队友位置", 1.8)
            return False
        if self.my_zone() == tz and not force:
            g.toast("你已与队友汇合", 1.6)
            g.audio.play("ui_cancel")
            return False
        if getattr(g, "lan_downed", False):
            g.toast("你已阵亡 · 等队友推进或复活后再归队", 2.2)
            g.audio.play("ui_cancel")
            return False
        if not any(r["id"] == tz for r in g.region_mgr.region_defs):
            g.toast("队友所在区域不可达", 1.8)
            return False
        self.solo = False
        g.audio.play("ui_confirm")
        g._transition_to_region(tz, "forward")     # 落点是该区域默认出生点
        g.toast(f"已归队 · {g.region_mgr.region_name(tz)}", 2.4)
        g.log.add("NET", f"归队 → {tz}")
        return True

    def player_name(self, pid):
        for p in self.roster_list():
            if p.get("pid") == pid:
                return p.get("name") or pid
        return pid or "队友"

    def need_count(self, total=None):
        """当前难度下「要几个人到出口」才能全队前进。"""
        if total is None:
            total = max(1, len(self.roster_list()))
        if self.difficulty == "hard":
            return total
        if self.difficulty == "normal":
            return max(1, (total + 1) // 2)      # 至少一半（向上取整）
        return 1                                  # easy：一个人到就全队走

    def difficulty_label(self):
        return {"easy": "简单", "normal": "普通", "hard": "困难"}.get(
            self.difficulty, self.difficulty)

    # ---------------------------------------------------- 准备阶段 → 正式推进
    def begin_real_match(self):
        """房主在集结区按 Enter：全员切到实战首关。"""
        if self.host is None or not self.in_game:
            return False
        if self.run_phase != "warmup":
            return False
        self.run_phase = "run"
        self.arrived.clear()
        self.spectating = False
        self.host.broadcast_event("begin", reg=self.first_region)
        self._go_region(self.first_region)
        self._note_team_zone(self.first_region)      # 集结区试枪 → 正式首关
        g = self.game
        if g is not None:
            g.log.add("NET", f"准备阶段结束 → 进入 {self.first_region}")
            # 反应堆危机从这里才开始计时（集结区不计时）
            if (g.reactor.cfg.get("activate_on", "new_game") == "new_game"
                    and not g.reactor.active):
                g.reactor.start()
            g.toast("对局开始 · 向反应堆核心推进", 2.6)
        return True

    def _go_region(self, reg):
        g = self.game
        if g is None or not reg:
            return False
        if reg == g.region_mgr.current_id:
            return False
        if not any(r["id"] == reg for r in g.region_mgr.region_defs):
            g.log.warn(f"区域不存在：{reg}", tag="NET")
            return False
        g._transition_to_region(reg, "forward")
        return True

    # ---------------------------------------------------- 到达出口 / 难度判定
    def request_advance(self):
        """本端走到出口按 E：交给房主按难度裁决。"""
        if not self.is_run():
            return False
        if self.host is not None:
            self._host_on_door("p1", None)
            return True
        if self.client is not None:
            return self.client.request_advance()
        return False

    def _host_on_door(self, pid, pkt=None):
        """房主收到「某人到出口」：记账 → 够人数就全队前进，否则本人旁观。"""
        g = self.game
        if g is None or not self.is_run():
            return
        here = g.region_mgr.current_id or ""
        if pid != self.my_pid():
            n = self.peers.get(pid)
            if n is not None and n.region and n.region != here:
                # 他在另一张图按了那张图的出口门：不能算作「本图有一个人到了」
                return
        total = max(1, len(self.roster_list()))
        if pid not in self.arrived:
            self.arrived.add(pid)
        need = self.need_count(total)
        got = len(self.arrived)
        name = self.player_name(pid)
        if got >= need:
            nxt = g.region_mgr.next_region_id()
            if not nxt:
                g.toast("已经是最后一个区域了", 2.0)
                return
            self._note_team_zone(nxt)
            self.host.broadcast_event("regall", reg=nxt, frm=here,
                                      reason=f"{name} 抵达出口")
            self._apply_reg_all(nxt, frm=here)
            return
        # 人数不够：请求者进入旁观等待
        self.host.broadcast_event("arrived", pid=pid, n=got, need=need, total=total)
        if pid == self.my_pid():
            self.spectating = True
            g.toast(f"等待队友抵达出口（{got}/{need}）", 2.4)
        else:
            g.toast(f"{name} 已抵达出口（{got}/{need}）", 1.8)

    def _apply_reg_all(self, reg, frm=""):
        """全队统一前进（房主下发）：清旁观、清到达计数、切区。

        「阵亡 → 下一张地图复活」也挂在这里：换图这一刻，倒下的队友跟着队伍
        在新的区域出生点起来（`revive_after_advance`），所以房主与客户端
        都必须走这一个函数，不能各抄一份换区代码。

        `frm` = 队伍**离开**的那张图。本端不在 `frm`（说明自己分头去了别的图）
        时**不跟着走**：留在原地，屏幕下方提示按 Enter 归队。这条是「分图探索」
        的核心 —— 以前一律跟着切区，玩家刚退回去就被拉回来，等于白退。
        """
        self.arrived.clear()
        self.spectating = False
        g = self.game
        here = g.region_mgr.current_id if g is not None else ""
        self._note_team_zone(reg)
        # 「不在队伍出发的那张图」= 分头行动，留守原地等 Enter 归队。
        # 注意 `here == reg` 是**不算**离队的：可能快照跟随已经先一步把本端
        # 送到了目标图（包序不同），这时要照常走归队复活，不能把人卡成等待状态。
        if frm and here and here != frm and here != reg:
            self.solo = True
            if g is not None:
                g.log.add("NET", f"队伍从 {frm} 前进到 {reg}，本端在 {here} 留守")
                g.toast(f"队伍已前往 {g.region_mgr.region_name(reg)} · "
                        f"按 [Enter] 归队", 3.0)
            return
        self.solo = False
        self._go_region(reg)
        if g is not None and getattr(g, "lan_downed", False):
            g.revive_after_advance()

    # ---------------------------------------------------- 房间设置（难度 / 阵亡处理）
    def set_difficulty(self, value):
        """房主改难度并广播；客户端调用无效（返回 False）。"""
        if self.host is None:
            return False
        if value not in self.difficulties:
            return False
        self.difficulty = value
        self._broadcast_settings()
        return True

    def cycle_difficulty(self, step=1):
        if self.host is None:
            return False
        try:
            i = self.difficulties.index(self.difficulty)
        except ValueError:
            i = 0
        return self.set_difficulty(self.difficulties[(i + step) % len(self.difficulties)])

    def death_policy_label(self):
        return {"respawn": "本图出生点复活",
                "next_region": "下一张地图复活"}.get(self.death_policy, self.death_policy)

    def set_death_policy(self, value):
        """房主改「阵亡后怎么办」并广播；客户端调用无效。"""
        if self.host is None:
            return False
        if value not in self.death_policies:
            return False
        self.death_policy = value
        self._broadcast_settings()
        return True

    def cycle_death_policy(self, step=1):
        if self.host is None:
            return False
        try:
            i = self.death_policies.index(self.death_policy)
        except ValueError:
            i = 0
        return self.set_death_policy(
            self.death_policies[(i + step) % len(self.death_policies)])

    def _broadcast_settings(self):
        """mset 是全量设置包：客户端拿到就是权威值，不用追踪增量。"""
        if self.host is None:
            return False
        self.host.broadcast_event("mset", diff=self.difficulty,
                                  pol=self.death_policy)
        self.host.dirty = True
        return True

    def death_policy_desc(self):
        g = self.game
        delay = int(round(self.respawn_delay))
        if self.death_policy == "next_region":
            return "阵亡后等待队伍进入下一张地图，在新的出生点归队"
        return f"阵亡 {delay} 秒后在本图出生点满血复活"

    def _apply_settings(self, ev):
        d = str(ev.get("diff", "") or "")
        if d in self.difficulties:
            self.difficulty = d
        p = str(ev.get("pol", "") or "")
        if p in self.death_policies:
            self.death_policy = p

    # ---------------------------------------------------- 机关：解谜 / 占用
    def puzzle_solved_send(self, puzzle_id):
        """本端解开了机关：房主直接生效并广播，客户端发请求。"""
        pid_ = str(puzzle_id or "")
        if not pid_:
            return False
        self.pz_solved.add(pid_)
        self.puzzle_busy.pop(pid_, None)
        if self.host is not None:
            self.host.broadcast_event("pz", solved=sorted(self.pz_solved),
                                      busy={k: v for k, v in self.puzzle_busy.items()})
            g = self.game
            pz = (next((p for p in g.puzzles.puzzles if p.id == pid_), None)
                  if g is not None else None)
            if pz is not None and hasattr(g, "on_puzzle_solved"):
                g.on_puzzle_solved(pz, opened_region=(pz.on_solve or {}).get("open_region"))
            return True
        if self.client is not None:
            sent = self.client.send_puzzle_solved(pid_)
            if self.split_world:
                # 房主不在本图：机关只有本机能算，先本地生效（否则这区的门永远开不了）
                self.pz_solved.add(pid_)
                self.puzzle_busy.pop(pid_, None)
                g = self.game
                pz = (next((p for p in g.puzzles.puzzles if p.id == pid_), None)
                      if g is not None else None)
                if pz is not None and hasattr(g, "on_puzzle_solved"):
                    # `on_puzzle_solved` 自己是幂等的（按 solved_puzzles 去重），
                    # 这里不看 pz.solved —— 它在 solve_success 里已经置 True 了
                    g.on_puzzle_solved(pz,
                                       opened_region=(pz.on_solve or {}).get("open_region"))
            return sent
        return False

    def puzzle_busy_set(self, puzzle_id, busy=True):
        """开始 / 结束操作某个机关。别人会看到「XXX 正在操作机关」。"""
        pid_ = str(puzzle_id or "")
        if not pid_ or not self.in_game:
            return False
        me = self.my_pid()
        if busy:
            self.puzzle_busy[pid_] = me
        else:
            if self.puzzle_busy.get(pid_) == me:
                self.puzzle_busy.pop(pid_, None)
        if self.host is not None:
            self.host.broadcast_event("pz", solved=sorted(self.pz_solved),
                                      busy={k: v for k, v in self.puzzle_busy.items()})
            return True
        if self.client is not None:
            return self.client.send_puzzle_busy(pid_, busy)
        return False

    def puzzle_blocker(self, puzzle_id):
        """这个机关被谁占着（返回昵称，空串表示没人）。自己占的不算阻塞。"""
        owner = self.puzzle_busy.get(str(puzzle_id or ""))
        if not owner or owner == self.my_pid():
            return ""
        return self.player_name(owner)

    def _apply_pz_state(self, ev):
        solved = ev.get("solved")
        if isinstance(solved, list):
            self.pz_solved = {str(x) for x in solved if x}
        busy = ev.get("busy")
        if isinstance(busy, dict):
            self.puzzle_busy = {str(k): v for k, v in busy.items() if v}

    def _host_on_pz_solve(self, pid, pkt):
        g = self.game
        if g is None:
            return
        pid_ = str(pkt.get("id", "") or "")
        if not pid_:
            return
        target = next((p for p in g.puzzles.puzzles if p.id == pid_), None)
        if target is None:
            # 房主不在那张图 → 本机没有这个机关对象。只记账并广播：
            # 分图时机关由那边的客户端自己算，房主只保留「已解」的累计状态。
            if pid_ in self.pz_solved:
                return
            self.pz_solved.add(pid_)
            self.puzzle_busy.pop(pid_, None)
            self.host.broadcast_event("pz", solved=sorted(self.pz_solved),
                                      busy={k: v for k, v in self.puzzle_busy.items()})
            g.log.add("NET", f"{self.player_name(pid)} 在别的地图解开了 {pid_}（记账）")
            return
        if target.solved:
            return                      # 已经没有意义：不回包，等下次全量对齐
        owner = self.puzzle_busy.get(pid_)
        if owner and owner != pid:
            return                      # 别人正在操作，这次请求作废
        self.puzzle_busy.pop(pid_, None)
        self.pz_solved.add(pid_)
        target.solved = True
        g.on_puzzle_solved(target, opened_region=target.on_solve.get("open_region"))
        self.host.broadcast_event("pz", solved=sorted(self.pz_solved),
                                  busy={k: v for k, v in self.puzzle_busy.items()})
        g.log.add("NET", f"{self.player_name(pid)} 解开机关 {target.name}")

    def _host_on_pz_busy(self, pid, pkt):
        pid_ = str(pkt.get("id", "") or "")
        if not pid_:
            return
        if bool(int(pkt.get("b", 1) or 0)):
            self.puzzle_busy[pid_] = pid
        elif self.puzzle_busy.get(pid_) == pid:
            self.puzzle_busy.pop(pid_, None)
        self.host.broadcast_event("pz", solved=sorted(self.pz_solved),
                                  busy={k: v for k, v in self.puzzle_busy.items()})

    def _host_on_door_hook(self, pid, pkt):
        self._host_on_door(pid, pkt)

    # ---------------------------------------------------- 聊天
    def chat_send(self, text):
        """本端发一条聊天。

        房主：直接入账并广播；客户端：发给房主，**等房主回广播**才显示 ——
        这样所有人看到的顺序完全一致，也不会有人能伪造别人的名字。
        """
        msg = self.chat_log.clean(text)
        if not msg or not self.in_game:
            return False
        me = self.my_pid() or ""
        name = self.player_name(me) if me else self.nickname
        if self.host is not None:
            self._chat_append(me, name, msg)
            self.host.broadcast_event("chat", pid=me, name=name, text=msg)
            return True
        if self.client is not None:
            return self.client.send_chat(msg)
        return False

    def _chat_append(self, pid, name, text, color=None):
        g = self.game
        col = tuple(color) if color else self.player_color(self._slot_of(pid))
        item = self.chat_log.add(name, col, text, t=(g.time if g is not None else None))
        if item is not None and g is not None:
            g.log.add("NET", f"聊天 {item['name']}: {item['text']}")
        return item

    def _slot_of(self, pid):
        for r in self.roster_list():
            if r.get("pid") == pid:
                return int(r.get("slot", 1) or 1)
        return 1

    def _on_peer_chat(self, pid, pkt):
        """房主收到某个客户端的一条聊天：清洗 → 限频 → 入账 → 广播。"""
        if self.host is None or not self.in_game:
            return
        text = self.chat_log.clean(str(pkt.get("text", "")))
        if not text:
            return
        now = time.monotonic()
        if now - self._chat_last.get(pid, 0.0) < 0.12:      # 防刷屏
            return
        self._chat_last[pid] = now
        name = self.player_name(pid)
        self._chat_append(pid, name, text)
        self.host.broadcast_event("chat", pid=pid, name=name, text=text)

    def _on_peer_joined_map(self, pid, pkt):
        """中途加入的新玩家已经把当前地图加载好了：补推世界 / 名单。

        客户端在加载前收到的 WORLD 会因为「区域对不上」被丢弃，
        所以这里必须等他落地后再发一次，否则他会看到一张没有敌人的空图。
        """
        h = self.host
        g = self.game
        if h is None or g is None:
            return
        h.send_to(pid, {"t": P.PKT_ROSTER, "ps": h.roster()})
        if h.world_fn is not None:
            try:
                w = h.world_fn()
            except Exception as e:
                print(f"[LAN] 中途加入补推世界失败: {e}")
                w = None
            if w:
                h.send_to(pid, w)
        # 已经解开的机关也要补一次，否则他会在队伍早解过的机关前面被门锁住
        h.send_to(pid, S.event("pz", solved=sorted(self.pz_solved),
                               busy=dict(self.puzzle_busy)))
        h.broadcast_roster()            # 让其他人 HUD 上多出一行
        g.log.add("NET", f"{pid} 中途接入 {g.region_mgr.current_id}")
        g.toast(f"{self.player_name(pid)} 中途加入了队伍", 2.2)
        self.host.dirty = True

    def midjoin_info(self):
        """房主：告诉中途加入者「现在在哪 / 什么阶段 / 房间怎么设的」。"""
        g = self.game
        if g is None or not self.in_game or not self.allow_mid_join:
            return None
        rid = g.region_mgr.current_id or ""
        if not rid:
            return None
        try:
            x, y = g.region_mgr.entry_pixel("left")
        except Exception:
            x, y = g.player.x, g.player.y
        return {"reg": rid, "x": round(float(x), 1), "y": round(float(y), 1),
                "phase": self.run_phase, "diff": self.difficulty,
                "pol": self.death_policy, "arrived": sorted(self.arrived),
                "tz": self.team_latest_zone}

    def leave_match(self):
        self._teardown_match()

    def _teardown_match(self):
        self.in_game = False
        self.run_phase = "warmup"
        self.team_latest_zone = ""
        self.host_zone = ""
        self.solo = False
        self.zone_history = []
        self.arrived.clear()
        self.spectating = False
        self.puzzle_busy.clear()
        self.pz_solved.clear()
        self._rc_seen = False
        self.escape_toast_done = False
        self.chat_log.clear()
        self._chat_last.clear()
        self.peers.clear()
        self.remote_by.clear()
        self.net_enemies.clear()
        self.net_items.clear()
        self._known_nids.clear()
        self._known_uids.clear()
        self._roster_key = ()
        g = self.game
        if g is not None:
            g.remote_players = []

    def _rebuild_players(self):
        g = self.game
        if g is None:
            return
        my = self.my_pid()
        roster = self.roster_list()
        self.peers.clear()
        self.remote_by.clear()
        g.remote_players = []
        max_hp = float(getattr(g.player, "max_health", 100.0))
        for r in roster:
            pid = r.get("pid")
            if not pid or pid == my:
                continue
            slot = int(r.get("slot", 1) or 1)
            color = tuple(r.get("color") or self.player_color(slot))
            np_ = S.NetPlayer(pid, slot, r.get("name", "玩家"), color,
                              bool(r.get("host")), max_hp)
            np_.x, np_.y = g.player.x, g.player.y
            np_.region = g.region_mgr.current_id or ""
            self.peers[pid] = np_
            rp = RemotePlayer(g.config, g.scene, pid, slot,
                              r.get("name", "玩家"), color, max_hp)
            rp.pc.x, rp.pc.y = g.player.x, g.player.y
            g.remote_players.append(rp)
            self.remote_by[pid] = rp
        self._roster_key = tuple(sorted(self.peers.keys()))

    def _sync_roster(self):
        roster = self.roster_list()
        my = self.my_pid()
        pids = tuple(sorted(r["pid"] for r in roster if r.get("pid") and r["pid"] != my))
        if pids != self._roster_key:
            self._rebuild_players()

    # ---------------------------------------------------------- 每帧
    def broadcast_video_skip(self, kind=""):
        """房主按 Enter「开始游戏」：让所有没看完视频的人立刻关掉进对局。"""
        if self.host is not None:
            self.host.broadcast_event("vskip", vk=str(kind or ""))

    def broadcast_shield_break(self):
        """房主：护盾破裂 → 全员播同一段过场。"""
        if self.host is not None:
            self.host.broadcast_event("sbrk")

    def pump_video_events(self):
        """视频演出期间只消费「演出控制」类事件。

        演出时世界冻结（不推进 update_world），正常的事件消费不会发生；
        但 vskip / sbrk 是控制指令，必须马上生效，否则房主按了 Enter
        客户端还在看视频。其它事件（命中/掉落）在世界冻结期间本来就不会产生，
        直接丢掉即可。
        """
        cli = self.client
        if cli is None:
            return
        for ev in cli.take_events():
            k = ev.get("k")
            if k in ("vskip", "sbrk"):
                self._apply_event(ev)

    def tick(self, dt):
        """对局中每帧调用（由 GameManager.update_world 驱动）。"""
        if not self.in_game:
            return
        g = self.game
        if g is None:
            return
        self._region_follow_cd = max(0.0, self._region_follow_cd - dt)
        if self.client is not None:
            self._client_consume()
            self._client_send(dt)
            self._check_host_alive()
        self._sync_roster()
        self._step_peers(dt)

    def _check_host_alive(self):
        """房主跑了（或把我们踢了）：别让玩家对着一张冻结的地图继续走。"""
        cli = self.client
        if cli is None or cli.status not in (STATUS_CLOSED, STATUS_REJECTED, STATUS_FAILED):
            return
        g = self.game
        self._teardown_match()
        if g is None:
            return
        g.toast(cli.message or "与房主的连接已断开", 3.0)
        if g.machine.current_name == GameState.PLAYING:
            g.machine.change(GameState.MENU)

    def _step_peers(self, dt):
        for pid, n in self.peers.items():
            n.step(dt, self.interp_rate, self.snap_distance)
            rp = self.remote_by.get(pid)
            if rp is not None:
                rp.sync(n)
                rp.set_weapon(n.weapon)
                rp.update(dt)

    # ---------------------------------------------------------- 客户端收发
    def _client_send(self, dt):
        g = self.game
        cli = self.client
        if cli is None or not cli.is_joined:
            return
        if self._input_rate.tick(dt):
            cli.send_input(g.player.x, g.player.y, g.player.aim_angle,
                           bool(getattr(g.player, "moving", False)),
                           bool(getattr(g.player, "sprinting", False)))
        if self._vital_rate.tick(dt):
            w = g.weapon.current_weapon()
            vit = (round(g.player.health, 1), round(g.player.contamination, 1),
                   int(w.ammo) if w else 0, int(w.reserve) if w else 0,
                   g.player.health > 0)
            if vit != self._last_vitals:
                self._last_vitals = vit
                cli.send_vitals(*vit)
        rid = g.region_mgr.current_id or ""
        if rid != self._region_sent:
            self._region_sent = rid
            cli.send_region(rid)

    def _client_consume(self):
        cli = self.client
        g = self.game
        if cli is None:
            return
        if cli.world_pkt is not None:
            pkt, cli.world_pkt = cli.world_pkt, None
            self._apply_world(pkt)
        if cli.snapshot is not None:
            pkt, cli.snapshot = cli.snapshot, None
            self._apply_snapshot(pkt)
        for ev in cli.take_events():
            self._apply_event(ev)
        for dmg in cli.take_damage():
            amount = float(dmg.get("dmg", 0) or 0)
            if amount > 0:
                et = str(dmg.get("et", "default"))
                g.damage_player(amount, enemy_type=et, pvp=(et == "pvp"))

    def _apply_snapshot(self, pkt):
        g = self.game
        my = self.my_pid()
        my_zone = g.region_mgr.current_id or ""
        reg = pkt.get("reg") or ""
        if reg:
            self.host_zone = str(reg)
        tz = pkt.get("tz")
        if tz:
            self._note_team_zone(str(tz))
        # 反应堆（房主权威）：先对齐状态再处理其它，避免本机自模拟分叉
        rc = pkt.get("rc")
        if isinstance(rc, dict) and g is not None and g.reactor.active:
            first = not getattr(self, "_rc_seen", False)
            self._rc_seen = True
            g.apply_reactor_net(rc, first=first)
        rows = S.read_rows(pkt, "ps")
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 4:
                continue
            pid = row[0]
            if pid == my:
                continue
            n = self.peers.get(pid)
            if n is None:
                continue
            n.apply_row(row)
            rp = self.remote_by.get(pid)
            if n.region and my_zone and n.region != my_zone:
                # 不同地图：血量/弹药/武器照收（队友面板要显示），坐标不采信
                n.drop_position()
                if rp is not None:
                    rp.visible = False
            elif rp is not None:
                rp.visible = True
        # 敌人：只认「本端所在图」的那一份
        same_world = (not reg) or (str(reg) == my_zone)
        if same_world:
            for row in S.read_rows(pkt, "es"):
                d = S.read_enemy_row(row)
                if not d:
                    continue
                e = self.net_enemies.get(d["nid"])
                if e is None:
                    continue
                if d["hp"] < e.health:
                    e.hit_flash = 0.12
                e.health = d["hp"]
                e.net_set(d["x"], d["y"], d["aim"], state=S.state_name(d["state"]))
        # 区域跟随：房主换了区，这边一起走（漏收 regall 时的兜底）。
        # 主动离队（solo）时**不跟**，否则刚退回上一张图就被拽回去；
        # 阵亡等待中也不跟（由 regall 统一归队复活，乱跟会卡成「人到了但还躺着」）。
        if (self.follow_region and not self.solo and reg and my_zone
                and reg != my_zone and self._region_follow_cd <= 0.0
                and not g.fading() and not getattr(g, "lan_downed", False)):
            if any(r["id"] == reg for r in g.region_mgr.region_defs):
                self._region_follow_cd = 2.5
                # 不要在这里把 `_region_sent` 提前改成 reg：那会让本端
                # 永远不再发 REG 包，房主那边就一直以为我还留在上一张图
                # （分图判定、抵达计数都会跟着错）。真正的 REG 由 _client_send 发。
                g.log.add("NET", f"跟随房主换区 → {reg}（房主在 {reg}，本端在 "
                                 f"{my_zone}）")
                g.toast(f"跟随队伍 · {g.region_mgr.region_name(reg)}", 2.0)
                g._transition_to_region(reg, "forward")

    def _apply_world(self, pkt):
        g = self.game
        reg = pkt.get("reg") or ""
        if reg:
            self.host_zone = str(reg)
        tz = pkt.get("tz")
        if tz:
            self._note_team_zone(str(tz))
        if reg and g.region_mgr.current_id and reg != g.region_mgr.current_id:
            # 区域对不上：这张图的实体与我无关（分图探索），不建也不清
            return
        enemies = []
        self.net_enemies = {}
        for row in S.read_rows(pkt, "es"):
            d = S.read_world_enemy(row)
            if not d:
                continue
            e = g.make_net_enemy(d["type"], d["eid"], d["x"], d["y"])
            if e is None:
                continue
            e.net_id = d["nid"]
            e.health = d["hp"]
            e.facing = d["aim"]
            e.net_target = (d["x"], d["y"])
            self.net_enemies[d["nid"]] = e
            enemies.append(e)
        g.enemies = enemies
        items = []
        self.net_items = {}
        for row in S.read_rows(pkt, "it"):
            d = S.read_item_row(row)
            if not d:
                continue
            drop = self._make_drop(d["iid"], d["amount"], d["x"], d["y"])
            if drop is None:
                continue
            drop.net_uid = d["uid"]
            self.net_items[d["uid"]] = drop
            items.append(drop)
        old = g.items
        g.items = items
        # 本机刚丢下、房主还没收进快照的物品（负 uid）不能被全量冲掉，
        # 否则「丢完东西一换区就消失」。房主已经收录的同号物品以快照为准。
        for it in old:
            uid = int(getattr(it, "net_uid", 0) or 0)
            if uid < 0 and not it.collected and uid not in self.net_items:
                self.net_items[uid] = it
                g.items.append(it)

    def _make_drop(self, item_id, amount, x, y):
        g = self.game
        item = g.inventory.item_defs.get(item_id) if g else None
        if item is None:
            return None
        return Drop(item.id, amount, x, y, item.color, item.name, item.category)

    def _apply_event(self, ev):
        g = self.game
        k = ev.get("k")
        my = self.my_pid()
        my_zone = (g.region_mgr.current_id or "") if g is not None else ""
        # ---- 第五阶段：流程控制（复用 EV 包，同一条有序连接）----
        if k == "begin":
            self.run_phase = "run"
            self.arrived.clear()
            self.spectating = False
            reg0 = str(ev.get("reg", "") or self.first_region)
            self._note_team_zone(reg0)
            self._go_region(reg0)
            if g is not None:
                g.log.add("NET", f"房主开始对局 → {self.first_region}")
                if (g.reactor.cfg.get("activate_on", "new_game") == "new_game"
                        and not g.reactor.active):
                    g.reactor.start()
                g.toast("对局开始 · 向反应堆核心推进", 2.6)
            return
        if k == "regall":
            reg = str(ev.get("reg", "") or "")
            if g is not None:
                g.log.add("NET", f"全队前进 → {reg}（{ev.get('reason', '')}）")
            self._apply_reg_all(reg, frm=str(ev.get("frm", "") or ""))
            return
        if k == "tz":
            # 队伍最新进度变了（有队友第一次踏进更远的区域）
            reg = str(ev.get("reg", "") or "")
            if reg and self._note_team_zone(reg) and g is not None and not self.same_zone():
                g.toast(f"队伍已推进至 {g.region_mgr.region_name(reg)} · "
                        f"按 [Enter] 归队", 3.0)
            return
        if k == "arrived":
            pid = ev.get("pid")
            if pid:
                self.arrived.add(pid)       # 客户端也累加，只为把 (n/need) 显示对
            if pid == my:
                self.spectating = True
                if g is not None:
                    g.toast(f"等待队友抵达出口（{ev.get('n', 1)}/{ev.get('need', 1)}）", 2.4)
            elif g is not None:
                g.toast(f"{self.player_name(pid)} 已抵达出口（{ev.get('n', 1)}/"
                        f"{ev.get('need', 1)}）", 1.8)
            return
        if k == "pz":
            self._apply_pz_state(ev)
            if g is not None:
                g.sync_puzzles_from_net()
            return
        if k == "intro":
            # 房主开演了。这里**只记时间锚点，不切状态** ——
            # 把一个正在对局的玩家拽回演出比不同步更糟。
            self.intro_sync_at = time.monotonic()
            return
        if k == "vskip":
            # 房主按 Enter 开始游戏：没看完视频的人立刻关掉进对局
            if g is not None:
                g.on_net_video_skip()
            return
        if k == "sbrk":
            # 护盾破裂：全员播同一段过场（联机特有）
            if g is not None:
                g.on_net_shield_break()
            return

        if k == "mset":
            self._apply_settings(ev)
            if g is not None:
                g.toast(f"房间设置：{self.difficulty_label()} · "
                        f"阵亡{self.death_policy_label()}", 2.4)
            return
        if k == "chat":
            self._chat_append(str(ev.get("pid", "") or ""),
                              str(ev.get("name", "") or "玩家"),
                              str(ev.get("text", "") or ""))
            return
        # ---- 实体事件按地图隔离 ----
        # 别的地图的新增敌人/掉落、命中特效一律不落地：否则会在本图凭空
        # 长出另一张图的怪（坐标完全对不上），也白白吃带宽。
        er = ev.get("reg")
        if er and g is not None and str(er) != (g.region_mgr.current_id or ""):
            return
        if k == "enew":
            nid = int(ev.get("nid", 0) or 0)
            if not nid or nid in self.net_enemies:
                return
            e = g.make_net_enemy(str(ev.get("ty", "")), str(ev.get("id", "")),
                                 float(ev.get("x", 0.0)), float(ev.get("y", 0.0)))
            if e is None:
                return
            e.net_id = nid
            e.health = float(ev.get("hp", e.max_health) or e.max_health)
            e.facing = float(ev.get("a", 0.0) or 0.0)
            e.net_target = (e.x, e.y)
            self.net_enemies[nid] = e
            g.enemies.append(e)
        elif k == "edead":
            nid = int(ev.get("nid", 0) or 0)
            e = self.net_enemies.pop(nid, None)
            if e is not None:
                e.health = 0.0
                e.state = "dead"
                if e in g.enemies:
                    g.enemies.remove(e)
                g.particles.emit("ichor" if g._is_green(getattr(e, "color", (200, 60, 60)))
                                 else "blood", e.x, e.y)
        elif k == "hit":
            self._apply_hit_event(ev)
        elif k == "shot":
            if ev.get("pid") == my:
                return
            # 分图：他在另一张图开枪，本图不播（声音/轨迹都不要）
            ev_reg = str(ev.get("reg", "") or "")
            if ev_reg and my_zone and ev_reg != my_zone:
                return
            x, y = float(ev.get("x", 0.0) or 0.0), float(ev.get("y", 0.0) or 0.0)
            a = float(ev.get("a", 0.0) or 0.0)
            g.play_remote_shot(x, y, a, str(ev.get("w", "") or ""))
            n = self.peers.get(ev.get("pid"))
            if n is not None:
                n.shoot_timer = 0.12
            rp = self.remote_by.get(ev.get("pid"))
            if rp is not None:
                rp.pc.shoot_timer = 0.12
        elif k == "rmsg":
            # 引爆手续结果（房主裁定后广播）：操作者全屏提示，其它人看到谁干了什么
            pid = ev.get("pid")
            name = str(ev.get("name", "") or "队友")
            msg = str(ev.get("msg", "") or "")
            ok = bool(ev.get("ok"))
            if pid == my:
                g.toast(msg, 3.0)
            else:
                g.toast(f"{name}：{msg}", 3.0)
        elif k == "resc":
            # 有人从下水道逃生（临界阶段的队共享终点）
            pid = ev.get("pid")
            name = str(ev.get("name", "") or "队友")
            self.escape_toast_done = True
            if pid == my:
                if getattr(g, "fled", False) is not True:
                    g.fled = True
                    g.trigger_ending("escape")
            else:
                g.toast(f"{name} 已从下水道逃生 —— 反应堆危机解除", 3.5)
        elif k == "inew":
            self._add_drop(ev)
        elif k == "idel":
            uid = int(ev.get("uid", 0) or 0)
            drop = self.net_items.pop(uid, None)
            if drop is not None and drop in g.items:
                g.items.remove(drop)
        elif k == "igive":
            iid = str(ev.get("iid", ""))
            amt = max(1, int(ev.get("amt", 1) or 1))
            if iid:
                g.inventory.add(iid, amt)
                g.audio.play("pickup")
                item = g.inventory.item_defs.get(iid)
                g.toast(f"拾取 · {item.name if item else iid}", 1.4)

    def _apply_hit_event(self, ev):
        g = self.game
        x, y = float(ev.get("x", 0.0) or 0.0), float(ev.get("y", 0.0) or 0.0)
        nid = int(ev.get("nid", 0) or 0)
        e = self.net_enemies.get(nid)
        kind = ev.get("hk", "enemy")
        if kind == "wall":
            g.particles.emit("spark", x, y)
            g.decals.add_hole(x, y, 5, 1.6)
            g.audio.play("hit_wall", pan=g._pan(x))
            return
        if e is not None:
            e.hit_flash = 0.12
            gore = "ichor" if g._is_green(getattr(e, "color", (200, 60, 60))) else "blood"
        else:
            gore = "blood"
        g.particles.emit(gore, x, y)
        g.audio.play("hit_flesh", pan=g._pan(x))
        if int(ev.get("crit", 0) or 0):
            g.particles.emit("crit", x, y)
            g.decals.add_text(x, y - 18, f"{int(ev.get('dmg', 0) or 0)}!",
                              (255, 216, 92), 0.9, 22)
            g.audio.play("crit", pan=g._pan(x))

    def _add_drop(self, ev):
        g = self.game
        uid = int(ev.get("uid", 0) or 0)
        if not uid or uid in self.net_items:
            return
        drop = self._make_drop(str(ev.get("iid", "")), max(1, int(ev.get("amt", 1) or 1)),
                               float(ev.get("x", 0.0) or 0.0),
                               float(ev.get("y", 0.0) or 0.0))
        if drop is None:
            return
        drop.net_uid = uid
        self.net_items[uid] = drop
        g.items.append(drop)

    # ---------------------------------------------------------- 房主回调装配
    def _wire_host(self):
        h = self.host
        if h is None:
            return
        h.hooks = {
            "input": self._on_peer_input,
            "shot": self._on_peer_shot,
            "vitals": self._on_peer_vitals,
            "pick": self._on_peer_pick,
            "region": self._on_peer_region,
            "door": self._host_on_door_hook,
            "pz_solve": self._host_on_pz_solve,
            "pz_busy": self._host_on_pz_busy,
            "joined_map": self._on_peer_joined_map,
            "chat": self._on_peer_chat,
            "reactor_op": self._host_on_reactor_op,
            "drop": self._on_peer_drop,
        }
        h.snapshot_fn = self._host_snapshot
        h.world_fn = self._host_world
        h.midjoin_fn = self.midjoin_info
        h.snapshot_hz = self.snapshot_hz
        h.world_resync = self.world_resync

    # ---------------------------------------------------------- 房主：收
    def _on_peer_input(self, pid, pkt):
        n = self.peers.get(pid)
        if n is None:
            return
        x = S._f(pkt.get("x", n.x))
        y = S._f(pkt.get("y", n.y))
        if n.tx is None:
            n.x, n.y = x, y
        n.tx, n.ty = x, y
        n.taim = S._f(pkt.get("a", n.taim))
        n.moving = bool(pkt.get("m", 0))

    def _on_peer_vitals(self, pid, pkt):
        n = self.peers.get(pid)
        if n is None:
            return
        n.set_vitals(hp=pkt.get("hp"), rad=pkt.get("rad"),
                     ammo=pkt.get("am"), reserve=pkt.get("mg"),
                     alive=bool(pkt.get("al", 1)))

    def _on_peer_region(self, pid, pkt):
        n = self.peers.get(pid)
        if n is None:
            return
        reg = str(pkt.get("reg", "") or "")
        n.region = reg
        if reg:
            n.drop_position()          # 换图了：别从上一张图的坐标插值过来
        # 「任意队友首次进入更远的区域」→ 更新团队最新进度（只前进不后退）
        self._note_team_zone(reg)

    def _on_peer_shot(self, pid, pkt):
        g = self.game
        if g is None or not self.in_game:
            return
        n = self.peers.get(pid)
        if n is None:
            return
        here = g.region_mgr.current_id or ""
        if n.region and n.region != here:
            # 分图探索：他在另一张图开枪，不能拿他的坐标在本图做伤害判定
            return
        x = S._f(pkt.get("x", n.x))
        y = S._f(pkt.get("y", n.y))
        a = S._f(pkt.get("a", n.taim))
        wid = str(pkt.get("w", "") or "")
        if n.tx is None:
            n.x, n.y = x, y
        n.tx, n.ty = x, y
        n.taim = a
        n.weapon = wid or n.weapon
        n.shoot_timer = 0.12
        rp = self.remote_by.get(pid)
        if rp is not None:
            rp.set_weapon(n.weapon)
            rp.pc.shoot_timer = 0.12
        g.play_remote_shot(x, y, a, wid)
        if self.host is not None:
            self.host.broadcast_event("shot", pid=pid, x=round(x, 1), y=round(y, 1),
                                      a=round(a, 3), w=wid, reg=here)
        g.resolve_remote_shot(x, y, a, wid, pid)

    def _host_on_reactor_op(self, pid, pkt):
        """房主收到队员的反应堆操作：房主权威裁定，结果随下一帧快照同步。

        拉杆/开关：直接应用到房主反应堆（客户端已乐观生效，快照会把真实值带回去）；
        引爆手续：跑成功率判定并把结果广播给所有人；
        escape：逃生申请 —— 临界阶段谁先到下水道检修口，全队危机一起解除。
        """
        g = self.game
        r = g.reactor if g is not None else None
        if g is None or r is None or not self.in_game:
            return
        op = str(pkt.get("op", "") or "")
        idx = int(pkt.get("i", 0) or 0)
        val = float(pkt.get("val", 0.0) or 0.0)

        if op == "escape":
            if r.phase == "critical" and r.resolve_escape():
                name = self.player_name(pid)
                self.host.broadcast_event("resc", pid=pid, name=name)
                g.toast(f"{name} 已从下水道逃生 —— 反应堆危机解除", 3.5)
                g.log.add("NET", f"队员逃生成功（{name}）→ 危机解除")
            return
        if r.phase == "resolved":
            return                      # 停堆后不收任何操作
        if op == "emergency":
            ok, msg = r.try_emergency_shutdown()
            name = self.player_name(pid)
            self.host.broadcast_event("rmsg", pid=pid, name=name,
                                      ok=1 if ok else 0, msg=msg)
            g.log.add("NET", f"队员引爆手续（{name}）→ {'成功' if ok else '失败'}")
            return
        if op == "sl":
            r.adjust_sl(idx, val - r.sls[idx % max(1, r.sl_count)])
        elif op == "pl":
            r.adjust_pl(idx, val - r.pls[idx % max(1, r.pl_count)])
        elif op == "fan":
            r.adjust_fan(idx, val - r.fans[idx % max(1, r.fan_count)])
        elif op == "cool":
            i = idx % max(1, r.coolant_loops_count)
            r.adjust_coolant(i, val - r.coolant_loops[i]["level"])
        elif op == "cool_on":
            r.toggle_coolant(idx)
        elif op == "pump":
            i = idx % max(1, r.pump_count)
            r.adjust_pump(i, val - r.pumps[i]["level"])
        elif op == "pump_on":
            r.toggle_pump(idx)

    def _on_peer_pick(self, pid, pkt):
        g = self.game
        if g is None:
            return
        uid = int(pkt.get("uid", 0) or 0)
        if not uid:
            return
        n = self.peers.get(pid)
        if n is not None and n.region and n.region != (g.region_mgr.current_id or ""):
            return                       # 分图探索：别的地图的掉落不在本图结算
        target = None
        for it in g.items:
            if getattr(it, "net_uid", 0) == uid:
                target = it
                break
        if target is None or n is None:
            return
        if abs(target.x - n.x) > 110 or abs(target.y - n.y) > 110:
            return                       # 距离校验：防止改包隔空拾取
        target.collected = True
        g.items.remove(target)
        self.host.send_to(pid, S.event("igive", uid=uid, iid=target.item_id,
                                       amt=target.amount, x=round(target.x, 1),
                                       y=round(target.y, 1)))
        self.host.broadcast_event("idel", uid=uid)

    def _next_local_drop_uid(self):
        """客机本地丢弃物的编号：负数空间，按 pid 分段，绝不与房主的 `_uid` 相撞。

        房主从 1 开始正数递增；客机 p2 用 -200001、-200002…，p3 用 -300001…，
        这样两端各自造物体也不会重号。
        """
        pid = str(self.my_pid() or "p2")
        num = 2
        if pid.startswith("p") and pid[1:].isdigit():
            num = max(2, int(pid[1:]))
        self._local_drop_seq += 1
        return -(num * 100000 + self._local_drop_seq)

    def spawn_local_drop(self, item_id, amount, x, y):
        """客机把一件物品丢到自己脚下：**本机直接生成**，不等房主裁定。

        生成后向房主通告一次（`PKT_DROP`），房主只做镜像并转发给其他队友，
        不再决定「丢不丢得成」。分图探索时连通告都不发（房主在别的图）。
        """
        g = self.game
        if g is None:
            return None
        drop = self._make_drop(item_id, amount, x, y)
        if drop is None:
            return None
        uid = self._next_local_drop_uid()
        drop.net_uid = uid
        self.net_items[uid] = drop
        g.items.append(drop)
        if self.client is not None and self.in_game and not self.split_world:
            self.client.request_drop(item_id, amount, x=x, y=y, uid=uid)
        return drop

    def _on_peer_drop(self, pid, pkt):
        """客机通告「我在 (x, y) 丢下了一件物品」。

        掉落物**不是房主权威**了：客机自己生成，房主在这里只建一份同号镜像
        （`uid` 沿用客机给的负数编号）并广播 `inew`，让房主本人和其他队友都看得见、
        捡得到。位置做一次距离校验 —— 免得改包把东西丢到半张地图外。
        """
        g = self.game
        n = self.peers.get(pid)
        if g is None or n is None:
            return
        if n.region and n.region != (g.region_mgr.current_id or ""):
            return                       # 分图探索：别的地图的掉落不在本图结算
        iid = str(pkt.get("iid", "") or "")
        item = g.inventory.item_defs.get(iid)
        if item is None:
            return
        if item.category in ("story", "keycard"):
            return                       # 剧情物品 / 钥匙卡不允许丢（防误操作丢关键道具）
        amt = int(pkt.get("amt", 1) or 1)
        amt = max(1, min(amt, max(1, int(item.stack))))
        x = float(pkt.get("x", n.x) or n.x)
        y = float(pkt.get("y", n.y) or n.y)
        if abs(x - n.x) > 140 or abs(y - n.y) > 140:
            x, y = n.x, n.y              # 位置离本体太远 → 退回房主记录的坐标
        uid = int(pkt.get("u", 0) or 0)
        if uid >= 0:
            uid = self._uid              # 编号不合法（客机必须用负数段）→ 房主另发一个
            self._uid += 1
        elif uid in self.net_items:
            return                       # 重复通告：已经镜像过了
        drop = self._make_drop(iid, amt, x, y)
        if drop is None:
            return
        drop.net_uid = uid
        self.net_items[uid] = drop
        g.items.append(drop)
        # 立刻广播：客机自己会因「uid 已在 net_items」跳过，其他队友据此建物体
        self.host.broadcast_event("inew", uid=uid, iid=iid, amt=amt,
                                  x=round(x, 1), y=round(y, 1),
                                  reg=g.region_mgr.current_id or "")

    def _weapon_by_id(self, wid):
        g = self.game
        if g is None or not wid:
            return g.weapon.current_weapon() if g else None
        for w in g.weapon.weapon_states:
            if getattr(w, "id", "") == wid:
                return w
        return g.weapon.current_weapon()

    # ---------------------------------------------------------- 房主：发
    def _host_collect(self):
        """收集世界状态并补齐 id。返回 (enemy_rows, item_rows)。"""
        g = self.game
        if g is None:
            return [], []
        enemies = []
        for e in g.enemies:
            if e.dead:
                continue
            nid = int(getattr(e, "net_id", 0) or 0)
            if not nid:
                nid = self._nid
                self._nid += 1
                e.net_id = nid
            enemies.append((nid, e.type, e.id, e.x, e.y, e.facing, e.health,
                            float(getattr(e, "max_health", e.health) or e.health),
                            e.state))
            if len(enemies) >= self.max_enemies:
                break
        items = []
        for it in g.items:
            if it.collected:
                continue
            uid = int(getattr(it, "net_uid", 0) or 0)
            if not uid:
                uid = self._uid
                self._uid += 1
                it.net_uid = uid
            items.append((uid, it.item_id, it.amount, it.x, it.y))
            if len(items) >= self.max_items:
                break
        return enemies, items

    def _host_world(self):
        g = self.game
        if g is None:
            return None
        enemies, items = self._host_collect()
        self._known_nids = {row[0]: (row[3], row[4]) for row in enemies}
        self._known_uids = {row[0]: True for row in items}
        return S.world(g.region_mgr.current_id or "",
                       [[nid, ty, eid, round(x, 1), round(y, 1), round(a, 2), int(hp)]
                        for (nid, ty, eid, x, y, a, hp, _mx, _st) in enemies],
                       S.pack_items(items), tz=self.team_latest_zone)

    def _host_snapshot(self):
        g = self.game
        if g is None or not self.in_game:
            return []
        pkts = []
        enemies, items = self._host_collect()
        cur_region = g.region_mgr.current_id or ""

        # 新增敌人 / 新增掉落：事件包（客户端据此建实体）。带上 `reg`，
        # 别的图的客户端会直接丢掉，不会在本图长出另一张图的怪。
        for (nid, ty, eid, x, y, a, hp, max_hp, _st) in enemies:
            if nid not in self._known_nids:
                pkts.append(S.event("enew", reg=cur_region, nid=nid, ty=ty, id=eid,
                                    x=round(x, 1), y=round(y, 1), a=round(a, 2),
                                    hp=int(hp), mx=int(max_hp)))
        cur_nids = {row[0] for row in enemies}
        for nid in list(self._known_nids.keys()):
            if nid not in cur_nids:
                pkts.append(S.event("edead", reg=cur_region, nid=nid))
        self._known_nids = {row[0]: (row[3], row[4]) for row in enemies}

        for (uid, iid, amt, x, y) in items:
            if uid not in self._known_uids:
                pkts.append(S.event("inew", reg=cur_region, uid=uid, iid=iid, amt=amt,
                                    x=round(x, 1), y=round(y, 1)))
        cur_uids = {row[0] for row in items}
        for uid in list(self._known_uids.keys()):
            if uid not in cur_uids:
                pkts.append(S.event("idel", reg=cur_region, uid=uid))
        self._known_uids = {row[0]: True for row in items}

        w = g.weapon.current_weapon()
        rows = [("p1", g.player.x, g.player.y, g.player.aim_angle,
                 g.player.health, g.player.contamination,
                 w.ammo if w else 0, w.reserve if w else 0,
                 g.player.health > 0, getattr(g.player, "moving", False),
                 getattr(w, "id", "") if w else "", cur_region)]
        for pid, n in self.peers.items():
            rows.append((pid, n.x, n.y, n.aim, n.hp, n.rad,
                         n.ammo, n.reserve, n.alive, n.moving,
                         n.weapon, n.region or ""))
        enemy_rows = [(nid, x, y, a, hp, S.state_code(st))
                      for (nid, _ty, _eid, x, y, a, hp, _mx, st) in enemies]
        seq = (self.host._snap_seq + 1) if self.host is not None else 0
        pkt = S.snapshot(seq, cur_region,
                         S.pack_players(rows), S.pack_enemies(enemy_rows),
                         tz=self.team_latest_zone)
        # 反应堆危机链（房主权威）：快照里带一份全量状态
        if g.reactor.active:
            pkt["rc"] = g.reactor.net_state()
        pkts.append(pkt)
        return pkts

    # ---------------------------------------------------------- 房主：伤害转发
    def host_broadcast_hit(self, kind="enemy", **kw):
        if self.host is None or not self.in_game:
            return
        g = self.game
        reg = (g.region_mgr.current_id or "") if g is not None else ""
        # 注意别用 kind= 这个键名：broadcast_event 的第一个位置参数就叫 kind
        self.host.broadcast_event("hit", hk=kind, reg=reg, **kw)

    def damage_peer(self, pid, amount, enemy_type="default"):
        """怪物打到的是远端玩家：房主只负责把这一下转发过去。"""
        if self.host is None:
            return
        self.host.send_to(pid, {"t": P.PKT_DAMAGE, "dmg": round(float(amount), 1),
                                "et": enemy_type})

    def ai_target_for(self, x, y, local_player):
        """给某只怪挑最近的活人：串上远端玩家，怪物才会真的去追队友。

        只考虑**和房主同一张图**的队友：别的地图的坐标不在这个坐标系里，
        拉进来会让怪物朝一堵墙后面的「幽灵」跑。
        """
        best, best_d = local_player, None
        dx = local_player.x - x
        dy = local_player.y - y
        best_d = dx * dx + dy * dy
        g = self.game
        here = (g.region_mgr.current_id or "") if g is not None else ""
        for pid, n in self.peers.items():
            if n.region and here and n.region != here:
                continue
            if not n.alive or n.hp <= 0:
                continue
            dx = n.x - x
            dy = n.y - y
            d = dx * dx + dy * dy
            if d < best_d:
                best, best_d = _PeerTarget(n.x, n.y, n.hp, pid), d
        return best

    def request_pick(self, uid):
        if self.client is not None and self.in_game:
            return self.client.request_pick(uid)
        return False

    def request_drop(self, item_id, amount=1, x=0.0, y=0.0, uid=0):
        """客机：把「已经在本机生成好的掉落物」通告给房主（过期接口，仅供兼容）。

        正常路径走 `spawn_local_drop()`（本地生成 + 自动通告），这里只是保留
        给旧调用方；掉落物不再是房主权威，房主收到只会做镜像。
        """
        if self.client is not None and self.in_game:
            return self.client.request_drop(item_id, amount, x=x, y=y, uid=uid)
        return False

    def announce_drop(self, drop):
        """房主在本机丢出的掉落物：补上 uid 并立刻广播 `inew`。

        不广播的话客户端要等下一次 WORLD 全量（换区 / 周期校准）才看得见，
        体感就是「东西丢了但队友那边没有」。
        """
        if self.host is None or not self.in_game or drop is None:
            return 0
        g = self.game
        uid = int(getattr(drop, "net_uid", 0) or 0)
        if not uid:
            uid = self._uid
            self._uid += 1
            drop.net_uid = uid
        self.net_items[uid] = drop
        self.host.broadcast_event("inew", uid=uid, iid=drop.item_id,
                                  amt=int(drop.amount),
                                  x=round(drop.x, 1), y=round(drop.y, 1),
                                  reg=(g.region_mgr.current_id or "") if g else "")
        return uid

    def broadcast_own_shot(self, x, y, angle, weapon_id):
        """房主本地开枪也要让客户端看见（枪口焰 + 声音）。"""
        if self.host is None or not self.in_game:
            return
        g = self.game
        self.host.broadcast_event("shot", pid="p1", x=round(x, 1), y=round(y, 1),
                                  a=round(angle, 3), w=weapon_id or "",
                                  reg=(g.region_mgr.current_id or "") if g else "")

    # ---------------------------------------------------------- HUD 数据
    def team_rows(self, game):
        """顶部状态面板 + 边缘箭头的统一数据源。

        每行额外带 `zone`（该玩家所在区域）与 `here`（是否和本端同图）：
        不同图的队友只显示血量/弹药，坐标与追踪箭头一律不用（会指到别的图）。
        """
        my = self.my_pid()
        my_zone = game.region_mgr.current_id or ""
        rows = []
        for r in self.roster_list():
            pid = r.get("pid")
            slot = int(r.get("slot", 1) or 1)
            color = tuple(r.get("color") or self.player_color(slot))
            is_self = (pid == my)
            if is_self:
                w = game.weapon.current_weapon()
                rows.append({"pid": pid, "slot": slot, "name": r.get("name", "你"),
                             "color": color, "is_self": True,
                             "hp": game.player.health,
                             "max_hp": getattr(game.player, "max_health", 100.0),
                             "rad": game.player.contamination,
                             "ammo": w.ammo if w else 0,
                             "reserve": w.reserve if w else 0,
                             "alive": game.player.health > 0,
                             "zone": my_zone, "here": True,
                             "x": game.player.x, "y": game.player.y})
            else:
                n = self.peers.get(pid)
                zone = (n.region if n else "") or my_zone
                rows.append({"pid": pid, "slot": slot, "name": r.get("name", "玩家"),
                             "color": color, "is_self": False,
                             "hp": n.hp if n else 0.0,
                             "max_hp": n.max_hp if n else 100.0,
                             "rad": n.rad if n else 0.0,
                             "ammo": n.ammo if n else 0,
                             "reserve": n.reserve if n else 0,
                             "alive": (n.alive and n.hp > 0) if n else False,
                             "zone": zone, "here": (zone == my_zone),
                             "x": n.x if n else game.player.x,
                             "y": n.y if n else game.player.y})
        return rows

    # ---------------------------------------------------------- 每帧
    def update(self, dt=0.0):
        if self.beacon is not None:
            self.beacon.update()
        if self.browser is not None:
            self.browser.update()
        if self.host is not None:
            self.host.update(dt)
        if self.client is not None:
            self.client.update(dt)

    def shutdown(self):
        self.close_client()
        self.close_room()
        self.close_lobby()
        self.mode = MODE_OFF

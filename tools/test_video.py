"""联机视频演出 & 房间「进入对局」自测（v7.8）。

覆盖：
1. data/video.json 进白名单、三段素材的元数据完整；
2. 素材/解码器缺失时 video_ready=False，且回退到原演出而不是卡黑屏；
3. VideoState：起播、出帧、Esc 跳过、房主 Enter 广播 vskip、成员收到 vskip 立刻关；
4. 联机开局固定走视频（房主从 A/B 里等概率挑一段，START 携带 vid=key，成员跟随）；
5. 护盾破裂：联机才播，单人保持原反馈；
6. 房间界面：对局已开始时出现「进入对局」，点了走中途加入（MJR）。

用法：
    .venv\\Scripts\\python.exe tools/test_video.py
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402
from src.core.states.room import RoomState  # noqa: E402
from src.core.states.video import VideoState  # noqa: E402
from src.systems import video_player as VP  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def video_cfg(g):
    return g.config.get("video.json") or {}


def force_single_player_playable(g):
    """测试里让「联机专属」的片子也能在单机跑，省得为了播一段起两个网络实例。"""
    for meta in (video_cfg(g).get("videos") or {}).values():
        meta["lan_only"] = False
    return True


# ------------------------------------------------------------------ 1 配置
def test_config(g):
    print("[1] 配置与素材")
    cfg = video_cfg(g)
    check("video.json 已进 load_all 白名单", bool(cfg), "配置未加载")
    check("enabled 为真", bool(cfg.get("enabled")), cfg.get("enabled"))
    videos = cfg.get("videos") or {}
    check("三段视频：启动 A / 启动 B / 护盾破裂",
          set(videos) == {"mt_start", "mt_start2", "mt_shutdown"}, list(videos))
    for key, meta in videos.items():
        ok = (meta.get("file") and meta.get("audio") and meta.get("duration")
              and meta.get("size") and len(meta["size"]) == 2)
        check(f"{key} 元数据完整（file/audio/duration/size）", bool(ok), meta)
    pool = list(cfg.get("startup_pool") or [])
    check("联机开场轮换池 = 两段启动视频", pool == ["mt_start", "mt_start2"], pool)
    check("启动动画不再有概率字段（联机必播）",
          all("lan_chance" not in videos[k] for k in pool), pool)
    check("护盾破裂没有概率字段（联机必播）", "lan_chance" not in videos["mt_shutdown"],
          videos["mt_shutdown"].get("lan_chance"))
    check("解码帧率 24", float(cfg.get("fps", 0)) == 24.0, cfg.get("fps"))


def test_assets(g):
    print("[2] 素材可用性判定")
    check("能找到 ffmpeg", bool(VP.find_ffmpeg()), VP.find_ffmpeg())
    check("启动动画 A 素材就位", g.video_ready("mt_start"))
    check("启动动画 B 素材就位", g.video_ready("mt_start2"))
    check("护盾破裂素材就位", g.video_ready("mt_shutdown"))

    old = os.environ.get("WURAN_VIDEO_DIR")
    os.environ["WURAN_VIDEO_DIR"] = os.path.join(ROOT, "shots", "__no_video__")
    try:
        check("素材目录为空时判定为不可用", not g.video_ready("mt_start"))
        ok = g.start_video("mt_start", "intro")
        check("素材缺失时 start_video 拒绝切状态", ok is False, ok)
    finally:
        if old is None:
            os.environ.pop("WURAN_VIDEO_DIR", None)
        else:
            os.environ["WURAN_VIDEO_DIR"] = old


# ------------------------------------------------------------------ 3 状态机
def test_video_state(g):
    print("[3] VideoState：起播 / 出帧 / Esc 跳过")
    force_single_player_playable(g)
    g.start_new_game(tutorial=False)
    g.machine.change(GameState.PLAYING)
    g._intro_after = None

    ok = g.start_video("mt_start", "intro")
    check("切换到 VIDEO 状态", ok and g.machine.current_name == GameState.VIDEO,
          g.machine.current_name)
    st = g.machine.current
    check("播放器已启动", getattr(st, "player", None) is not None)
    check("时长来自配置", abs(st.duration - 105.19) < 0.01, st.duration)

    for _ in range(20):
        g.machine.update(1 / 60)
        time.sleep(0.02)
    surf = pygame.Surface((g.sw, g.sh))
    try:
        st.draw(surf)
        drew = True
    except Exception as e:              # noqa: BLE001
        drew = False
        print("   绘制异常:", e)
    check("绘制不崩且已有画面", drew and st._last_frame is not None)
    check("时间轴在推进", st.t > 0.1, round(st.t, 2))

    g.machine.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    check("Esc 跳过 → 回到 PLAYING", g.machine.current_name == GameState.PLAYING,
          g.machine.current_name)


def test_host_enter_broadcasts(g):
    print("[4] 房主 Enter：广播 vskip 并直接进对局")
    force_single_player_playable(g)
    g.machine.change(GameState.PLAYING)
    sent = []
    real_host = g.lan.host

    class FakeHost:
        def broadcast_event(self, kind, **kw):
            sent.append((kind, kw))

    g.lan.host = FakeHost()
    try:
        g.start_video("mt_start", "intro")
        g.machine.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
        check("Enter 后离开 VIDEO", g.machine.current_name == GameState.PLAYING,
              g.machine.current_name)
        check("广播了 vskip", any(k == "vskip" for k, _ in sent), sent)
        # 直接构造方法验证，避免依赖广播线程
        check("on_net_video_skip 在非视频状态是空操作",
              g.on_net_video_skip() is None)
    finally:
        g.lan.host = real_host


def test_member_skip(g):
    print("[5] 成员收到房主的 vskip：立刻关视频进对局")
    force_single_player_playable(g)
    g.machine.change(GameState.PLAYING)
    g.start_video("mt_start", "intro")
    check("先进入 VIDEO", g.machine.current_name == GameState.VIDEO, g.machine.current_name)
    g.on_net_video_skip()
    check("收到 vskip 后进入 PLAYING", g.machine.current_name == GameState.PLAYING,
          g.machine.current_name)


# ------------------------------------------------------------------ 6 掷骰
def test_roll(g):
    print("[6] 联机开场：固定走视频（A/B 各 50%），成员跟随房主")
    import random as _r
    real_choice = _r.choice
    pools = []

    def spy(seq):
        pools.append(tuple(seq))
        return seq[0]

    try:
        _r.choice = spy
        key = g.lan._pick_video_intro()
        check("有素材时必走视频（不再走原版 INTRO）", bool(key), key)
        check("候选池是两段启动视频（等概率各 50%）",
              bool(pools) and pools[-1] == ("mt_start", "mt_start2"),
              pools[-1] if pools else None)
        _r.choice = lambda seq: seq[-1]
        check("挑到 B 时返回 mt_start2", g.lan._pick_video_intro() == "mt_start2",
              g.lan._pick_video_intro())
    finally:
        _r.choice = real_choice

    real_ready = g.video_ready
    try:
        g.video_ready = lambda key: key == "mt_start2"
        check("A 素材缺失 → 只从 B 里挑", g.lan._pick_video_intro() == "mt_start2")
        g.video_ready = lambda key: False
        check("两段都没素材 → 返回空（调用方回退原 INTRO）",
              g.lan._pick_video_intro() == "")
    finally:
        g.video_ready = real_ready

    real_enabled = g.video_enabled
    try:
        g.video_enabled = lambda: False
        check("视频总开关关掉 → 返回空", g.lan._pick_video_intro() == "")
    finally:
        g.video_enabled = real_enabled

    real_host, real_client = g.lan.host, g.lan.client
    g.lan.host = g.lan.client = None
    try:
        check("无联机时 video_intro_planned 为空", g.lan.video_intro_planned() == "")

        class FakeHost:
            video_intro = "mt_start2"

        g.lan.host = FakeHost()
        check("房主侧读到选中的 key", g.lan.video_intro_planned() == "mt_start2",
              g.lan.video_intro_planned())

        g.lan.host = None

        class FakeClient:
            match = {"vid": "mt_start"}

        g.lan.client = FakeClient()
        check("客户端跟随 START 的 vid", g.lan.video_intro_planned() == "mt_start",
              g.lan.video_intro_planned())
        g.lan.client = type("C", (), {"match": {"vid": 1}})()
        check("老客户端发 1 → 当默认启动动画",
              g.lan.video_intro_planned() == "mt_start", g.lan.video_intro_planned())
        g.lan.client = type("C", (), {"match": {"vid": 0}})()
        check("vid=0 → 不走视频", g.lan.video_intro_planned() == "")
    finally:
        g.lan.host, g.lan.client = real_host, real_client


# ------------------------------------------------------------------ 7 护盾
def test_shield(g):
    print("[7] 护盾破裂：联机才播视频")
    force_single_player_playable(g)
    g.machine.change(GameState.PLAYING)
    was = g.lan.in_game
    g.lan.in_game = False
    try:
        g.on_shield_broken()
        check("单人不播护盾视频", g.machine.current_name == GameState.PLAYING,
              g.machine.current_name)
    finally:
        g.lan.in_game = was

    g.lan.in_game = True
    try:
        g.on_net_shield_break()
        check("联机收到 sbrk → 起播护盾过场",
              g.machine.current_name == GameState.VIDEO, g.machine.current_name)
        st = g.machine.current
        check("播的是护盾那段", st.vkey == "mt_shutdown", st.vkey)
        # v7.20：成员不能自己跳过（剧情进度以房主为准）
        g.machine.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
        check("成员按 Esc 跳不掉（仍在 VIDEO）",
              g.machine.current_name == GameState.VIDEO, g.machine.current_name)
        g.machine.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
        check("成员按 Enter 也跳不掉", g.machine.current_name == GameState.VIDEO,
              g.machine.current_name)
        # 房主广播 vskip → 成员跟着关
        g.on_net_video_skip()
    finally:
        g.lan.in_game = was
    check("护盾过场结束后回到 PLAYING",
          g.machine.current_name in (GameState.PLAYING, GameState.DEAD, GameState.ENDING),
          g.machine.current_name)


# ------------------------------------------------------------------ 8 房间
def test_room_join_button(g):
    print("[8] 房间界面：对局已开始 → 「进入对局」")
    g.machine.change(GameState.ROOM)
    st = g.machine.current
    check("拿到的是 RoomState", isinstance(st, RoomState), type(st))

    view = {"room": "测试房", "players": [{"pid": "p2", "slot": 2, "name": "我",
                                          "ready": False, "host": False}],
            "can_start": False, "is_host": False, "max": 8, "locked": False,
            "my_pid": "p2", "phase": "playing"}
    real_view = g.lan.room_view
    g.lan.room_view = lambda: view
    try:
        r = st._join_rect()
        ready = st._ready_rect()
        check("按钮在准备按钮正上方", r.bottom <= ready.top, (r, ready))
        check("按钮尺寸一致（220×44）", r.w == 220 and r.h == 44, (r.w, r.h))

        surf = pygame.Surface((g.sw, g.sh))
        st.draw(surf)
        check("playing 时绘制不崩", True)

        # 点击「进入对局」：没有 client 时给提示而不是崩
        st._handle_click((r.centerx, r.centery))
        check("无连接时提示而不是崩溃",
              "断开" in st.message or st.message == "", st.message)

        # 有 client：发 MJR 并等 MJ
        sent = []

        class FakeClient:
            mid_join = None
            match = {"phase": "playing", "seconds": 0.0, "total": 0.0,
                     "reason": "", "loaded": 0, "need": 1, "vid": ""}

            def request_midjoin(self):
                sent.append("MJR")
                return True

        g.lan.client = FakeClient()
        g.machine.change(GameState.ROOM)
        st = g.machine.current
        g.lan.room_view = lambda: view
        st._handle_click((r.centerx, r.centery))
        check("点击后发出中途加入请求", sent == ["MJR"], sent)
        check("进入等待状态", st._want_join is True)

        # 房主把 MJ 推下来 → update 里切到加载场景
        class MJClient(FakeClient):
            mid_join = {"reg": "pipe_entrance", "phase": "run", "x": 0, "y": 0, "tz": ""}

        g.lan.client = MJClient()
        g.machine.update(1 / 60)
        check("拿到 MJ 后切到 LOADING", g.machine.current_name == GameState.LOADING,
              g.machine.current_name)
    finally:
        g.lan.room_view = real_view
        g.lan.client = None
        g.machine.change(GameState.PLAYING)


# ------------------------------------------------------------------ 9 真联机
def test_two_peers():
    """两个实例真连：房主 Enter（vskip）必须让成员在下一帧退出视频。"""
    print("[9] 两端联机：房主 Enter → 成员同步关视频")
    import random as _r
    from src.core.game_manager import GameManager as GM
    tcp = int(os.environ.get("WURAN_LAN_PORT", "0") or 0) or _r.randint(57500, 58400)
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)

    h = GM()
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    if disc:
        h.config._data["net.json"]["discovery"]["port"] = disc
    h.lan.nickname_override = "房主"
    force_single_player_playable(h)
    ok, err = h.lan.create_room("视频测试", "")
    if not ok:
        print("  跳过（房间端口被占用）:", err)
        return

    c = GM()
    c.config._data["net.json"]["room"]["port"] = tcp
    c.lan.room_port = tcp
    if disc:
        c.config._data["net.json"]["discovery"]["port"] = disc
    c.lan.nickname_override = "队友"
    force_single_player_playable(c)
    c.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "视频测试"}, "")
    try:
        joined = False
        for _ in range(600):
            h.lan.update(1 / 60)
            c.lan.update(1 / 60)
            if c.lan.client is not None and c.lan.client.is_joined:
                joined = True
                break
            time.sleep(0.002)
        check("两端连上", joined)
        if not joined:
            return

        # 进入对局（这里只关心视频与 vskip，不跑完整加载流程）
        for g in (h, c):
            g.start_new_game(tutorial=False, switch_state=False)
            g.lan.in_game = True
            g.machine.change(GameState.PLAYING)
            g._intro_after = None

        h.start_video_intro()
        c.start_video_intro()
        check("房主进视频", h.machine.current_name == GameState.VIDEO,
              h.machine.current_name)
        check("成员也进视频（跟随房主）", c.machine.current_name == GameState.VIDEO,
              c.machine.current_name)

        h.machine.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
        check("房主 Enter → 自己先进对局",
              h.machine.current_name == GameState.PLAYING, h.machine.current_name)

        for _ in range(300):
            h.lan.update(1 / 60)
            c.lan.update(1 / 60)
            c.machine.update(1 / 60)
            if c.machine.current_name == GameState.PLAYING:
                break
            time.sleep(0.003)
        check("成员收到 vskip → 自动关视频进对局",
              c.machine.current_name == GameState.PLAYING, c.machine.current_name)
    finally:
        try:
            c.lan.close_client()
        except Exception:
            pass
        try:
            h.lan.close_room()
        except Exception:
            pass
        try:
            c.lan.shutdown()
            h.lan.shutdown()
        except Exception:
            pass


# ------------------------------------------------------------------ 主流程
def main():
    pygame.init()
    pygame.display.set_mode((1280, 720))
    g = GameManager()
    try:
        test_config(g)
        test_assets(g)
        test_video_state(g)
        test_host_enter_broadcasts(g)
        test_member_skip(g)
        test_roll(g)
        test_shield(g)
        test_room_join_button(g)
        test_two_peers()
    finally:
        try:
            g.lan.shutdown()
        except Exception:
            pass
        pygame.quit()

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  失败:", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

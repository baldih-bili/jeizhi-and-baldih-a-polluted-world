"""第四阶段自测：双开两个「完整游戏实例」，跑真实的对局内同步链路。

和 test_lan_match.py 的区别：
- 那个测的是**协议层**（房主/客户端对象），不加载游戏世界；
- 这个拉起两个 `GameManager`，各自加载 `turbine_hall`，真的走路、真的开枪、
  真的掉血，然后检查**另一端的画面数据**对不对。

用法（换端口，别和正在运行的游戏抢 50021/50020）：
    WURAN_LAN_PORT=51521 WURAN_LAN_DISC_PORT=51520 \
        .venv\\Scripts\\python.exe tools\\test_lan_sync.py

覆盖：
    1. 双方进图后互相看到对方（远端玩家实体 + 名单）
    2. 客户端移动 → 房主端坐标跟随，且**逐帧不瞬移**
    3. 客户端开枪 → 房主裁定伤害 → 客户端怪物血量同步下降
    4. 客户端不跑 AI（怪物位置只能由快照改变）
    5. 顶部面板数据齐全（HP/RAD/AMMO/昵称/颜色）
    6. 房主开枪事件广播到客户端
    7. 客户端掉线 → 房主侧移除远端玩家
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402

PASS, FAIL = [], []
DT = 1.0 / 60.0
REGION = "turbine_hall"


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def wire_ports(g, tcp):
    g.config._data.setdefault("net.json", {}).setdefault("room", {})["port"] = tcp
    g.lan.room_port = tcp


def pump_net(games, seconds):
    """只推网络（世界还没加载时用，避免 update_world 摸到未初始化的场景）。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for g in games:
            g.lan.update(DT)
        time.sleep(0.004)


def pump(games, seconds):
    """同时推进多个游戏实例：世界更新 + 网络收包。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for g in games:
            g.update_world(DT)
        for g in games:
            g.lan.update(DT)
        time.sleep(0.002)


def pump_frames(games, seconds):
    """按真实主循环顺序推进：状态机 → 世界 → 网络。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for g in games:
            g.time += DT
            if g.machine.update_world:
                g.update_world(DT)
            g.machine.update(DT)
        for g in games:
            g.lan.update(DT)
        time.sleep(0.002)


def pump_until(games, cond, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for g in games:
            g.time += DT
            if g.machine.update_world:
                g.update_world(DT)
            g.machine.update(DT)
        for g in games:
            g.lan.update(DT)
        if cond():
            return True
        time.sleep(0.002)
    return False


def wait_join(games, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for g in games:
            g.lan.update(DT)
        if all((g.lan.client is None or g.lan.client.is_joined) for g in games):
            return True
        time.sleep(0.01)
    return False


def case_full_flow(tcp):
    """走真实 UI 流程：房间 → 加载 → 倒计时 → 进图（不跳过任何状态）。"""
    print("[A] 全流程：房间准备 → 加载 → 倒计时 → 进图")
    host = GameManager()
    cli = GameManager()
    wire_ports(host, tcp + 10)
    # 这个用例验的是「房间 → 加载 → 倒计时 → 进图」的流程，不测过场视频。
    # 开场视频有 80% 概率触发且会把世界冻满 1:45，留着必然拖死下面 14s 的等待。
    for g in (host, cli):
        g.config._data["video.json"]["enabled"] = False
    host.config._data["net.json"]["net"]["countdown"] = 1.0
    host.lan.nickname_override = "房主甲"
    cli.lan.nickname_override = "玩家乙"

    ok, err = host.lan.create_room("全流程", "")
    check("房主开房", ok, err)
    cli.lan.join_room({"ip": "127.0.0.1", "port": tcp + 10, "name": "全流程"}, "")
    check("客户端加入", wait_join([host, cli]), cli.lan.client.message)

    from src.core.game_state import GameState
    host.machine.change(GameState.ROOM)
    cli.machine.change(GameState.ROOM)
    pump_frames([host, cli], 0.3)
    host.lan.host.set_self_ready(True)
    cli.lan.client.set_ready(True)
    pump_frames([host, cli], 0.4)
    check("全员准备可开局", host.lan.host.can_start())

    check("房主点开始", host.lan.start_match())
    ok = pump_until([host, cli],
                    lambda: (host.machine.current_name == GameState.PLAYING
                             and cli.machine.current_name == GameState.PLAYING),
                    14.0)
    check("两端都从加载场景进入了游戏", ok,
          f"{host.machine.current_name} / {cli.machine.current_name}")
    check("房主进入对局态", host.lan.in_game)
    check("客户端进入对局态", cli.lan.in_game)
    check("房主看得到队友", len(host.remote_players) == 1, len(host.remote_players))
    check("客户端看得到房主", len(cli.remote_players) == 1, len(cli.remote_players))
    check("对局相位为 playing",
          host.lan.match_view().get("phase") == "playing",
          host.lan.match_view().get("phase"))

    host.lan.shutdown()
    cli.lan.shutdown()
    return host, cli


def main():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "51521"))
    case_full_flow(tcp)

    print("[0] 搭建：两个完整游戏实例 + 一个房间")
    host = GameManager()
    cli = GameManager()
    wire_ports(host, tcp)
    wire_ports(cli, 0)

    host.lan.nickname_override = "房主甲"
    cli.lan.nickname_override = "玩家乙"
    ok, err = host.lan.create_room("同步测试", "")
    check("房主开房", ok, err)

    cli.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "同步测试"}, "")
    check("客户端连上房主", wait_join([host, cli]), cli.lan.client.message)
    pump_net([host, cli], 0.4)

    # 两端各自进图（跳过 UI，直接进同一区域）
    host.start_new_game(tutorial=False, switch_state=False)
    cli.start_new_game(tutorial=False, switch_state=False)
    host._load_region(REGION)
    cli._load_region(REGION)
    # 同步测试不测平衡：给足血量，免得怪物把测试打穿导致死亡流程干扰断言
    for g in (host, cli):
        g.player.max_health = 100000.0
        g.player.health = 100000.0
        g.reactor.active = False
    host.player.x, host.player.y = 240.0, 240.0
    cli.player.x, cli.player.y = 300.0, 240.0
    host.lan.enter_match()
    cli.lan.enter_match()
    pump([host, cli], 0.8)

    # ---------------------------------------------------------------- 1
    print("[1] 互相可见")
    check("房主端有 1 个远端玩家", len(host.remote_players) == 1, len(host.remote_players))
    check("客户端有 1 个远端玩家", len(cli.remote_players) == 1, len(cli.remote_players))
    check("房主端远端玩家带昵称",
          host.remote_players and host.remote_players[0].name == "玩家乙",
          host.remote_players[0].name if host.remote_players else "None")
    check("客户端远端玩家带昵称",
          cli.remote_players and cli.remote_players[0].name == "房主甲",
          cli.remote_players[0].name if cli.remote_players else "None")
    check("远端玩家有专属颜色",
          tuple(host.remote_players[0].color) == (78, 138, 232),
          host.remote_players[0].color if host.remote_players else None)

    # ---------------------------------------------------------------- 2
    print("[2] 移动同步 + 插值不瞬移")
    start_x = cli.player.x
    max_step = 0.0
    prev = host.lan.peers["p2"].x if "p2" in host.lan.peers else start_x
    for _ in range(45):
        cli.player.x = min(start_x + 180.0, cli.player.x + 4.0)
        cli.update_world(DT)
        host.update_world(DT)
        cli.lan.update(DT)
        host.lan.update(DT)
        cur = host.lan.peers["p2"].x
        max_step = max(max_step, abs(cur - prev))
        prev = cur
        time.sleep(0.004)
    pump([host, cli], 0.6)
    d = abs(host.lan.peers["p2"].x - cli.player.x)
    check("房主端坐标跟随客户端", d < 40.0, f"误差 {d:.1f}px")
    check("没有瞬移（单帧位移 < 120px）", max_step < 120.0, f"最大 {max_step:.1f}px")

    # ---------------------------------------------------------------- 2b
    print("[2b] 多玩家独立视角：两台摄像机各跟各的")
    host.player.x, host.player.y = 860.0, 700.0
    cli.player.x, cli.player.y = 1180.0, 940.0
    host.camera.snap(host.player.x, host.player.y)
    cli.camera.snap(cli.player.x, cli.player.y)
    pump([host, cli], 0.5)
    check("房主摄像机锁在自己身上",
          abs(host.camera.x - host.player.x) < 30 and abs(host.camera.y - host.player.y) < 30,
          f"cam={host.camera.x:.0f},{host.camera.y:.0f} 人={host.player.x:.0f},{host.player.y:.0f}")
    check("客户端摄像机锁在自己身上",
          abs(cli.camera.x - cli.player.x) < 30 and abs(cli.camera.y - cli.player.y) < 30,
          f"cam={cli.camera.x:.0f},{cli.camera.y:.0f} 人={cli.player.x:.0f},{cli.player.y:.0f}")
    check("两台摄像机不重合（各自看到不同画面）",
          abs(host.camera.x - cli.camera.x) > 200,
          abs(host.camera.x - cli.camera.x))
    check("缩放已生效（视口小于窗口）",
          host.camera.vw < host.sw * 0.8, (host.camera.vw, host.sw))

    # ---------------------------------------------------------------- 3
    print("[3] 客户端开枪 → 房主裁定 → 客户端看到掉血")
    enemies = [e for e in host.enemies if not e.dead]
    check("房主当前区域有怪", len(enemies) > 0, len(enemies))
    if enemies:
        e = enemies[0]
        cli.player.x = e.x - 140.0
        cli.player.y = e.y
        cli.player.aim_angle = 0.0
        before_host = e.health
        nid = getattr(e, "net_id", 0)
        w = cli.weapon.current_weapon()
        cli.lan.client.send_shot(cli.player.x, cli.player.y, 0.0, getattr(w, "id", ""))
        pump([host, cli], 1.0)
        check("房主端怪物掉血", e.health < before_host,
              f"{before_host} → {e.health}")
        view = cli.lan.net_enemies.get(nid)
        check("客户端建立了该怪的视图", view is not None, nid)
        if view is not None:
            check("客户端怪物血量同步下降", view.health <= e.health + 0.5,
                  f"客户端 {view.health} / 房主 {e.health}")

    # ---------------------------------------------------------------- 4
    print("[4] 客户端不跑怪物 AI")
    if cli.enemies:
        ce = cli.enemies[0]
        ce.net_target = (ce.x, ce.y)      # 先把未走完的插值目标收到脚下
        frozen = (ce.x, ce.y)
        cli.lan.client.snapshot = None
        for _ in range(30):
            cli.update_world(DT)
            time.sleep(0.002)
        moved = abs(ce.x - frozen[0]) + abs(ce.y - frozen[1])
        check("无快照时客户端怪物原地不动", moved < 1.0, f"位移 {moved:.1f}px")

    # ---------------------------------------------------------------- 5
    print("[5] 顶部状态面板数据")
    rows = host.lan.team_rows(host)
    check("房主端面板 2 行", len(rows) == 2, len(rows))
    if len(rows) == 2:
        me = [r for r in rows if r["is_self"]]
        other = [r for r in rows if not r["is_self"]]
        check("自己那一行有标记", len(me) == 1)
        check("队友行有昵称/颜色/HP/RAD/AMMO",
              other and other[0]["name"] and other[0]["color"]
              and "hp" in other[0] and "rad" in other[0] and "ammo" in other[0])

    # ---------------------------------------------------------------- 6
    print("[6] 房主开枪事件广播")
    cli.lan.client.events.clear()
    host.lan.broadcast_own_shot(host.player.x, host.player.y, 0.5, "storm")
    pump_net([host, cli], 0.4)   # 只推网络：让事件留在队列里被检查
    shots = [ev for ev in cli.lan.client.events if ev.get("k") == "shot"]
    check("客户端收到房主开火事件", len(shots) >= 1, len(cli.lan.client.events))

    # ---------------------------------------------------------------- 7
    print("[7] 换区同步：房主进入第二张图，客户端跟随且相机边界跟着换")
    w_before = cli.camera.bounds
    host._transition_to_region("coolant_channel", "forward")
    pump([host, cli], 2.2)
    check("两端区域一致", cli.region_mgr.current_id == host.region_mgr.current_id
          == "coolant_channel",
          (host.region_mgr.current_id, cli.region_mgr.current_id))
    check("客户端相机边界换成新地图",
          (round(cli.camera.bounds[0]), round(cli.camera.bounds[1])) ==
          (host.scene.world_width, host.scene.world_height),
          (cli.camera.bounds, host.scene.world_width, host.scene.world_height))
    check("边界确实变了（不是上一张图的）", cli.camera.bounds != w_before,
          (w_before, cli.camera.bounds))
    worst = 0.0
    for i in range(21):
        cli.player.x = cli.camera.bounds[0] * i / 20.0
        for _ in range(18):
            cli.camera.update(cli.player.x, cli.player.y, 1 / 60.0)
        sx, sy = cli.camera.world_to_screen(cli.player.x, cli.player.y)
        worst = max(worst, abs(sx - cli.sw / 2.0), abs(sy - cli.sh / 2.0))
    check("换图后走遍全图摄像机都跟得住（偏差 < 210px）", worst < 210.0, round(worst))

    # ---------------------------------------------------------------- 8
    print("[8] 客户端掉线清理")
    cli.lan.close_client()
    pump([host, cli], 1.2)
    check("房主端远端玩家被移除", len(host.remote_players) == 0, len(host.remote_players))
    check("房主端 peers 清空", len(host.lan.peers) == 0, list(host.lan.peers.keys()))

    host.lan.shutdown()
    cli.lan.shutdown()
    pygame.quit()

    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项 / 失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

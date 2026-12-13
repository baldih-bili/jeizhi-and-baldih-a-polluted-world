"""第五阶段联机自测：集结区 PvP / 难度换图 / 旁观 / 机关同步 / 不暂停菜单。

和 `test_lan_match.py`（房间与加载流程）、`test_lan_sync.py`（对局同步）
互补：这里只测「准备阶段与推图规则」，两个完整 GameManager 真开 socket。

用法：
    .venv\\Scripts\\python.exe tools\\test_lan_match2.py
    WURAN_LAN_PORT=58xxx WURAN_LAN_DISC_PORT=58xxx ...   # 换端口，避开正在跑的游戏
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
from src.entities.enemy import Enemy  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def pump(games, frames, dt=1 / 60):
    """按**帧**推进（不是按墙钟）：模拟时间可预期，复活/倒计时才好断言。"""
    for _ in range(frames):
        for g in games:
            g.update_world(dt)
        for g in games:
            g.lan.update(dt)
        time.sleep(0.0015)


def make_pair(tcp_port):
    host, cli = GameManager(), GameManager()
    for g in (host, cli):
        g.config._data["net.json"]["room"]["port"] = tcp_port
        g.lan.room_port = tcp_port
    host.lan.nickname_override = "房主"
    cli.lan.nickname_override = "队友"
    ok, err = host.lan.create_room("第五阶段", "")
    if not ok:
        raise RuntimeError(err)
    cli.lan.join_room({"ip": "127.0.0.1", "port": tcp_port, "name": "第五阶段"}, "")
    for _ in range(400):
        host.lan.update(1 / 60)
        cli.lan.update(1 / 60)
        if cli.lan.client.is_joined:
            break
        time.sleep(0.01)
    for g in (host, cli):
        g.start_new_game(tutorial=False, switch_state=False,
                         warmup_region=g.lan.warmup_region)
        g.machine.change(GameState.PLAYING)
    host.lan.enter_match()
    cli.lan.enter_match()
    return host, cli


def dummy(g, x, y, hp=100000.0, radius=13):
    data = {"id": "dummy", "name": "靶", "type": "animal", "color": [190, 60, 60],
            "health": hp, "speed": 0.0, "chase_speed": 0.0, "damage": 0,
            "radius": radius, "detect_range": 0, "attack_range": 0,
            "attack_cooldown": 99.0}
    e = Enemy(data, x, y, g.assets)
    e.state = "idle"
    return e


def main():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58521"))
    print("[0] 搭建：两个完整实例，进入集结区")
    host, cli = make_pair(tcp)
    check("客户端连上房主", cli.lan.client.is_joined, cli.lan.client.message)
    pump([host, cli], 30)
    check("两端都进了集结区",
          host.region_mgr.current_id == cli.region_mgr.current_id == "arena",
          (host.region_mgr.current_id, cli.region_mgr.current_id))
    check("阶段是 warmup", host.lan.run_phase == cli.lan.run_phase == "warmup",
          (host.lan.run_phase, cli.lan.run_phase))
    check("集结区没有门", len(host.region_mgr.current.get("doors", [])) == 0,
          host.region_mgr.current.get("doors"))
    check("集结区没有敌人", len(host.enemies) == 0, len(host.enemies))
    check("集结区没有机关", len(host.puzzles.puzzles) == 0, len(host.puzzles.puzzles))
    check("集结区没有辐射源", len(host.scene.source_surfaces) == 0
          or len(host.radiation.sources) == 0, len(host.radiation.sources))
    cx = host.scene.world_width / 2
    cy = host.scene.world_height / 2
    check("出生点在地图正中", abs(host.player.x - cx) < 40 and abs(host.player.y - cy) < 40,
          (round(host.player.x), round(host.player.y), cx, cy))
    check("反应堆危机还没开始（准备阶段不计时）", not host.reactor.active)

    # ---------------------------------------------------------------- 1
    print("[1] 集结区 PvP：房主开枪打客户端")
    cli.player.x = host.player.x + 120.0
    cli.player.y = host.player.y
    pump([host, cli], 20)
    peer = host.lan.peers.get("p2")
    check("房主看到队友在右边 120px", peer is not None
          and abs(peer.x - cli.player.x) < 30, getattr(peer, "x", None))
    hp0 = cli.player.health
    host.player.aim_angle = 0.0
    host.weapon.current = 1          # 风暴步枪
    host.weapon.cooldown = 0.0
    host.weapon.bloom = 0.0
    host.weapon.try_fire(0.0)
    for _ in range(20):
        host.weapon.update(1 / 60)
        host._resolve_bullet_hits()
        host.lan.update(1 / 60)
        cli.lan.update(1 / 60)
        cli.update_world(1 / 60)
        time.sleep(0.003)
    check("客户端被队友打掉血", cli.player.health < hp0 - 1.0,
          f"{hp0} → {cli.player.health}")
    check("集结区不累积污染（PvP 也不会）", cli.player.contamination < 0.01,
          cli.player.contamination)

    # ---------------------------------------------------------------- 2
    print("[2] 集结区 PvP：客户端开枪打房主（走房主裁定）")
    hp1 = host.player.health
    cli.player.aim_angle = 3.14159       # 朝左打房主
    cli.weapon.current = 1
    cli.weapon.cooldown = 0.0
    cli.weapon.bloom = 0.0
    cli_weapon = cli.weapon.current_weapon()
    cli.lan.client.send_shot(cli.player.x, cli.player.y, 3.14159, cli_weapon.id)
    pump([host], 40)
    check("房主被队友打掉血", host.player.health < hp1 - 1.0,
          f"{hp1} → {host.player.health}")

    # ---------------------------------------------------------------- 3
    print("[3] 阵亡 → 集结区正中复活（3 秒）")
    delay = cli.lan.respawn_delay
    cli.player.health = 1.0
    cli.damage_player(999.0, pvp=True)
    check("血量归零但不进结算界面", cli.player.health <= 0
          and cli.machine.current_name == GameState.PLAYING, cli.machine.current_name)
    pump([cli], 20)
    check("开始倒地倒计时", 0 < cli.downed_timer < delay, round(cli.downed_timer, 2))
    pump([cli], int(delay * 60) + 30)
    check("复活后满血", cli.player.health >= cli.player.max_health - 0.01,
          cli.player.health)
    check("复活位置在地图正中",
          abs(cli.player.x - cx) < 40 and abs(cli.player.y - cy) < 40,
          (round(cli.player.x), round(cli.player.y)))
    check("复活后短暂无敌", cli.pvp_invuln > 0, round(cli.pvp_invuln, 2))
    hp2 = cli.player.health
    cli.damage_player(50.0, pvp=True)
    check("无敌期间不吃 PvP 伤害", abs(cli.player.health - hp2) < 0.01, cli.player.health)

    # ---------------------------------------------------------------- 4
    print("[4] 房主 Enter → 全队进入实战首关")
    ok = host.lan.begin_real_match()
    check("房主开始对局返回 True", ok)
    pump([host, cli], 60)
    check("两端都到管道入口",
          host.region_mgr.current_id == cli.region_mgr.current_id == "pipe_entrance",
          (host.region_mgr.current_id, cli.region_mgr.current_id))
    check("两端阶段都变成 run", host.lan.run_phase == cli.lan.run_phase == "run")
    check("反应堆危机开始计时", host.reactor.active)

    # ---------------------------------------------------------------- 5
    print("[5] 简单难度：任意一人到出口 → 全队前进")
    check("默认难度是简单", host.lan.difficulty == "easy", host.lan.difficulty)
    check("简单难度只需 1 人", host.lan.need_count() == 1, host.lan.need_count())
    cli.lan.request_advance()
    pump([host, cli], 60)
    check("客户端一个人到达就全队前进",
          host.region_mgr.current_id == cli.region_mgr.current_id == "coolant_channel",
          (host.region_mgr.current_id, cli.region_mgr.current_id))
    check("没留下旁观状态", not cli.lan.spectating)

    # ---------------------------------------------------------------- 6
    print("[6] 困难难度：先到的人旁观，全员到齐才前进")
    host.lan.set_difficulty("hard")
    pump([host, cli], 20)
    check("难度已广播给客户端", cli.lan.difficulty == "hard", cli.lan.difficulty)
    check("困难难度要全员", host.lan.need_count() == 2, host.lan.need_count())
    cli.lan.request_advance()
    pump([host, cli], 40)
    check("只有客户端到达时不前进",
          cli.region_mgr.current_id == host.region_mgr.current_id == "coolant_channel")
    check("先到的客户端进入旁观", cli.lan.spectating)
    check("房主端记录了到达人数", len(host.lan.arrived) == 1, host.lan.arrived)
    # 旁观时本地输入被冻结
    p0 = (cli.player.x, cli.player.y)
    pygame.event.clear()
    cli.handle_events()
    pump([cli], 20)
    check("旁观者不能移动", (cli.player.x, cli.player.y) == p0,
          (cli.player.x, cli.player.y))
    host.lan.request_advance()
    pump([host, cli], 60)
    check("全员到齐后一起前进",
          host.region_mgr.current_id == cli.region_mgr.current_id
          == "abandoned_quarters",
          (host.region_mgr.current_id, cli.region_mgr.current_id))
    check("前进后旁观状态清除", not cli.lan.spectating)

    # ---------------------------------------------------------------- 7
    print("[7] 机关同步：客户端解谜，房主端也要解锁")
    check("废弃生活区有机关", len(cli.puzzles.puzzles) >= 1, len(cli.puzzles.puzzles))
    check("机关未解时出口锁闭", host.exit_locked())
    pz = cli.puzzles.puzzles[0]
    # 占用：客户端一开界面，房主就看到「XX 正在操作」
    cli.lan.puzzle_busy_set(pz.id, True)
    pump([host, cli], 20)
    check("房主端看到机关被占用", host.lan.puzzle_busy.get(pz.id) == cli.lan.my_pid(),
          host.lan.puzzle_busy)
    blocker = host.lan.puzzle_blocker(pz.id)
    check("房主端能拿到占用者昵称", blocker == "队友", blocker)
    # 房主此时不应该能打开这个机关
    host.player.x, host.player.y = pz.x, pz.y
    host.machine.change(GameState.PLAYING)
    targets = host._interact_targets()
    locked = [t for t in targets if t["kind"] == "puzzle_locked"]
    check("被占用的机关在交互列表里标成 locked", len(locked) == 1, len(targets))
    check("占用提示带操作者昵称", "队友" in (locked[0]["prompt"] if locked else ""),
          locked[0]["prompt"] if locked else "")
    # 客户端解开
    cli.puzzles.solve_success(pz, cli)
    pump([host, cli], 40)
    check("房主端机关也变成已解",
          any(p.id == pz.id and p.solved for p in host.puzzles.puzzles),
          [(p.id, p.solved) for p in host.puzzles.puzzles])
    check("房主端出口解锁", not host.exit_locked())
    check("解谜后占用被清空", host.lan.puzzle_busy.get(pz.id) is None,
          host.lan.puzzle_busy)
    check("客户端解谜状态也保留", any(p.id == pz.id and p.solved
                                       for p in cli.puzzles.puzzles))

    # ---------------------------------------------------------------- 8
    print("[8] 对局菜单：不暂停世界，只冻结本地输入")
    host.enemies = [dummy(host, host.player.x + 300, host.player.y)]
    host.player.x, host.player.y = 400.0, 400.0
    host.camera.snap(host.player.x, host.player.y)
    host.machine.change(GameState.MATCH_MENU)
    check("菜单打开时世界仍在更新", host.machine.update_world)
    check("菜单标记已置位", host.match_menu_open)
    p0 = (host.player.x, host.player.y)
    ex0 = host.enemies[0].x
    for _ in range(30):
        host.update_world(1 / 60)
    check("世界继续（敌人仍在动）", abs(host.enemies[0].x - ex0) > 0.01 or
          host.enemies[0].state != "idle", host.enemies[0].x)
    check("本地玩家被冻结", (host.player.x, host.player.y) == p0)
    host.machine.change(GameState.PLAYING)
    check("退出菜单后恢复", not host.match_menu_open)

    # ---------------------------------------------------------------- 9
    print("[9] 房间设置：只有房主能改")
    before = host.lan.difficulty
    changed = host.lan.cycle_difficulty(1)
    check("房主能切换难度", changed and host.lan.difficulty != before,
          (before, host.lan.difficulty))
    pump([host, cli], 30)
    check("客户端同步到新难度", cli.lan.difficulty == host.lan.difficulty,
          (cli.lan.difficulty, host.lan.difficulty))
    check("客户端不能改难度", cli.lan.set_difficulty("hard") is False)

    print("[10] 难度 → 需要人数（房主端计算，直接验公式）")
    host.lan.set_difficulty("easy")
    check("简单：3 人也只要 1 人", host.lan.need_count(3) == 1, host.lan.need_count(3))
    host.lan.set_difficulty("normal")
    check("普通：3 人要 2 人", host.lan.need_count(3) == 2, host.lan.need_count(3))
    check("普通：4 人要 2 人", host.lan.need_count(4) == 2, host.lan.need_count(4))
    check("普通：2 人要 1 人", host.lan.need_count(2) == 1, host.lan.need_count(2))
    host.lan.set_difficulty("hard")
    check("困难：3 人要 3 人", host.lan.need_count(3) == 3, host.lan.need_count(3))
    check("困难：4 人要 4 人", host.lan.need_count(4) == 4, host.lan.need_count(4))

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

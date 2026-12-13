"""第六阶段联机自测：阵亡处理策略 / 中途加入 / 覆盖式界面不暂停世界。

和另外三个联机自测互补：
- `test_lan_match.py`  房间与加载流程（第三阶段）
- `test_lan_sync.py`   对局内同步（第四阶段）
- `test_lan_match2.py` 集结区 PvP / 难度换图 / 机关同步（第五阶段）

这里测的是「房间设置里的第二个开关」和「对局开打后还能不能补人」。

用法：
    .venv\\Scripts\\python.exe tools\\test_lan_join.py
    WURAN_LAN_PORT=59xxx WURAN_LAN_DISC_PORT=59xxx ...   # 换端口，避开正在跑的游戏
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

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def frame(games, n, dt=1 / 60):
    """按**帧**推进，顺序与主循环一致：世界 → 状态 → 网络。

    必须走 `machine.update_world` 这个属性（而不是直接看状态的 update_world），
    因为联机下覆盖式界面也要求世界继续跑，判断逻辑就在那个属性里。
    """
    for _ in range(n):
        for g in games:
            if g.machine.update_world:
                g.time += dt
                g.update_world(dt)
        for g in games:
            g.machine.update(dt)
            g.lan.update(dt)
        time.sleep(0.0015)


def make_host(tcp):
    h = GameManager()
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        # 必须赶在 create_room 之前改：LanBeacon 在开房时就绑好端口了
        h.config._data["net.json"]["discovery"]["port"] = disc
    h.lan.nickname_override = "房主"
    ok, err = h.lan.create_room("第六阶段", "")
    if not ok:
        raise RuntimeError(err)
    return h


def join(host, g, tcp, name="队友", wait=400):
    g.config._data["net.json"]["room"]["port"] = tcp
    g.lan.room_port = tcp
    g.lan.nickname_override = name
    g.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "第六阶段"}, "")
    for _ in range(wait):
        host.lan.update(1 / 60)
        g.lan.update(1 / 60)
        if g.lan.client.is_joined:
            break
        time.sleep(0.01)
    return g.lan.client.is_joined


def enter_arena(g):
    g.start_new_game(tutorial=False, switch_state=False,
                     warmup_region=g.lan.warmup_region)
    g.machine.change(GameState.PLAYING)
    g.lan.enter_match()


def region_entry(g):
    x, y = g.region_mgr.entry_pixel("left")
    return float(x), float(y)


def main():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58721"))
    print("[0] 搭建：房主 + 队友，进集结区后开打")
    host = make_host(tcp)
    cli = GameManager()
    check("客户端连上房主", join(host, cli, tcp, "队友"))
    for g in (host, cli):
        enter_arena(g)
    frame([host, cli], 30)
    check("两端都在集结区", host.lan.is_warmup() and cli.lan.is_warmup())
    check("房主开始对局", host.lan.begin_real_match())
    frame([host, cli], 40)
    check("两端进入实战首关且阶段=run",
          host.region_mgr.current_id == cli.region_mgr.current_id
          and host.lan.run_phase == cli.lan.run_phase == "run",
          (host.region_mgr.current_id, cli.region_mgr.current_id))

    # ---------------------------------------------------------------- 1
    print("[1] 房间设置：阵亡处理项（只有房主能改，改完广播）")
    check("默认阵亡策略是「本图出生点复活」",
          host.lan.death_policy == "respawn", host.lan.death_policy)
    check("客户端改不动房间设置", cli.lan.set_death_policy("next_region") is False)
    check("房主可以改", host.lan.set_death_policy("next_region"))
    frame([host, cli], 20)
    check("策略已广播给客户端", cli.lan.death_policy == "next_region",
          cli.lan.death_policy)
    check("标签可读", cli.lan.death_policy_label() == "下一张地图复活",
          cli.lan.death_policy_label())
    check("循环切换回到另一个策略", host.lan.cycle_death_policy(1))
    host.lan.set_death_policy("next_region")      # 循环会切走，这里明确回到 A 策略
    frame([host, cli], 20)
    check("已切回「下一张地图复活」",
          host.lan.death_policy == cli.lan.death_policy == "next_region",
          (host.lan.death_policy, cli.lan.death_policy))

    # ---------------------------------------------------------------- 2
    print("[2] 策略 A：下一张地图复活 —— 阵亡后原地等，换图才归队")
    first_region = cli.region_mgr.current_id
    nxt = host.region_mgr.next_region_id()
    cli.player.health = 1.0
    cli.damage_player(999.0)
    frame([host, cli], 5)
    check("正式阶段阵亡不进结算界面",
          cli.machine.current_name == GameState.PLAYING, cli.machine.current_name)
    check("标记为等待复活", cli.lan_downed)
    check("血量归零", cli.player.health <= 0.0, cli.player.health)
    frame([host, cli], 300)          # 5 秒：远超 respawn_delay，仍不该自己起来
    check("「下一张地图」策略下不会自行复活", cli.lan_downed and cli.player.health <= 0.0,
          (cli.lan_downed, cli.player.health))
    check("区域没变", cli.region_mgr.current_id == first_region)
    host.lan.request_advance()       # 简单难度：一个人到出口就全队前进
    frame([host, cli], 40)
    check("全队换到了下一张图",
          host.region_mgr.current_id == cli.region_mgr.current_id == nxt,
          (host.region_mgr.current_id, cli.region_mgr.current_id))
    check("换图后归队（不再是等待状态）", not cli.lan_downed)
    check("归队时满血", cli.player.health >= cli.player.max_health - 0.01,
          cli.player.health)
    ex, ey = region_entry(cli)
    check("归队位置=新区域出生点", abs(cli.player.x - ex) < 40
          and abs(cli.player.y - ey) < 40, (round(cli.player.x), round(cli.player.y)))

    # ---------------------------------------------------------------- 3
    print("[3] 策略 B：本图出生点复活 —— 计时到就地满血")
    check("房主切回「本图出生点复活」", host.lan.set_death_policy("respawn"))
    frame([host, cli], 20)
    check("客户端同步到策略", cli.lan.death_policy == "respawn", cli.lan.death_policy)
    here = cli.region_mgr.current_id
    cli.player.health = 1.0
    cli.player.x += 160.0
    cli.damage_player(999.0)
    frame([host, cli], 5)
    check("阵亡后开始倒计时", cli.lan_downed and cli.downed_timer > 0.0,
          round(cli.downed_timer, 2))
    delay = cli.lan.respawn_delay
    frame([host, cli], int(delay * 60) + 30)
    check("计时结束自动复活", not cli.lan_downed and cli.player.health > 0.0,
          (cli.lan_downed, cli.player.health))
    check("复活后满血", cli.player.health >= cli.player.max_health - 0.01,
          cli.player.health)
    check("复活在同一张图", cli.region_mgr.current_id == here, cli.region_mgr.current_id)
    ex, ey = region_entry(cli)
    check("复活在本图出生点", abs(cli.player.x - ex) < 40
          and abs(cli.player.y - ey) < 40, (round(cli.player.x), round(cli.player.y)))

    # ---------------------------------------------------------------- 4
    print("[4] 覆盖式界面不暂停世界（联机）")
    cli.machine.change(GameState.INVENTORY)
    check("联机里背包界面仍然推进世界", cli.machine.update_world)
    t0 = cli.reactor.temperature
    p0 = (cli.player.x, cli.player.y)
    frame([host, cli], 60)
    check("世界时间在走（反应堆继续升温）", cli.reactor.temperature > t0 + 0.5,
          (round(t0, 1), round(cli.reactor.temperature, 1)))
    check("本地输入被冻结（人不会自己走）",
          abs(cli.player.x - p0[0]) < 0.01 and abs(cli.player.y - p0[1]) < 0.01,
          (p0, (cli.player.x, cli.player.y)))
    check("联机底衬被压低（看得见世界）", cli.overlay_alpha(238) <= 140,
          cli.overlay_alpha(238))
    hp0 = cli.player.health
    cli.damage_player(7.0)
    check("界面内受击会点亮红框计时", cli.hurt_flash > 0.0, cli.hurt_flash)
    frame([cli], 90)
    check("红框计时会自动衰减", cli.hurt_flash <= 0.0, cli.hurt_flash)
    check("伤害确实进了血条", cli.player.health < hp0, (hp0, cli.player.health))
    cli.machine.change(GameState.PLAYING)

    # 反应堆面板打开时不能双倍升温：联机下世界已由主循环统一推进，
    # 面板自己的 update 不能再推一次（单机时它还负责推进，别两头都不管）
    t_a = cli.reactor.temperature
    frame([host, cli], 60)
    d_base = cli.reactor.temperature - t_a
    if cli.reactor.active and abs(d_base) > 0.5:
        pz = cli.machine.states[GameState.PUZZLE]
        cli.machine.change(GameState.PUZZLE)
        pz.reactor_mode = True
        t_b = cli.reactor.temperature
        frame([host, cli], 60)
        d_panel = cli.reactor.temperature - t_b
        check("联机下面板不会双倍升温", d_panel < d_base * 1.5,
              (round(d_base, 2), round(d_panel, 2)))
        pz.reactor_mode = False
        cli.machine.change(GameState.PLAYING)

    solo = GameManager()
    solo.start_new_game(tutorial=False)
    solo.machine.change(GameState.INVENTORY)
    check("单机背包依然暂停世界（行为没被改坏）", not solo.machine.update_world)
    check("单机底衬保持原样", solo.overlay_alpha(238) == 238, solo.overlay_alpha(238))

    # ---------------------------------------------------------------- 5
    print("[5] 中途加入：对局开打后从列表补人")
    state = host.lan.beacon.state_provider() if host.lan.beacon else {}
    check("房间公告标记「进行中」", bool(state.get("playing")), state)
    host.lan.pz_solved.add(f"{host.region_mgr.current_id}_valve_0")   # 假装队伍解过一个机关
    late = GameManager()
    ok = join(host, late, tcp, "迟到者")
    check("新增玩家连上了", ok, late.lan.client.message)
    frame([host, cli, late], 10)
    mj = late.lan.client.mid_join or {}
    check("房主下发了中途加入包", bool(mj), mj)
    check("包里带的是房主当前区域", mj.get("reg") == host.region_mgr.current_id,
          (mj.get("reg"), host.region_mgr.current_id))
    check("包里有落点与阶段", "x" in mj and mj.get("phase") == "run", mj)

    late.machine.change(GameState.LOADING)     # 大厅里点「加入」后走的就是这条路径
    frame([host, cli, late], 150)
    check("加载完直接进对局（不停在房间页）",
          late.machine.current_name == GameState.PLAYING, late.machine.current_name)
    check("落地区域=房主当前区域",
          late.region_mgr.current_id == host.region_mgr.current_id,
          (late.region_mgr.current_id, host.region_mgr.current_id))
    check("阶段直接是 run（不回集结区）", late.lan.run_phase == "run", late.lan.run_phase)
    check("难度沿用房主设置", late.lan.difficulty == host.lan.difficulty,
          (late.lan.difficulty, host.lan.difficulty))
    check("阵亡策略沿用房主设置", late.lan.death_policy == host.lan.death_policy,
          (late.lan.death_policy, host.lan.death_policy))
    check("落点是该区域的出生点",
          abs(late.player.x - region_entry(late)[0]) < 60,
          (round(late.player.x), round(late.player.y)))
    check("已解机关的状态补发给了他",
          f"{host.region_mgr.current_id}_valve_0" in late.lan.pz_solved,
          late.lan.pz_solved)
    frame([host, cli, late], 60)
    check("房主名单里多了第 3 个人", len(host.lan.roster_list()) == 3,
          [r["pid"] for r in host.lan.roster_list()])
    check("房主建出了远端玩家视图", "p3" in host.lan.peers, list(host.lan.peers))
    check("老客户端也收到了新名单", len(cli.lan.roster_list()) == 3,
          [r["pid"] for r in cli.lan.roster_list()])
    check("新玩家看到了队友", len(late.lan.peers) == 2, list(late.lan.peers))

    # ---------------------------------------------------------------- 6
    print("[6] 中途加入的人也能正常打架 / 阵亡复活")
    late.player.health = 1.0
    late.damage_player(999.0)
    frame([host, cli, late], 5)
    check("新玩家阵亡进入等待", late.lan_downed)
    frame([host, cli, late], int(late.lan.respawn_delay * 60) + 30)
    check("新玩家按策略复活", not late.lan_downed
          and late.player.health >= late.player.max_health - 0.01,
          (late.lan_downed, late.player.health))

    # ---------------------------------------------------------------- 7
    print("[7] 「下一张地图」的兜底：队伍卡住时不能让人永远躺着")
    check("房主切到 A 策略", host.lan.set_death_policy("next_region"))
    frame([host, cli, late], 20)
    late.lan.next_region_timeout = 1.0        # 缩短兜底时间，别让测试等 90 秒
    late.player.health = 1.0
    late.damage_player(999.0)
    frame([host, cli, late], 5)
    check("进入等待", late.lan_downed)
    frame([host, cli, late], 120)
    check("超时后自行在本图复活", not late.lan_downed
          and late.player.health >= late.player.max_health - 0.01,
          (late.lan_downed, round(late.player.health, 1)))
    host.lan.set_death_policy("respawn")

    # ---------------------------------------------------------------- 汇总
    print()
    print(f"通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败：")
        for n in FAIL:
            print("  -", n)
    for g in (host, cli, late, solo):
        try:
            g.lan.shutdown()
        except Exception:
            pass
    return 0 if not FAIL else 1


if __name__ == "__main__":
    pygame.init()
    sys.exit(main())

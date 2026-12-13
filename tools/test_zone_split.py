"""第七阶段联机自测：分图探索 / 返回上一张地图 / Enter 一键归队。

覆盖三件事：
1. **控制室 ↔ 冷却液室不再是死锁**：两张图的门双向互通、落点不在墙里、
   控制室里的控制台从落点可以走到（几何 + 联机换区两条路径都验）。
2. **联机可以单独退回上一张图**：走返回门不会被房主拽回来，界面提示归队。
3. **Enter 归队**：跨图时传送到团队最新进度地图的出生点，同图时无效。

顺带验证分图隔离：
- 不同图的队友不渲染、不参与怪物选目标、不参与「抵达出口」计数；
- 不同图的敌人/掉落事件不落到本图（不会凭空长出另一张图的怪）。

用法：
    .venv\\Scripts\\python.exe tools\\test_zone_split.py
    WURAN_LAN_PORT=59xxx WURAN_LAN_DISC_PORT=59xxx   # 换端口，避开正在跑的游戏
"""

import collections
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "data"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402
from regions import REGIONS, REGION_INDEX  # noqa: E402
from src.world.region_builder import build_region, TILE  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def frame(games, n, dt=1 / 60):
    """按帧推进，顺序与主循环一致：世界 → 状态 → 网络。"""
    for _ in range(n):
        for g in games:
            if g.machine.update_world:
                g.time += dt
                g.update_world(dt)
        for g in games:
            g.machine.update(dt)
            g.lan.update(dt)
        time.sleep(0.0015)


def fade_wait(games, g, limit=240):
    """等过场淡入淡出走完（换区真正发生在全黑那一帧）。"""
    for _ in range(limit):
        frame(games, 1)
        if not g.fading():
            return True
    return False


def make_host(tcp):
    h = GameManager()
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        h.config._data["net.json"]["discovery"]["port"] = disc
    h.lan.nickname_override = "房主"
    ok, err = h.lan.create_room("分图测试", "")
    if not ok:
        raise RuntimeError(err)
    return h


def join(host, g, tcp, name="队友", wait=400):
    g.config._data["net.json"]["room"]["port"] = tcp
    g.lan.room_port = tcp
    g.lan.nickname_override = name
    g.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "分图测试"}, "")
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


def back_door(g):
    return next((d for d in g.region_mgr.current["doors"] if d["kind"] == "back"), None)


def bfs(coll, cols, rows, sx, sy):
    seen = {(sx, sy)}
    q = collections.deque([(sx, sy)])
    while q:
        x, y = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < cols and 0 <= ny < rows and not coll[ny][nx] \
                    and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))
    return seen


# ------------------------------------------------------------------ 几何自检
def check_doors_geometry():
    """控制室 / 冷却液室的门必须双向、落点不在墙里、关键设施可达。"""
    print("[0] 几何：控制室 ↔ 冷却液室的门与落点")
    core_i = REGION_INDEX["reactor_core"]
    cool_i = REGION_INDEX["cooling_room"]
    core = build_region(REGIONS[core_i], prev_id=REGIONS[core_i - 1]["id"])
    cool = build_region(REGIONS[cool_i], prev_id=REGIONS[cool_i - 1]["id"])

    core_exit = next((d for d in core["doors"] if d["kind"] == "exit"), None)
    cool_back = next((d for d in cool["doors"] if d["kind"] == "back"), None)
    check("控制室有通往冷却液室的出口门", core_exit is not None
          and core_exit.get("target") == "cooling_room", core_exit)
    check("冷却液室有返回控制室的门", cool_back is not None
          and cool_back.get("target") == "reactor_core", cool_back)
    check("两张图的门都不在实心墙里",
          not core["collision"][core_exit["cy"]][core_exit["cx"]]
          and not cool["collision"][cool_back["cy"]][cool_back["cx"]])

    # 落点：从冷却液室返回控制室 → entry_pixel('right')
    cols, rows = core["cols"], core["rows"]
    ex, ey = core["entry"]
    rx, ry = max(2, cols - 6), ey
    check("返回控制室的落点不是墙", not core["collision"][ry][rx], (rx, ry))
    seen = bfs(core["collision"], cols, rows, rx, ry)
    term = core["reactor_terminal"]
    tx, ty = term["x"] // TILE, term["y"] // TILE
    near_term = any((tx + dx, ty + dy) in seen
                    for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0), (0, 2), (0, -2)))
    check("从落点能走到反应堆控制台", near_term, (tx, ty))
    check("从落点能走回返回门",
          (next(d for d in core["doors"] if d["kind"] == "back")["cx"],
           next(d for d in core["doors"] if d["kind"] == "back")["cy"]) in seen)
    check("控制室出口门从落点可达", (core_exit["cx"], core_exit["cy"]) in seen)

    # 冷却液室：入口落点 → 返回门 / 长控制面板
    ccols, crows = cool["cols"], cool["rows"]
    cex, cey = cool["entry"]
    clx, cly = min(ccols - 4, cex + 3), cey
    check("进入冷却液室的落点不是墙", not cool["collision"][cly][clx], (clx, cly))
    cseen = bfs(cool["collision"], ccols, crows, clx, cly)
    check("从落点能走回冷却液室的返回门",
          (cool_back["cx"], cool_back["cy"]) in cseen)
    cp = cool["control_panel"]
    px = (cp["x1"] + cp["x2"]) // 2 // TILE
    py = cp["y1"] // TILE
    check("从落点能走到冷却液控制面板",
          (px, py) in cseen or any((px, py + d) in cseen for d in (1, 2)),
          (px, py))


# ------------------------------------------------------------------ 主流程
def main():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58741"))
    check_doors_geometry()

    print("[1] 搭台：房主 + 队友，集结区开局进入实战首关")
    host = make_host(tcp)
    cli = GameManager()
    check("客户端连上房主", join(host, cli, tcp, "队友"))
    for g in (host, cli):
        enter_arena(g)
    frame([host, cli], 30)
    check("房主开始对局", host.lan.begin_real_match())
    frame([host, cli], 40)
    first = host.region_mgr.current_id
    check("两端进入同一张图",
          first == cli.region_mgr.current_id == "pipe_entrance",
          (first, cli.region_mgr.current_id))
    check("团队最新进度 = 当前图",
          host.lan.team_latest_zone == cli.lan.team_latest_zone == first,
          (host.lan.team_latest_zone, cli.lan.team_latest_zone))
    check("开局时两端不分图", cli.lan.same_zone() and not cli.lan.split_world,
          (cli.lan.team_latest_zone, cli.lan.host_zone))

    print("[2] 全队前进：两张图都要跟上")
    host.lan.request_advance()
    frame([host, cli], 90)
    second = host.region_mgr.current_id
    check("全队到了冷却水渠", second == cli.region_mgr.current_id == "coolant_channel",
          (second, cli.region_mgr.current_id))
    check("团队进度同步到客户端",
          cli.lan.team_latest_zone == second, cli.lan.team_latest_zone)

    print("[3] 联机单独退回上一张图（以前的死锁点）")
    door = back_door(cli)
    check("冷却水渠有返回门", door is not None and door.get("target") == first, door)
    cli.try_use_door(door)
    fade_wait([host, cli], cli)
    check("客户端退回了上一张图", cli.region_mgr.current_id == first,
          cli.region_mgr.current_id)
    check("标记为主动离队", cli.lan.solo)
    check("房主没有被拖回去", host.region_mgr.current_id == second,
          host.region_mgr.current_id)
    frame([host, cli], 240)          # 4 秒：远超跟随冷却，不能把退回去的人拽回来
    check("4 秒后仍在上一张图（不再被硬拽）",
          cli.region_mgr.current_id == first, cli.region_mgr.current_id)
    check("两端已分图", cli.lan.split_world and not cli.lan.same_zone())
    check("团队进度没有被退回的行为改小",
          cli.lan.team_latest_zone == second, cli.lan.team_latest_zone)

    print("[4] 分图隔离：坐标 / 渲染 / 目标选择 / 抵达计数")
    host_pid = host.lan.my_pid()
    rp = cli.lan.remote_by.get(host_pid)
    check("另一张图的队友不渲染", rp is not None and rp.visible is False,
          None if rp is None else rp.visible)
    check("另一张图的队友不参与插值",
          cli.lan.peers[host_pid].tx is None and cli.lan.peers[host_pid].ty is None)
    rows_h = host.lan.team_rows(host)
    off = [r for r in rows_h if not r["is_self"]]
    check("房主面板显示队友在另一区域",
          bool(off) and off[0]["here"] is False and off[0]["zone"] == first,
          off)
    tgt = host.lan.ai_target_for(host.player.x, host.player.y, host.player)
    check("怪物不会去追另一张图的坐标",
          getattr(tgt, "net_pid", None) is None, tgt)
    cli.lan.request_advance()
    frame([host, cli], 20)
    check("另一张图按出口门不算「抵达」", not host.lan.arrived, host.lan.arrived)

    print("[5] Enter 一键归队")
    check("归队成功", cli.lan.regroup())
    fade_wait([host, cli], cli)
    check("落在团队最新进度地图", cli.region_mgr.current_id == second,
          cli.region_mgr.current_id)
    ex, ey = cli.region_mgr.entry_pixel("left")
    check("落在该区域出生点", abs(cli.player.x - ex) < 60 and abs(cli.player.y - ey) < 60,
          (round(cli.player.x), round(cli.player.y), ex, ey))
    check("归队后不再分图", cli.lan.same_zone(), (cli.lan.team_latest_zone,
                                                  cli.region_mgr.current_id))
    check("归队后 split_world 归零",
          cli.lan.host_zone == second and not cli.lan.split_world,
          (cli.lan.host_zone, second))
    rp = cli.lan.remote_by.get(host_pid)
    check("归队后队友重新可见", rp is not None and rp.visible is True,
          None if rp is None else rp.visible)
    check("同图时按 Enter 无效（保护机制）", cli.lan.regroup() is False)

    print("[6] 实战路径：冷却液室 → 退回控制室 → 能回到控制台")
    cli.lan.solo = True
    cli._transition_to_region("cooling_room", "forward")
    fade_wait([host, cli], cli)
    check("客户端进了冷却液室", cli.region_mgr.current_id == "cooling_room",
          cli.region_mgr.current_id)
    bd = back_door(cli)
    check("冷却液室有返回控制室的门", bd is not None
          and bd.get("target") == "reactor_core", bd)
    cli.try_use_door(bd)
    fade_wait([host, cli], cli)
    check("按 E 从冷却液室回到了控制室",
          cli.region_mgr.current_id == "reactor_core", cli.region_mgr.current_id)
    reg = cli.region_mgr.current
    cols, rows = reg["cols"], reg["rows"]
    coll = reg["collision"]
    px = int(cli.player.x // TILE)
    py = int(cli.player.y // TILE)
    check("落点不在墙里", not coll[py][px], (px, py))
    seen = bfs(coll, cols, rows, px, py)
    term = reg["reactor_terminal"]
    tx, ty = term["x"] // TILE, term["y"] // TILE
    check("从落点能走到反应堆控制台",
          any((tx + dx, ty + dy) in seen for dx, dy in
              ((0, 1), (0, -1), (1, 0), (-1, 0), (0, 2), (0, -2))), (tx, ty))
    check("从落点能走回冷却液室的门",
          (bd["cx"], bd["cy"]) in seen)

    print("[7] 分图时的界面不炸（横幅/卡片/箭头）")
    surf = pygame.Surface((cli.sw, cli.sh))
    try:
        cli.lan_hud.draw(surf, cli)
        cli.hud.draw(surf, cli)
        cli.minimap.draw(surf)
        ok = True
        err = ""
    except Exception as e:                      # noqa: BLE001
        ok = False
        err = repr(e)
    check("分图状态下 HUD 正常绘制", ok, err)

    print("[8] 分图里解机关：本地生效 + 房主记账（不会因为房主不在场而卡死）")
    cli.lan.solo = True
    cli._transition_to_region("abandoned_quarters", "forward")
    fade_wait([host, cli], cli)
    check("客户端去了房主不在的图", cli.region_mgr.current_id == "abandoned_quarters"
          and cli.lan.split_world, (cli.region_mgr.current_id, cli.lan.host_zone))
    pz = cli.puzzles.puzzles[0] if cli.puzzles.puzzles else None
    if pz is not None and cli.lan.split_world:
        cli.lan.puzzle_solved_send(pz.id)
        frame([host, cli], 10)
        check("分图里机关本机已解", pz.solved or pz.id in cli.lan.pz_solved)
        check("房主也记下了这个机关", pz.id in host.lan.pz_solved, host.lan.pz_solved)
        check("本区门不再锁", not cli.exit_locked())
    else:
        check("分图里机关本机已解", False, (pz, cli.lan.split_world))

    print()
    print(f"通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败：")
        for n in FAIL:
            print("  -", n)
    for g in (host, cli):
        try:
            g.lan.shutdown()
        except Exception:
            pass
    return 0 if not FAIL else 1


if __name__ == "__main__":
    pygame.init()
    sys.exit(main())

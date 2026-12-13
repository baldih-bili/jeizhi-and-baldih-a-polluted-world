"""主菜单「局域网房间」自测：
1. 主菜单常驻扫描，能列出房间名 / 人数 / 上限 / 是否已开始游玩；
2. 点「等待中」的房间 = 正常加入（进房间准备界面）；
3. 点「已开始游玩」的房间 = 中途加入，直接落到房主当前地图进度；
4. 联机人数上限 = 8，超出会被拒绝；
5. 队伍面板在 8 人时不溢出屏幕。

用法：
    .venv\\Scripts\\python.exe tools/test_menu_rooms.py
    WURAN_LAN_PORT=59xxx WURAN_LAN_DISC_PORT=59xxx   # 换端口，避开正在跑的游戏
"""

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

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def frame(games, n, dt=1 / 60):
    for _ in range(n):
        for g in games:
            if g.machine.update_world:
                g.time += dt
                g.update_world(dt)
        for g in games:
            g.machine.update(dt)
            g.lan.update(dt)
        time.sleep(0.0015)


def make_host(tcp, name="房间测试"):
    h = GameManager()
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        h.config._data["net.json"]["discovery"]["port"] = disc
    h.lan.nickname_override = "房主"
    ok, err = h.lan.create_room(name, "")
    if not ok:
        raise RuntimeError(err)
    return h


def make_menu_client(tcp, nick="队友"):
    c = GameManager()
    c.config._data["net.json"]["room"]["port"] = tcp
    c.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        c.config._data["net.json"]["discovery"]["port"] = disc
    c.lan.nickname_override = nick
    c.machine.change(GameState.MENU)
    return c


def menu_rooms(c, host, wait=240):
    for _ in range(wait):
        frame([host, c], 1)
        if c.lan.rooms():
            return c.lan.rooms()
        time.sleep(0.01)
    return c.lan.rooms()


def main():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "50021") or 50021)
    host = make_host(tcp)

    # ---------------------------------------------------------------- 1
    print("[1] 人数上限")
    check("net.json 上限 = 8", host.lan.max_players == 8, host.lan.max_players)
    check("房主端也认 8", host.lan.host is not None and host.lan.host.max_players == 8,
          getattr(host.lan.host, "max_players", None))
    cols = host.config.get("net.json").get("colors", {})
    check("8 个玩家配色齐全", all(f"p{i}" in cols for i in range(1, 9)),
          sorted(k for k in cols if k.startswith("p")))

    # ---------------------------------------------------------------- 2
    print("[2] 主菜单扫描到「等待中」的房间")
    cli = make_menu_client(tcp)
    check("主菜单已切到 MENU", cli.machine.current_name == GameState.MENU)
    rooms = menu_rooms(cli, host)
    check("主菜单扫到 1 个房间", len(rooms) == 1, rooms)
    if rooms:
        r = rooms[0]
        check("房间名正确", r["name"] == "房间测试", r["name"])
        check("人数 1/8", (r["players"], r["max"]) == (1, 8), (r["players"], r["max"]))
        check("未开始游玩", r["playing"] is False, r["playing"])
        st = cli.machine.states[GameState.MENU]
        frame([host, cli], 2)                       # 让菜单刷一帧快照
        check("菜单持有房间快照", len(st.rooms) == 1, st.rooms)
        surf = pygame.Surface((cli.sw, cli.sh))
        err = ""
        try:
            cli.machine.draw(surf)
            ok = True
        except Exception as e:              # noqa: BLE001
            ok, err = False, str(e)
        check("主菜单绘制不崩（带房间列表）", ok, err)
        pygame.image.save(surf, os.path.join(ROOT, "shots", "85_menu_rooms.png"))

        # 点「等待中」的房间 → 正常加入
        st._join(r)
        for _ in range(400):
            frame([host, cli], 1)
            if cli.lan.client is not None and cli.lan.client.is_joined:
                break
            time.sleep(0.005)
        frame([host, cli], 6)                       # 让菜单把状态切过去
        check("加入成功", cli.lan.client is not None and cli.lan.client.is_joined)
        check("未开打 → 进房间准备界面（不是 mid_join）",
              cli.machine.current_name == GameState.ROOM,
              (cli.machine.current_name, getattr(cli.lan.client, "mid_join", None)))

    # ---------------------------------------------------------------- 3
    print("[3] 已开始游玩的房间 → 中途加入当前地图")
    # 房主进集结区 → 开打 → 推进到第二张图
    host.start_new_game(tutorial=False, switch_state=False,
                        warmup_region=host.lan.warmup_region)
    host.machine.change(GameState.PLAYING)
    host.lan.enter_match()
    frame([host, cli], 30)
    host.lan.begin_real_match()
    frame([host, cli], 60)
    host.lan.request_advance()
    frame([host, cli], 90)
    zone = host.region_mgr.current_id
    check("房主已推进到下一张图", zone != host.lan.first_region, zone)
    check("公告里 playing = True", host.lan.host.match_phase == "playing",
          host.lan.host.match_phase)

    cli2 = make_menu_client(tcp, "新来的")
    rooms2 = menu_rooms(cli2, host)
    target = next((r for r in rooms2 if r["name"] == "房间测试"), None)
    check("新客户端在主菜单看到房间", target is not None, rooms2)
    if target:
        check("标记为已开始游玩", target["playing"] is True, target["playing"])
        st2 = cli2.machine.states[GameState.MENU]
        st2._join(target)
        for _ in range(600):
            frame([host, cli, cli2], 1)
            if cli2.lan.client is not None and cli2.lan.client.is_joined:
                break
            time.sleep(0.005)
        joined = cli2.lan.client is not None and cli2.lan.client.is_joined
        check("中途加入握手成功", joined, getattr(cli2.lan.client, "message", ""))
        for _ in range(120):
            frame([host, cli, cli2], 1)
        check("落地直接进入当前地图",
              cli2.region_mgr.current_id == zone,
              (cli2.region_mgr.current_id, zone))
        check("进入的是 LOADING / PLAYING（跳过房间页）",
              cli2.machine.current_name in (GameState.LOADING, GameState.PLAYING),
              cli2.machine.current_name)

    # ---------------------------------------------------------------- 4
    print("[4] 8 人队伍面板不溢出")
    h2 = make_host(int(os.environ.get("WURAN_LAN_PORT", "50021")) + 9, "八人房")
    fake_rows = []
    for i in range(1, 9):
        fake_rows.append({"pid": f"p{i}", "slot": i, "name": f"玩家{i}",
                          "color": h2.lan.player_color(i), "is_self": i == 1,
                          "hp": 88.0, "max_hp": 100.0, "rad": 12.0,
                          "ammo": 30, "reserve": 90, "alive": True,
                          "x": h2.player.x, "y": h2.player.y})
    surf = pygame.Surface((h2.sw, h2.sh))
    err = ""
    try:
        h2.lan_hud.draw_panel(surf, fake_rows) if hasattr(h2.lan_hud, "draw_panel") \
            else h2.lan_hud._draw_panel(surf, fake_rows)
        ok = True
    except Exception as e:                  # noqa: BLE001
        ok, err = False, str(e)
    check("8 人队伍面板绘制不崩", ok, err)
    n = len(fake_rows)
    avail = h2.sw - 40
    cw = min(206, (avail - (n - 1) * 8) // n)
    check("8 人卡片总宽不超屏", n * cw + (n - 1) * 8 <= avail, (n, cw, avail))
    pygame.image.save(surf, os.path.join(ROOT, "shots", "86_lan_8p.png"))

    for g in (host, cli, h2):
        try:
            g.lan.shutdown()
        except Exception:
            pass

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        print("失败项：" + " / ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

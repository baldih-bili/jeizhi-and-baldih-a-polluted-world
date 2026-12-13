"""局域网联机（第一、二阶段）自测：单进程内跑「房主 + 两个客户端」。

覆盖：
  1. UDP 广播发现：客户端能看到房间、人数、是否有密码标记
  2. Ping 延迟：列表里的 ms 有值（同机应为 0~5ms）
  3. 密码校验：错密码被拒、对密码被接纳
  4. 准备联动：全员准备后房主 can_start 才为 True
  5. 掉线清理：客户端断开后房主移除其位、记录离开事件
  6. 无密码房间：单人准备即可开局

用法：
    .venv\\Scripts\\python.exe tools\\test_lan.py

注意：会占用 UDP 50020 / TCP 50021，请先关掉正在运行的联机实例；
     若不方便关，可用环境变量换端口（Windows cmd 用 set / PowerShell 用 $env:）：
         WURAN_LAN_PORT=51021  WURAN_LAN_DISC_PORT=51020
     —— 否则测试会看到别人房间广播，导致「密码未拦截」「人数不对」等假失败。
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, ROOT)

from src.core.config import Config  # noqa: E402
from src.net import discovery  # noqa: E402
from src.net.client import (STATUS_JOINED, STATUS_REJECTED, LanClient)  # noqa: E402
from src.net.host import LanHost  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def pump(seconds, *objs, dt=1 / 60):
    """模拟游戏主循环：按帧驱动所有网络对象（真实 sleep，让线程跑起来）。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for o in objs:
            try:
                o.update(dt)
            except TypeError:
                o.update()
        time.sleep(dt)


def make_config():
    cfg = Config()
    cfg.load_all()
    # 允许改端口，避免和正在运行的联机实例抢 50020/50021
    tcp = int(os.environ.get("WURAN_LAN_PORT", "0") or 0)
    udp = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    net = cfg._data.setdefault("net.json", {})
    if tcp:
        net.setdefault("room", {})["port"] = tcp
    if udp:
        net.setdefault("discovery", {})["port"] = udp
    return cfg


def main():
    cfg = make_config()

    # ---------------- 房主开房（带密码）+ UDP 公告
    print("[1] 开房与广播发现")
    host = LanHost(cfg, "房主甲")
    ok = host.start("测试房间", "1234")
    check("房主 TCP 服务启动", ok, host.error)

    beacon = discovery.LanBeacon(cfg)

    def _state():
        return {"name": host.room_name, "host": "房主甲", "port": host.port,
                "players": len(host.players), "max": host.max_players,
                "locked": bool(host.password_hash)}

    b_ok = beacon.start(_state)
    check("UDP 公告启动", b_ok, beacon.error)

    browser = discovery.RoomBrowser(cfg)
    check("客户端 UDP 监听启动", browser.start(), browser.error)

    # 先看「只有房主」时列表里的人数
    pump(2.2, beacon, browser)
    rooms = browser.snapshot()
    check("局域网里能看到房间", len(rooms) >= 1, f"rooms={len(rooms)}")
    if rooms:
        r = rooms[0]
        check("房间名正确", r["name"] == "测试房间", r["name"])
        check("人数显示 1/8", r["players"] == 1 and r["max"] == 8,
              f"{r['players']}/{r['max']}")
        check("加密标记为 True", r["locked"] is True)
        check("Ping 有读数", isinstance(r["ping"], int), f"ping={r['ping']}")
        print(f"       → 房间「{r['name']}」 {r['players']}/{r['max']}  {r['ping']} ms")

    # ---------------- 密码错误
    print("[2] 密码校验")
    bad = LanClient(cfg, "错密码玩家")
    bad.begin_connect("127.0.0.1", host.port, "9999")
    pump(1.6, host, bad, beacon, browser)
    check("错误密码被拒绝", bad.status == STATUS_REJECTED, f"status={bad.status}")
    check("拒绝原因可读", "密码" in (bad.message or ""), bad.message)

    # ---------------- 正确密码加入
    print("[3] 正常加入")
    c1 = LanClient(cfg, "玩家乙")
    c1.begin_connect("127.0.0.1", host.port, "1234")
    pump(2.0, host, c1, beacon, browser)
    check("客户端握手成功", c1.status == STATUS_JOINED, f"status={c1.status} {c1.message}")
    check("房主看到 2 人", len(host.players) == 2, str(list(host.players)))
    check("客户端收到房主名单", len(c1.players()) == 2, str(c1.players()))
    check("客户端拿到自己的 pid", c1.my_pid in ("p2", "p3", "p4"), str(c1.my_pid))

    c2 = LanClient(cfg, "玩家丙")
    c2.begin_connect("127.0.0.1", host.port, "1234")
    pump(2.0, host, c1, c2, beacon, browser)
    check("第三人加入成功", c2.status == STATUS_JOINED, f"status={c2.status}")
    check("房主看到 3 人", len(host.players) == 3, str(len(host.players)))

    rooms = browser.snapshot()
    if rooms:
        check("列表人数刷新为 3/4", rooms[0]["players"] == 3, str(rooms[0]["players"]))

    # ---------------- 准备联动
    print("[4] 准备状态与开局条件")
    c1.set_ready(True)
    pump(0.8, host, c1, c2, beacon, browser)
    check("单人准备时不能开局", host.can_start() is False)
    c2.set_ready(True)
    host.set_self_ready(True)
    pump(0.8, host, c1, c2, beacon, browser)
    check("全员准备后可开局", host.can_start() is True)
    view_c1 = {p["pid"]: p for p in c1.state.get("players", [])}
    check("客户端同步到全员准备",
          all(p["ready"] for p in view_c1.values()), str(view_c1))
    check("STATE 里带 can_start", c1.state.get("can_start") is True, str(c1.state))

    # ---------------- 掉线清理
    print("[5] 掉线清理")
    name_left = host.players[c2.my_pid]["name"] if c2.my_pid in host.players else ""
    c2.leave()
    pump(2.0, host, c1, beacon, browser)
    check("掉线者被移出房间", len(host.players) == 2, str(len(host.players)))
    drop = getattr(host, "last_drop", None)
    check("记录离开事件（用于 HUD 提示）",
          bool(drop) and drop.get("name") == name_left, str(drop))
    check("剩余玩家状态同步", len(c1.players()) == 2, str(len(c1.players())))

    # ---------------- 收尾
    c1.leave()
    browser.close()
    beacon.close()
    host.stop()
    time.sleep(0.3)

    # ---------------- 无密码房间
    print("[6] 无密码房间")
    host2 = LanHost(cfg, "房主乙")
    ok = host2.start("开放房间", "")
    check("无密码开房", ok, host2.error)
    solo = LanClient(cfg, "独狼")
    solo.begin_connect("127.0.0.1", host2.port, "")
    pump(2.0, host2, solo)
    check("无密码可直接加入", solo.status == STATUS_JOINED, f"{solo.status} {solo.message}")
    host2.set_self_ready(True)
    solo.set_ready(True)
    pump(0.8, host2, solo)
    check("房主 + 1 人准备后开局", host2.can_start() is True)
    solo.leave()
    host2.stop()

    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项 / 失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

"""第三阶段自测：加载场景 + Ready_To_Play + 倒计时 + 掉线取消。

用法（不与正在运行的游戏抢端口）：
    WURAN_LAN_PORT=51121 WURAN_LAN_DISC_PORT=51120 \
        .venv\\Scripts\\python.exe tools\\test_lan_match.py

覆盖：
    1. 房主 start_match → 全员进 loading
    2. 客户端上报 Ready_To_Play → 房主收齐下发 countdown
    3. 倒计时走完 → 两端都是 started
    4. 未加载完就有人掉线 → 取消，并给出可读原因
    5. 单人房主开局：不需要等任何人，直接倒计时
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from src.core.config import Config  # noqa: E402
from src.net.client import LanClient  # noqa: E402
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
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for o in objs:
            o.update(dt)
        time.sleep(dt)


def make_config():
    cfg = Config()
    cfg.load_all()
    tcp = int(os.environ.get("WURAN_LAN_PORT", "0") or 0)
    udp = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    net = cfg._data.setdefault("net.json", {})
    if tcp:
        net.setdefault("room", {})["port"] = tcp
    if udp:
        net.setdefault("discovery", {})["port"] = udp
    return cfg


def join(cfg, host, nick, password=""):
    cli = LanClient(cfg, nick)
    cli.begin_connect("127.0.0.1", host.port, password)
    for _ in range(60):
        host.update(1 / 60)
        cli.update(1 / 60)
        time.sleep(1 / 60)
        if cli.is_joined:
            break
    return cli


def case_two_players(cfg):
    print("[1] 双人：START → RTP → 倒计时 → 开局")
    host = LanHost(cfg, "房主甲")
    check("房主开房", host.start("第三阶段", ""), host.error)
    cli = join(cfg, host, "玩家乙")
    check("客户端加入", cli.is_joined, cli.message)
    host.set_self_ready(True)
    cli.set_ready(True)
    pump(0.35, host, cli)
    check("全员准备可开局", host.can_start())

    ok = host.start_match(countdown=0.8)
    check("房主下发 START", ok)
    check("房主进入 loading", host.match_phase == "loading", host.match_phase)
    pump(0.3, host, cli)
    check("客户端收到 START 并进入 loading",
          cli.match.get("phase") == "loading", cli.match.get("phase"))

    # 客户端上报 Ready_To_Play
    cli.send_ready_to_play()
    pump(0.35, host, cli)
    check("房主收齐 RTP → 下发倒计时", host.match_phase == "countdown", host.match_phase)
    check("客户端收到 COUNTDOWN",
          cli.match.get("phase") == "countdown", cli.match.get("phase"))
    check("倒计时时长正确", abs(host.countdown_seconds - 0.8) < 1e-6,
          host.countdown_seconds)
    check("倒计时剩余为正", 0.0 < host.cd_left <= 0.81, host.cd_left)

    pump(1.1, host, cli)
    check("房主倒计时结束 → started", host.match_phase == "started", host.match_phase)
    check("客户端倒计时结束 → started",
          cli.match.get("phase") == "started", cli.match.get("phase"))

    cli.leave()
    host.stop()
    return True


def case_drop_cancel(cfg):
    print("[2] 加载阶段掉线 → 取消倒计时")
    host = LanHost(cfg, "房主甲")
    host.start("掉线测试", "")
    cli = join(cfg, host, "玩家乙")
    host.set_self_ready(True)
    cli.set_ready(True)
    pump(0.35, host, cli)

    host.start_match(countdown=8.0)
    pump(0.3, host, cli)
    check("进入 loading", host.match_phase == "loading", host.match_phase)
    # 客户端还没上报 RTP 就掉线（模拟卡在加载页退出）
    cli.leave()
    pump(0.6, host)
    check("有人离开 → 相位变为 cancelled", host.match_phase == "cancelled", host.match_phase)
    check("取消原因可读", "离开" in host.cancel_reason, host.cancel_reason)

    host.stop()
    return True


def case_solo(cfg):
    print("[3] 单人房主：无需等 RTP")
    host = LanHost(cfg, "独狼")
    host.start("单人", "")
    host.set_self_ready(True)
    pump(0.2, host)
    ok = host.start_match(countdown=0.5)
    check("单人也能开局", ok)
    check("单人直接进倒计时", host.match_phase == "countdown", host.match_phase)
    check("就绪数 1/1", host.match_view()["loaded"] == 1
          and host.match_view()["need"] == 1, host.match_view())
    pump(0.7, host)
    check("单人倒计时结束", host.match_phase == "started", host.match_phase)
    host.stop()
    return True


def case_default_countdown(cfg):
    print("[4] 默认倒计时就是 3 秒")
    host = LanHost(cfg, "看秒表")
    host.start("默认倒数", "")
    host.set_self_ready(True)
    pump(0.2, host)
    host.start_match()                     # 不传参数 → 用默认值
    check("默认倒计时 3 秒", abs(host.countdown_seconds - 3.0) < 1e-6,
          host.countdown_seconds)
    pump(2.0, host)
    check("2 秒时还在倒数", host.match_phase == "countdown", host.match_phase)
    pump(1.3, host)
    check("3 秒后已开局", host.match_phase == "started", host.match_phase)
    host.stop()
    return True


def main():
    cfg = make_config()
    case_two_players(cfg)
    case_drop_cancel(cfg)
    case_solo(cfg)
    case_default_countdown(cfg)

    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项 / 失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

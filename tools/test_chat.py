"""联机聊天自测：网络往返 / 清洗与限频 / 不暂停世界 / 输入法待上屏区。

用法：
    .venv\\Scripts\\python.exe tools/test_chat.py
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
from src.net.chat import ChatLog  # noqa: E402
from src.ui.text_input import TextInput  # noqa: E402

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
            if g.toast_timer > 0:
                g.toast_timer = max(0.0, g.toast_timer - dt)
        time.sleep(0.0015)


def make_host(tcp):
    h = GameManager()
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        h.config._data["net.json"]["discovery"]["port"] = disc
    h.lan.nickname_override = "房主"
    ok, err = h.lan.create_room("聊天测试", "")
    if not ok:
        raise RuntimeError(err)
    return h


def join(host, g, tcp, name="队友", wait=400):
    g.config._data["net.json"]["room"]["port"] = tcp
    g.lan.room_port = tcp
    g.lan.nickname_override = name
    g.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "聊天测试"}, "")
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


def key(k, unicode=""):
    return pygame.event.Event(pygame.KEYDOWN, key=k, unicode=unicode, mod=0)


def text_input(s):
    return pygame.event.Event(pygame.TEXTINPUT, text=s)


def text_editing(s, start=0, length=0):
    return pygame.event.Event(pygame.TEXTEDITING, text=s, start=start, length=length)


def main():
    pygame.init()
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58791"))

    # ---------------------------------------------------------------- 0
    print("[0] 聊天记录：清洗 / 截断 / 保留条数")
    cfg = GameManager().config
    log = ChatLog(cfg)
    cap = log.max_chars
    check("换行与制表符被剔掉", log.clean("你好\n世界\t!") == "你好世界!", log.clean("a\nb"))
    check("超长被截断", len(log.clean("字" * 200)) == cap, len(log.clean("字" * 200)))
    check("空白消息返回空串", log.clean("   \n  ") == "")
    check("空消息不入账", log.add("A", (200, 200, 200), "   ") is None)
    for i in range(log.history + 12):
        log.add("A", (200, 200, 200), f"m{i}", t=0.0)
    check("历史按上限裁剪", len(log.messages) == log.history, len(log.messages))
    check("留下的是最新的", log.messages[-1]["text"] == f"m{log.history + 11}",
          log.messages[-1]["text"])
    check("超过 hold 开始淡出", log.alpha_of(log.messages[-1], log.hold + 1.0) < 255)
    check("超过 hold+fade 完全消失",
          log.alpha_of(log.messages[-1], log.hold + log.fade + 0.5) == 0)
    check("打开聊天时不淡出", log.alpha_of(log.messages[-1], 1e6, hold_all=True) == 255)

    # ---------------------------------------------------------------- 1
    print("[1] 输入法：待上屏区（预编辑串）实时可见")
    ti = TextInput(20)
    ti.activate()
    ti.handle_event(text_editing("ni", 2, 0))
    check("TEXTEDITING 记下了预编辑串", ti.preedit == "ni", ti.preedit)
    check("组字期间没有写进正文", ti.text == "", ti.text)
    ti.handle_event(text_editing("nihao", 1, 0))
    check("预编辑串会实时更新", ti.preedit == "nihao" and ti.preedit_caret == 1,
          (ti.preedit, ti.preedit_caret))
    consumed, enter = ti.handle_event(key(pygame.K_RETURN))
    check("组字时的回车不当作发送", consumed and not enter)
    ti.handle_event(key(pygame.K_BACKSPACE))
    check("组字时的退格不动正文", ti.text == "", ti.text)
    ti.handle_event(text_input("你好"))
    check("上屏后正文收到字符", ti.text == "你好", ti.text)
    check("上屏后预编辑区清空", ti.preedit == "", ti.preedit)
    ti.handle_event(text_editing("", 0, 0))
    check("取消组字后也不残留", ti.preedit == "", ti.preedit)
    ti.deactivate()
    check("失焦后不再接收输入", ti.handle_event(text_input("x")) == (False, False))

    # 预算一下：预编辑串到底画出了东西没有（用像素统计，别只看“没报错”）
    surf = pygame.Surface((320, 40), pygame.SRCALPHA)
    ti2 = TextInput(20)
    ti2.activate()
    ti2.handle_event(text_editing("zhongwen", 4, 0))
    ti2.draw(surf, surf.get_rect(), pygame.font.SysFont("microsoftyahei,simhei,arial", 16), True)
    raw = pygame.image.tostring(surf, "RGBA")
    lit = sum(1 for i in range(3, len(raw), 4) if raw[i] > 0)
    check("预编辑串在屏幕上被画了出来", lit > 40, lit)

    # ---------------------------------------------------------------- 2
    print("[2] 两端对局：消息双向可达")
    host = make_host(tcp)
    cli = GameManager()
    check("客户端连上", join(host, cli, tcp, "艾拉"))
    for g in (host, cli):
        enter_arena(g)
    frame([host, cli], 20)
    host.lan.begin_real_match()          # 进入正式阶段（反应堆才会开始升温）
    frame([host, cli], 40)

    check("客户端发得出去", cli.lan.chat_send("我先去看阀门"))
    frame([host, cli], 20)
    host_msgs = host.lan.chat_log.messages
    cli_msgs = cli.lan.chat_log.messages
    check("房主收到了", any(m["text"] == "我先去看阀门" for m in host_msgs),
          [m["text"] for m in host_msgs])
    check("房主看到的是对方的昵称",
          any(m["name"] == "艾拉" for m in host_msgs if m["text"] == "我先去看阀门"),
          [m["name"] for m in host_msgs])
    check("客户端也收到回广播（顺序一致）",
          [m["text"] for m in cli_msgs] == [m["text"] for m in host_msgs],
          ([m["text"] for m in cli_msgs], [m["text"] for m in host_msgs]))

    check("房主发得出去", host.lan.chat_send("收到，我在控制室"))
    frame([host, cli], 20)
    check("客户端收到了房主的消息",
          any(m["text"] == "收到，我在控制室" for m in cli.lan.chat_log.messages),
          [m["text"] for m in cli.lan.chat_log.messages])
    check("两端消息完全一致",
          [m["text"] for m in cli.lan.chat_log.messages]
          == [m["text"] for m in host.lan.chat_log.messages])

    # 改名：客户端昵称出现在自己那边也一致
    check("空消息不发", cli.lan.chat_send("   ") is False)
    time.sleep(0.2)                      # 让过房主的限频窗口，否则这条会被当成刷屏
    before = len(host.lan.chat_log.messages)
    cli.lan.chat_send("字" * 200)
    frame([host, cli], 20)
    last = host.lan.chat_log.messages[-1]["text"]
    check("超长消息被房主截断", len(last) == host.lan.chat_log.max_chars, len(last))
    check("确实多了一条", len(host.lan.chat_log.messages) == before + 1)

    # 限频：连发两条，第二条被房主丢掉
    time.sleep(0.05)
    n0 = len(host.lan.chat_log.messages)
    cli.lan.client.send_chat("刷屏1")
    cli.lan.client.send_chat("刷屏2")
    frame([host, cli], 20)
    got = [m["text"] for m in host.lan.chat_log.messages[n0:]]
    check("0.12 秒内的连发只收一条", len(got) <= 1, got)

    # ---------------------------------------------------------------- 3
    print("[3] 聊天期间世界照跑（不暂停）")
    check("对局里可以开聊天", cli.open_chat())
    check("聊天打开后本地输入被冻结", cli.chat_open)
    t0 = cli.reactor.temperature
    pos0 = (cli.player.x, cli.player.y)
    frame([host, cli], 60)
    check("世界没停（反应堆继续升温）", cli.reactor.temperature > t0 + 0.5,
          (round(t0, 1), round(cli.reactor.temperature, 1)))
    check("人不会边打字边乱走",
          abs(cli.player.x - pos0[0]) < 0.01 and abs(cli.player.y - pos0[1]) < 0.01,
          (pos0, (cli.player.x, cli.player.y)))
    check("状态没有切换（画面还是对局）",
          cli.machine.current_name == GameState.PLAYING, cli.machine.current_name)

    # 用键盘事件走一遍完整链路：T → 输入（含组字）→ 回车发送
    cli.chat_input.handle_event(text_editing("men", 3, 0))
    check("聊天框里能看到待上屏串", cli.chat_input.preedit == "men")
    cli.chat_input.handle_event(text_input("门开了"))
    check("组字结束进入正文", cli.chat_input.text == "门开了", cli.chat_input.text)
    n_before = len(host.lan.chat_log.messages)
    cli.submit_chat()
    check("回车后输入框关闭并失焦", not cli.chat_open and not cli.chat_input.active)
    frame([host, cli], 20)
    check("这条消息也送到了",
          any(m["text"] == "门开了" for m in host.lan.chat_log.messages),
          [m["text"] for m in host.lan.chat_log.messages])
    check("消息条数 +1", len(host.lan.chat_log.messages) == n_before + 1)

    # ---------------------------------------------------------------- 4
    print("[4] 单机 / 非对局界面不能开聊天")
    solo = GameManager()
    solo.start_new_game(tutorial=False)
    check("单机不能开聊天", not solo.open_chat() and not solo.chat_open)
    cli.machine.change(GameState.INVENTORY)
    check("背包界面不抢 T 键", not cli.chat_allowed())
    cli.machine.change(GameState.PLAYING)
    check("回到对局又能开", cli.chat_allowed())

    # ---------------------------------------------------------------- 5
    print("[5] 左侧消息区真的画出来了（像素统计）")
    cli.lan.chat_send("画一张测试用的长消息，检查折行会不会跑到屏幕外面去")
    frame([host, cli], 20)
    cli.draw()
    band = cli.screen.subsurface(pygame.Rect(0, int(cli.sh * 0.35),
                                             cli.sw // 3, int(cli.sh * 0.4)))
    raw = pygame.image.tostring(band, "RGB")
    bright = sum(1 for i in range(0, len(raw), 3) if raw[i] > 170)
    check("左栏有亮色文字像素", bright > 800, bright)
    check("聊天浮层不占满全屏", cli.chat_overlay.width < cli.sw // 2,
          cli.chat_overlay.width)

    # ---------------------------------------------------------------- 汇总
    print()
    print(f"通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败：")
        for n in FAIL:
            print("  -", n)
    for g in (host, cli, solo):
        try:
            g.lan.shutdown()
        except Exception:
            pass
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

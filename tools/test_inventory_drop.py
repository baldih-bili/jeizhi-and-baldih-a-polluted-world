"""背包丢弃功能自测。

覆盖：
1. 按键绑定存在（X 丢 1 个）；
2. 单机：丢 1 个 / Shift 丢整叠，背包扣减与地面掉落物一致；
3. 空格子、关键物品（钥匙卡）拒绝丢弃；
4. 掉落点不卡墙、落在玩家附近；
5. 掉落物可被再捡起来（数量守恒）；
6. 联机房主：announce_drop 立刻打 uid 并广播 inew；
7. 联机客户端：**本机生成**掉落物（负 uid 空间）并通告房主，不等房主裁定；
8. 房主收到通告：建同号镜像、夹数量、位置超距离退回玩家坐标、关键物品忽略；
9. 界面：丢弃按钮热区存在、点击能丢、鼠标点格子能选中。

用法：
    .venv\\Scripts\\python.exe tools/test_inventory_drop.py
"""

import os
import sys
import math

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


def slot_of(g, item_id):
    for i, s in enumerate(g.inventory.slots):
        if s is not None and s.item.id == item_id:
            return i
    return -1


def enter(g):
    g.machine.change(GameState.INVENTORY)
    return g.machine.current


def key(st, k, mod=0, type_=pygame.KEYDOWN):
    st.handle_event(pygame.event.Event(type_, key=k, mod=mod))


class FakeHost:
    """只关心 broadcast_event 的最小房主替身。"""

    def __init__(self):
        self.events = []

    def broadcast_event(self, kind, **kw):
        self.events.append((kind, kw))

    def send_to(self, pid, pkt):
        pass


class FakeClient:
    my_pid = "p2"

    def __init__(self):
        self.sent = []

    def request_pick(self, uid):
        return True

    def request_drop(self, item_id, amount=1, x=0.0, y=0.0, uid=0):
        self.sent.append((item_id, amount, x, y, uid))
        return True


def main():
    pygame.init()
    pygame.display.set_mode((1280, 720))
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)

    print("[1] 按键绑定")
    km = g.keys
    ev = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_x, mod=0)
    check("X 绑定到 drop_item", km.match(ev, "drop_item"))
    ev_bad = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F12, mod=0)
    check("别的键不会触发丢弃", not km.match(ev_bad, "drop_item"))

    print("[2] 单机丢弃")
    g.inventory.slots = [None] * g.inventory.capacity
    g.items.clear()
    g.inventory.add("radaway", 7)
    st = enter(g)
    st.cursor = slot_of(g, "radaway")
    n0 = g.inventory.count("radaway")
    key(st, pygame.K_x)
    check("X 丢掉 1 个", g.inventory.count("radaway") == n0 - 1,
          (n0, g.inventory.count("radaway")))
    check("地面出现 1 个掉落物", len(g.items) == 1, len(g.items))
    d = g.items[0]
    check("掉落物 id/数量正确", d.item_id == "radaway" and d.amount == 1,
          (d.item_id, d.amount))
    dist = math.hypot(d.x - g.player.x, d.y - g.player.y)
    check("落在玩家附近（< 80px）", dist <= 80.0, round(dist, 1))
    check("落点不卡墙", not g.scene.blocked(d.x, d.y, 8), (d.x, d.y))

    n1 = g.inventory.count("radaway")
    key(st, pygame.K_x, mod=pygame.KMOD_LSHIFT)
    check("Shift+X 丢掉整叠", g.inventory.count("radaway") == 0,
          g.inventory.count("radaway"))
    check("地面掉落物数量 = 剩余整叠", g.items[-1].amount == n1, (n1, g.items[-1].amount))
    check("该格被清空", g.inventory.slots[st.cursor] is None, g.inventory.slots[st.cursor])

    print("[3] 拒绝的情况")
    # 空格子
    empty = next(i for i, s in enumerate(g.inventory.slots) if s is None)
    st.cursor = empty
    before = len(g.items)
    key(st, pygame.K_x)
    check("空格子丢弃不产生掉落物", len(g.items) == before, len(g.items))
    # 钥匙卡
    g.inventory.add("keycard_a", 1)
    st.cursor = slot_of(g, "keycard_a")
    before = len(g.items)
    key(st, pygame.K_x)
    check("钥匙卡拒绝丢弃", g.inventory.count("keycard_a") == 1 and len(g.items) == before,
          (g.inventory.count("keycard_a"), len(g.items)))
    # 剧情物品（用 category 覆盖验证规则本身，items.json 里目前没有 story 物品）
    g.inventory.add("scrap", 2)
    st.cursor = slot_of(g, "scrap")
    g.inventory.slots[st.cursor].item.category = "story"
    before = len(g.items)
    key(st, pygame.K_x)
    check("story 类物品拒绝丢弃", g.inventory.count("scrap") == 2 and len(g.items) == before,
          (g.inventory.count("scrap"), len(g.items)))
    g.inventory.slots[st.cursor].item.category = "material"

    print("[4] 丢出去还能捡回来")
    g.items.clear()
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("medkit", 3)
    st.cursor = slot_of(g, "medkit")
    key(st, pygame.K_x, mod=pygame.KMOD_LSHIFT)
    check("3 个全部丢出", g.inventory.count("medkit") == 0 and len(g.items) == 1,
          (g.inventory.count("medkit"), len(g.items)))
    drop = g.items[0]
    g.pickup(drop)
    check("捡回数量一致", g.inventory.count("medkit") == 3, g.inventory.count("medkit"))

    print("[5] 联机房主：本地丢弃立刻广播")
    g.items.clear()
    fake = FakeHost()
    real_host, real_client = g.lan.host, g.lan.client
    g.lan.host, g.lan.client = fake, None
    g.lan.in_game = True
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("ammo", 5)
    st = enter(g)
    st.cursor = slot_of(g, "ammo")
    g.lan._uid = 900
    key(st, pygame.K_x)
    kinds = [k for k, _ in fake.events]
    check("房主本地丢弃会广播 inew", "inew" in kinds, kinds)
    kw = dict(fake.events[[k for k, _ in fake.events].index("inew")][1])
    check("uid 已分配且与掉落物一致", kw.get("uid") == 900 and g.items[-1].net_uid == 900,
          (kw.get("uid"), getattr(g.items[-1], "net_uid", None)))
    check("广播带物品 id / 数量 / 坐标",
          kw.get("iid") == "ammo" and kw.get("amt") == 1
          and isinstance(kw.get("x"), float) and isinstance(kw.get("y"), float), kw)

    print("[6] 联机客户端：本机生成 + 通告房主（掉落物不再房主权威）")
    fake_cli = FakeClient()
    g.lan.host, g.lan.client = None, fake_cli
    g.lan.in_game = True
    g.lan.host_zone = ""              # 和房主同图（split_world = False）
    g.lan.net_items.clear()
    g.items.clear()
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("radaway", 4)
    st = enter(g)
    st.cursor = slot_of(g, "radaway")
    key(st, pygame.K_x, mod=pygame.KMOD_LSHIFT)
    check("客户端本地立刻生成掉落物", len(g.items) == 1, len(g.items))
    if g.items:
        d = g.items[0]
        check("掉落物 id / 数量正确", d.item_id == "radaway" and d.amount == 4,
              (d.item_id, d.amount))
        check("客机只拿负 uid（不与房主正 uid 撞号）",
              int(getattr(d, "net_uid", 0)) < 0, getattr(d, "net_uid", None))
        check("本地掉落物已登记进 net_items",
              g.lan.net_items.get(getattr(d, "net_uid", 0)) is d, list(g.lan.net_items))
    check("同时通告房主一次", len(fake_cli.sent) == 1, fake_cli.sent)
    if fake_cli.sent:
        iid, amt, dx, dy, uid = fake_cli.sent[0]
        check("通告里带 id / 数量 / 坐标 / 编号",
              iid == "radaway" and amt == 4 and uid < 0
              and abs(dx - g.items[0].x) < 1e-3 and abs(dy - g.items[0].y) < 1e-3,
              fake_cli.sent[0])
    check("客户端背包照常扣减", g.inventory.count("radaway") == 0,
          g.inventory.count("radaway"))
    # 分图探索：本地生成但不发包
    fake_cli.sent.clear()
    g.items.clear()
    g.lan.host_zone = "another_region"   # 分图：本端自己权威
    g.inventory.add("radaway", 2)
    st.cursor = slot_of(g, "radaway")
    key(st, pygame.K_x)
    check("分图时本地照丢、不打扰房主",
          len(g.items) == 1 and not fake_cli.sent, (len(g.items), fake_cli.sent))
    g.lan.host_zone = ""

    print("[7] 房主处理客机通告（只做镜像）")
    g.lan.host, g.lan.client = fake, None
    g.items.clear()
    fake.events.clear()
    g.lan.net_items.clear()
    real_peers = g.lan.peers
    n = type("Peer", (), {})()
    n.x, n.y, n.region = 300.0, 400.0, (g.region_mgr.current_id or "")
    g.lan.peers = {"p2": n}
    g.lan._uid = 500
    g.lan._on_peer_drop("p2", {"iid": "medkit", "amt": 999, "x": 320.0, "y": 410.0,
                               "u": -200001})
    check("通告被受理并生成镜像", len(g.items) == 1, len(g.items))
    if g.items:
        d = g.items[0]
        check("镜像沿用客机给的负 uid", d.net_uid == -200001, d.net_uid)
        check("位置用客机上报的落点（在合理距离内）",
              abs(d.x - 320.0) < 1e-6 and abs(d.y - 410.0) < 1e-6, (d.x, d.y))
        check("数量被夹到堆叠上限", d.amount == 10, d.amount)
        check("房主也广播 inew 让其他队友看见",
              any(k == "inew" for k, _ in fake.events), [k for k, _ in fake.events])
        kw = dict(fake.events[[k for k, _ in fake.events].index("inew")][1])
        check("广播沿用同一个 uid", kw.get("uid") == -200001, kw.get("uid"))
    # 位置离本体太远 → 退回房主记录的坐标
    g.items.clear()
    g.lan._on_peer_drop("p2", {"iid": "medkit", "amt": 1, "x": 5000.0, "y": 5000.0,
                               "u": -200002})
    if g.items:
        d = g.items[0]
        check("离谱坐标退回房主记录的玩家位置",
              abs(d.x - 300.0) < 1e-6 and abs(d.y - 400.0) < 1e-6, (d.x, d.y))
    else:
        check("离谱坐标退回房主记录的玩家位置", False, "没生成")
    before = len(g.items)
    g.lan._on_peer_drop("p2", {"iid": "medkit", "amt": 1, "u": -200002})
    check("同一 uid 再来一次不重复生成", len(g.items) == before, len(g.items))
    before = len(g.items)
    g.lan._on_peer_drop("p2", {"iid": "keycard_a", "amt": 1})
    check("客机想丢钥匙卡 → 忽略", len(g.items) == before, len(g.items))
    g.lan._on_peer_drop("p2", {"iid": "no_such_item", "amt": 1})
    check("未知物品 id → 忽略", len(g.items) == before, len(g.items))
    n.region = "somewhere_else"
    g.lan._on_peer_drop("p2", {"iid": "medkit", "amt": 1})
    check("不同区域的通告不结算", len(g.items) == before, len(g.items))
    g.lan.peers = real_peers
    g.lan.host, g.lan.client = real_host, real_client
    g.lan.in_game = False

    print("[9] WORLD 全量不冲掉本机刚丢的掉落物")
    from src.net import sync as NetSync  # noqa: E402
    g.lan.host, g.lan.client = None, fake_cli
    g.lan.in_game = True
    g.lan.host_zone = ""
    g.items.clear()
    g.lan.net_items.clear()
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("radaway", 2)
    st = enter(g)
    st.cursor = slot_of(g, "radaway")
    key(st, pygame.K_x)
    check("客机本地有 1 个掉落物", len(g.items) == 1, len(g.items))
    my_uid = getattr(g.items[0], "net_uid", 0)
    # 房主的 WORLD 全量里还没有它（客机刚丢、房主快照未到）
    pkt = NetSync.world(g.region_mgr.current_id or "", [], NetSync.pack_items([]))
    g.lan._apply_world(pkt)
    check("空 WORLD 过后本机掉落物还在", len(g.items) == 1, len(g.items))
    check("uid 未被重置", getattr(g.items[0], "net_uid", 0) == my_uid,
          getattr(g.items[0], "net_uid", 0))
    check("仍在 net_items 里（可被拾取结算）", my_uid in g.lan.net_items,
          list(g.lan.net_items))
    # 房主收录后再来一次 WORLD：以快照为准，不重复
    pkt2 = NetSync.world(g.region_mgr.current_id or "", [],
                         NetSync.pack_items([(my_uid, "radaway", 2,
                                              g.items[0].x, g.items[0].y)]))
    g.lan._apply_world(pkt2)
    check("房主收录后不重复生成", len(g.items) == 1, len(g.items))
    check("快照接管后数量以房主为准", g.items[0].amount == 2, g.items[0].amount)
    g.lan.host, g.lan.client = real_host, real_client
    g.lan.in_game = False

    print("[10] 界面热区与鼠标")
    g.items.clear()
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("scrap", 4)
    st = enter(g)
    st.cursor = slot_of(g, "scrap")
    st.draw(g.screen)
    kinds = [k for _, k, _ in st._zones]
    check("格子都在热区里", kinds.count("slot") == g.inventory.capacity,
          kinds.count("slot"))
    check("有「丢弃 1 个」按钮", "drop1" in kinds, kinds[-4:])
    check("有「丢整叠」按钮", "dropall" in kinds, kinds[-4:])
    btn = next((r for r, k, _ in st._zones if k == "drop1"), None)
    st.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=btn.center))
    check("点按钮丢掉 1 个", g.inventory.count("scrap") == 3 and len(g.items) == 1,
          (g.inventory.count("scrap"), len(g.items)))
    st.draw(g.screen)
    btn = next((r for r, k, _ in st._zones if k == "dropall"), None)
    st.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=btn.center))
    check("点「丢整叠」把余下 3 个丢光", g.inventory.count("scrap") == 0,
          g.inventory.count("scrap"))
    # 点格子选中
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("medkit", 1)
    g.inventory.add("radaway", 1)
    st.draw(g.screen)
    cell = next(r for r, k, v in st._zones if k == "slot" and v == 1)
    st.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=cell.center))
    check("点格子切换光标", st.cursor == 1, st.cursor)
    # 悬停
    st.handle_event(pygame.event.Event(pygame.MOUSEMOTION, pos=cell.center, rel=(0, 0),
                                       buttons=(0, 0, 0)))
    check("鼠标移上去记录 hover", st._hover == ("slot", 1), st._hover)
    # 滚轮
    st.cursor = 0
    st.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, y=-1, x=0))
    check("滚轮下移一格（跨行 = cols）", st.cursor == st.cols, st.cursor)

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  失败:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

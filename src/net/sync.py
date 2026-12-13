"""对局内同步内核（第三、四阶段）。

职责只有三件事，别往里塞业务：

1. **快照编解码**：把「全员状态 + 敌人状态」压成短键数组（`ps` / `es`），
   坐标一律保留 1 位小数、血量取整。15 Hz × 30 只怪 ≈ 12 KB/s，
   百兆局域网下连零头都算不上。
2. **远端插值**：收到的新坐标只写进 `tx/ty`，每帧用指数插值逼近，
   避免「瞬移 / 鬼畜」。差值超过 `snap_distance` 时直接硬切（开局、换区、
   断线重连后的第一帧）。
3. **节奏控制**：高频包（坐标）与低频包（血量弹药）分开计时，
   低频包只在数值真的变了才发 —— 这是「高低频分离」的落地点。

**约定**：所有解析函数都不信任网络输入，坏字段一律回退到默认值，绝不抛异常。
"""

import time

from src.net import protocol as P

# 敌人状态编码（压成一个字节，别在快照里塞字符串）
S_IDLE = 0
S_CHASE = 1
S_ATTACK = 2
S_DEAD = 3
_STATE_CODE = {"idle": S_IDLE, "patrol": S_IDLE, "chase": S_CHASE,
               "attack": S_ATTACK, "dead": S_DEAD}
_STATE_NAME = {S_IDLE: "patrol", S_CHASE: "chase", S_ATTACK: "attack", S_DEAD: "dead"}


def state_code(name):
    return _STATE_CODE.get(name, S_IDLE)


def state_name(code):
    return _STATE_NAME.get(int(code) if isinstance(code, (int, float)) else 0, "patrol")


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


class SyncRate:
    """固定间隔触发器：累加 dt，到点返回 True 并扣掉一个周期。

    不用 `time.monotonic()` 做节拍，是为了让「模拟时间」与「真实时间」
    彻底分开 —— 暂停/掉帧时不会突然连发一堆包。
    """

    __slots__ = ("interval", "acc")

    def __init__(self, hz):
        self.interval = 1.0 / max(0.1, float(hz))
        self.acc = 0.0

    def tick(self, dt):
        self.acc += dt
        if self.acc >= self.interval:
            self.acc -= self.interval
            # 长时间卡顿（切后台）后不要一次补发几十个包
            if self.acc > self.interval * 3:
                self.acc = 0.0
            return True
        return False


class NetPlayer:
    """远端玩家的网络侧状态（不含渲染，渲染在 entities/remote_player.py）。

    坐标分 `x/y`（当前显示）与 `tx/ty`（最新收到的目标）两份，
    `step()` 把前者推向前者，这是所有平滑的来源。
    """

    __slots__ = ("pid", "slot", "name", "color", "is_host",
                 "x", "y", "tx", "ty", "aim", "taim",
                 "hp", "max_hp", "rad", "ammo", "reserve",
                 "alive", "moving", "shoot_timer", "region", "weapon",
                 "last_seen", "aim_speed")

    def __init__(self, pid, slot, name, color, is_host=False, max_hp=100.0):
        self.pid = pid
        self.slot = slot
        self.name = name
        self.color = tuple(color)
        self.is_host = is_host
        self.x = self.y = 0.0
        self.tx = self.ty = None       # None = 还没有收到任何位置
        self.aim = 0.0
        self.taim = 0.0
        self.hp = float(max_hp)
        self.max_hp = float(max_hp)
        self.rad = 0.0
        self.ammo = 0
        self.reserve = 0
        self.alive = True
        self.moving = False
        self.shoot_timer = 0.0
        self.region = ""
        self.weapon = ""
        self.last_seen = time.monotonic()
        self.aim_speed = 18.0

    # ------------------------------------------------------------ 网络输入
    def apply_row(self, row):
        """吃一行快照：[pid, x, y, aim, hp, rad, ammo, mag, alive, moving, wpn, reg]。"""
        if not isinstance(row, (list, tuple)) or len(row) < 8:
            return
        x, y = _f(row[1]), _f(row[2])
        if self.tx is None:
            self.x, self.y = x, y
        self.tx, self.ty = x, y
        self.taim = _f(row[3])
        self.hp = _f(row[4], self.hp)
        self.rad = _f(row[5], self.rad)
        self.ammo = _i(row[6], self.ammo)
        self.reserve = _i(row[7], self.reserve)
        if len(row) > 8:
            self.alive = bool(row[8])
        if len(row) > 9:
            self.moving = bool(row[9])
        if len(row) > 10 and row[10]:
            self.weapon = str(row[10])
        if len(row) > 11:
            self.region = str(row[11] or "")
        self.last_seen = time.monotonic()

    def drop_position(self):
        """丢掉插值目标：换了地图以后再回来，不要从上一张图的坐标滑过来。"""
        self.tx = self.ty = None

    def set_vitals(self, hp=None, rad=None, ammo=None, reserve=None, alive=None,
                   weapon=None):
        if hp is not None:
            self.hp = max(0.0, _f(hp, self.hp))
        if rad is not None:
            self.rad = max(0.0, _f(rad, self.rad))
        if ammo is not None:
            self.ammo = _i(ammo, self.ammo)
        if reserve is not None:
            self.reserve = _i(reserve, self.reserve)
        if alive is not None:
            self.alive = bool(alive)
        if weapon:
            self.weapon = str(weapon)

    # ------------------------------------------------------------ 每帧推进
    def step(self, dt, rate=14.0, snap_dist=420.0):
        """指数插值。返回本帧位移（供渲染层判断「在不在走」）。"""
        if self.tx is None:
            return 0.0
        dx = self.tx - self.x
        dy = self.ty - self.y
        dist = (dx * dx + dy * dy) ** 0.5
        if dist > snap_dist:
            self.x, self.y = self.tx, self.ty
        elif dist > 0.01:
            k = 1.0 - pow(0.5, dt * rate)      # 帧率无关
            self.x += dx * k
            self.y += dy * k
        # 朝向按最短弧插值（跨 ±π 时不会绕一圈）
        diff = (self.taim - self.aim + 3.141592653589793) % 6.283185307179586 - 3.141592653589793
        if abs(diff) > 0.001:
            self.aim += diff * (1.0 - pow(0.5, dt * 22.0))
        if self.shoot_timer > 0:
            self.shoot_timer = max(0.0, self.shoot_timer - dt)
        if abs(dist) > 0.6:
            self.moving = True
        return dist


# ---------------------------------------------------------------- 打包
def pack_players(rows):
    """rows: [(pid, x, y, aim, hp, rad, ammo, mag, alive, moving, weapon, region)]
    → 短数组。

    **第 10/11 位是后加的**（武器 / 所在区域）：老调用方只给 10 个字段也能跑，
    缺省补空串。区域字段是「分图探索」的关键 —— 客户端靠它判断某个队友
    和自己是不是同一张图，不同图的行只用来刷队友面板的血量/弹药，坐标不采信。
    """
    out = []
    for r in rows:
        (pid, x, y, aim, hp, rad, ammo, mag, alive, moving) = tuple(r[:10])
        weapon = str(r[10] or "") if len(r) > 10 else ""
        region = str(r[11] or "") if len(r) > 11 else ""
        out.append([pid, round(float(x), 1), round(float(y), 1),
                    round(float(aim), 2), int(hp), int(rad),
                    int(ammo), int(mag), 1 if alive else 0, 1 if moving else 0,
                    weapon, region])
    return out


def pack_enemies(enemies):
    """enemies: [(nid, x, y, facing, hp, state_code)] → 短数组。"""
    return [[int(nid), round(float(x), 1), round(float(y), 1),
             round(float(a), 2), int(hp), int(st)]
            for (nid, x, y, a, hp, st) in enemies]


def pack_items(items):
    """items: [(uid, item_id, amount, x, y)]。"""
    return [[int(uid), str(iid), int(amount), round(float(x), 1), round(float(y), 1)]
            for (uid, iid, amount, x, y) in items]


def snapshot(seq, region, players, enemies, items=None, tz=None):
    """`reg` = 房主当前所在区域；`tz` = 队伍已推进到的最远区域（分图探索用）。"""
    pkt = {"t": P.PKT_SNAPSHOT, "s": int(seq), "reg": region,
           "ps": players, "es": enemies}
    if items:
        pkt["it"] = items
    if tz:
        pkt["tz"] = tz
    return pkt


def world(region, enemies, items, tz=None):
    pkt = {"t": P.PKT_WORLD, "reg": region, "es": enemies, "it": items}
    if tz:
        pkt["tz"] = tz
    return pkt


def event(kind, **kw):
    pkt = {"t": P.PKT_EVENT, "k": kind}
    pkt.update(kw)
    return pkt


# ---------------------------------------------------------------- 解包
def read_rows(pkt, key):
    rows = pkt.get(key)
    return rows if isinstance(rows, list) else []


def read_enemy_row(row):
    """[nid, x, y, aim, hp, state] → dict 或 None。"""
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        return None
    return {"nid": _i(row[0]), "x": _f(row[1]), "y": _f(row[2]),
            "aim": _f(row[3]), "hp": _f(row[4]), "state": _i(row[5], S_IDLE)}


def read_world_enemy(row):
    """WORLD 包里的敌人：[nid, type, eid, x, y, aim, hp]。"""
    if not isinstance(row, (list, tuple)) or len(row) < 7:
        return None
    return {"nid": _i(row[0]), "type": str(row[1]), "eid": str(row[2]),
            "x": _f(row[3]), "y": _f(row[4]), "aim": _f(row[5]), "hp": _f(row[6])}


def read_item_row(row):
    if not isinstance(row, (list, tuple)) or len(row) < 5:
        return None
    return {"uid": _i(row[0]), "iid": str(row[1]), "amount": max(1, _i(row[2], 1)),
            "x": _f(row[3]), "y": _f(row[4])}

"""区域 Tilemap 生成器。

关键设计（M8 → M13 共用）：
  - collision_layer：二维布尔，True = 真实墙体。**小地图只读这一层**。
  - decor_layer：二维 int，装饰/地形视觉 id。**不参与碰撞，不上小地图**。
  - 出入口（doors）：区域间切换点。走上去触发切区。
  - 战争迷雾（explored）：由游戏运行时维护，供小地图渲染。

生成方式为程序化（房间 + 走廊 + 柱体 + 管道装饰），保证确定性（固定 seed）。
"""

import json
import math
import os
import random
import zlib

from src.core.paths import data_dir

TILE = 32


def stable_seed(text):
    """跨进程稳定的种子（内置 hash() 受 PYTHONHASHSEED 影响会变，不能用）。"""
    return zlib.crc32(str(text).encode("utf-8")) & 0x7FFFFFFF

_DATA_DIR = data_dir()
_ZONE_CFG_CACHE = None
_WATER_CFG_CACHE = None


def _water_cfg():
    """加载 data/water.json（核污染水地形配置，缓存）。"""
    global _WATER_CFG_CACHE
    if _WATER_CFG_CACHE is None:
        try:
            with open(os.path.join(_DATA_DIR, "water.json"), "r", encoding="utf-8") as f:
                _WATER_CFG_CACHE = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"[RegionBuilder] 无法读取 water.json: {e}")
            _WATER_CFG_CACHE = {}
    return _WATER_CFG_CACHE


def _zone_cfg():
    """加载 data/radiation_zones.json（缓存，避免每次建区都读盘）。"""
    global _ZONE_CFG_CACHE
    if _ZONE_CFG_CACHE is None:
        try:
            with open(os.path.join(_DATA_DIR, "radiation_zones.json"), "r", encoding="utf-8") as f:
                _ZONE_CFG_CACHE = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"[RegionBuilder] 无法读取 radiation_zones.json: {e}")
            _ZONE_CFG_CACHE = {}
    return _ZONE_CFG_CACHE

# 装饰层 id（不参与碰撞）
DECOR_NONE = 0
DECOR_PIPE = 1
DECOR_GRATE = 2
DECOR_STAIN = 3
DECOR_CABLE = 4

# ---------------------------------------------------------------- 图块 id
# 与 data/tiles.json 保持一致（由 tools/generate_tiles.py 生成）
T_FLOOR_CONCRETE = 1
T_FLOOR_METAL = 2
T_FLOOR_SAND = 3
T_FLOOR_PIPES = 4
T_WALL_CONCRETE = 5
T_WALL_RUST = 6
T_WALL_GLASS = 7
T_DECAL_OOZE = 8
T_DECAL_VINES = 9
T_OBJ_BARREL = 10
T_OBJ_TERMINAL = 11
T_DOOR_SECURITY = 12
T_DOOR_PIPE = 13
T_DECAL_CRACK = 14
T_DECAL_BLOOD = 15
T_DECAL_RUST = 16
T_DECAL_PAPER = 17
T_OBJ_VENT = 18
T_OBJ_LAMP = 19
T_WALL_GRAFFITI = 20
T_WATER_CONTAM = 21   # 核污染水（可涉水通过，脚下持续增污）

# 区域 → (地板图块, 墙壁图块)。缺省按辐射等级兜底。
REGION_TILES = {
    "pipe_entrance": (T_FLOOR_CONCRETE, T_WALL_CONCRETE),
    "coolant_channel": (T_FLOOR_PIPES, T_WALL_RUST),
    "abandoned_quarters": (T_FLOOR_CONCRETE, T_WALL_CONCRETE),
    "turbine_hall": (T_FLOOR_METAL, T_WALL_RUST),
    "substation": (T_FLOOR_METAL, T_WALL_CONCRETE),
    "greenhouse_dome": (T_FLOOR_SAND, T_WALL_GLASS),
    "waste_storage": (T_FLOOR_CONCRETE, T_WALL_RUST),
    "underground_lab": (T_FLOOR_METAL, T_WALL_GLASS),
    "maintenance_tunnels": (T_FLOOR_PIPES, T_WALL_RUST),
    "reactor_ring": (T_FLOOR_METAL, T_WALL_CONCRETE),
    "control_rod_loop": (T_FLOOR_PIPES, T_WALL_RUST),
    "control_lobby": (T_FLOOR_CONCRETE, T_WALL_CONCRETE),
    "reactor_core": (T_FLOOR_METAL, T_WALL_GLASS),
}
LEVEL_TILES = {
    "safe": (T_FLOOR_CONCRETE, T_WALL_CONCRETE),
    "low": (T_FLOOR_CONCRETE, T_WALL_CONCRETE),
    "medium": (T_FLOOR_METAL, T_WALL_RUST),
    "high": (T_FLOOR_PIPES, T_WALL_RUST),
    "extreme": (T_FLOOR_METAL, T_WALL_GLASS),
}


def _theme_tiles(region):
    if region["id"] in REGION_TILES:
        return REGION_TILES[region["id"]]
    return LEVEL_TILES.get(region.get("radiation", "low"), (T_FLOOR_CONCRETE, T_WALL_CONCRETE))


# ---------------------------------------------------------------------------
# 规则房间式布局（工整地图）
# ---------------------------------------------------------------------------
# 核电站内部是规整的房间阵列 + 直线走廊，因此不使用随机短墙 / 散落柱体。
# 每个房间占据一个「模数块」（默认 14×14 格）；相邻块按概率**整段**合并成大厅，
# 未合并的隔墙在正中开 3 格门；另有横 + 纵两条 3 格宽主走廊贯穿全区。
_ROOM_CFG = {
    "default":             {"module": 14, "merge_h": 0.35, "merge_v": 0.30},
    "pipe_entrance":       {"module": 13, "merge_h": 0.18, "merge_v": 0.14},
    "coolant_channel":     {"module": 15, "merge_h": 0.22, "merge_v": 0.12},
    "abandoned_quarters":  {"module": 12, "merge_h": 0.55, "merge_v": 0.45},
    "turbine_hall":        {"module": 17, "merge_h": 0.62, "merge_v": 0.55},
    "substation":          {"module": 13, "merge_h": 0.35, "merge_v": 0.30},
    "greenhouse_dome":     {"module": 15, "merge_h": 0.55, "merge_v": 0.50},
    "waste_storage":       {"module": 14, "merge_h": 0.30, "merge_v": 0.25},
    "underground_lab":     {"module": 13, "merge_h": 0.45, "merge_v": 0.40},
    "maintenance_tunnels": {"module": 12, "merge_h": 0.18, "merge_v": 0.14},
    "reactor_ring":        {"module": 17, "merge_h": 0.60, "merge_v": 0.55},
    "control_rod_loop":    {"module": 14, "merge_h": 0.40, "merge_v": 0.35},
    "control_lobby":       {"module": 12, "merge_h": 0.45, "merge_v": 0.35},
}


def _union_find(n):
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    return find, union


def _build_room_layout(region, rng, cols, rows, collision):
    """规则房间阵列 + 直线走廊（工整地图，替代随机短墙与散落柱体）。

    返回 (rooms, corridor_rows)：
      rooms         — 每个房间的内部矩形 (x0, y0, x1, y1)（不含墙）
      corridor_rows — 横向主走廊占用的行（供出入口 / 水渠 / 家具排布对齐）
    """
    cfg = dict(_ROOM_CFG["default"])
    cfg.update(_ROOM_CFG.get(region["id"], {}))
    m = int(cfg.get("module", 14))
    m = max(9, min(m, min(cols, rows) - 8))

    xs = list(range(m, cols - 2, m))          # 竖向墙线
    ys = list(range(m, rows - 2, m))          # 横向墙线
    nx, ny = len(xs) + 1, len(ys) + 1         # 模数块数量
    xb = [0] + xs + [cols - 1]                # 块边界坐标
    yb = [0] + ys + [rows - 1]

    # 1) 铺满所有隔墙（笔直、对齐）
    for x in xs:
        for y in range(1, rows - 1):
            collision[y][x] = True
    for y in ys:
        for x in range(1, cols - 1):
            collision[y][x] = True

    find, union = _union_find(nx * ny)

    def idx(i, j):
        return j * nx + i

    # 2) 整段合并：整条共享墙拆除 → 形成大厂房（房间大小因此有明显差异）
    for j, y in enumerate(ys):
        for i in range(nx):
            if rng.random() < float(cfg.get("merge_h", 0.35)):
                for x in range(xb[i] + 1, xb[i + 1]):
                    collision[y][x] = False
                union(idx(i, j), idx(i, j + 1))
    for i, x in enumerate(xs):
        for j in range(ny):
            if rng.random() < float(cfg.get("merge_v", 0.30)):
                for y in range(yb[j] + 1, yb[j + 1]):
                    collision[y][x] = False
                union(idx(i, j), idx(i + 1, j))

    # 合并结果 → 房间矩形（柱体与家具都以此为据）
    groups = {}
    for j in range(ny):
        for i in range(nx):
            groups.setdefault(find(idx(i, j)), []).append((i, j))
    rooms = []
    for cells_ in groups.values():
        i0 = min(c[0] for c in cells_)
        i1 = max(c[0] for c in cells_)
        j0 = min(c[1] for c in cells_)
        j1 = max(c[1] for c in cells_)
        rooms.append((xb[i0] + 1, yb[j0] + 1, xb[i1 + 1] - 1, yb[j1 + 1] - 1))

    # 3) 未合并的隔墙：在墙段正中开 3 格门（逐间连通，门的样式统一）
    for j, y in enumerate(ys):
        for i in range(nx):
            if find(idx(i, j)) == find(idx(i, j + 1)):
                continue
            cx = (xb[i] + xb[i + 1]) // 2
            for x in (cx - 1, cx, cx + 1):
                if 1 <= x < cols - 1:
                    collision[y][x] = False
    for i, x in enumerate(xs):
        for j in range(ny):
            if find(idx(i, j)) == find(idx(i + 1, j)):
                continue
            cy = (yb[j] + yb[j + 1]) // 2
            for y in (cy - 1, cy, cy + 1):
                if 1 <= y < rows - 1:
                    collision[y][x] = False

    # 4) 主走廊：横 + 纵各 3 格宽，贯穿全区（工整十字廊道，两个方向都直达外墙）
    corridor_rows = set()
    if ys:
        yc = ys[len(ys) // 2]
        for y in (yc - 1, yc, yc + 1):
            if 1 <= y < rows - 1:
                for x in range(1, cols - 1):
                    collision[y][x] = False
                corridor_rows.add(y)
    else:
        mid = rows // 2
        for y in (mid - 1, mid, mid + 1):
            for x in range(1, cols - 1):
                collision[y][x] = False
            corridor_rows.add(y)
    if xs:
        xc = xs[len(xs) // 2]
        for x in (xc - 1, xc, xc + 1):
            if 1 <= x < cols - 1:
                for y in range(1, rows - 1):
                    collision[y][x] = False

    # 5) 柱体：仅**大房间**（面积 ≥ 2 个模数块）内部按 8 格间距规则布柱。
    #    单格柱体不会切断任何 ≥3 格宽通道，只增加厂房的规整感；小房间不布柱以免显得杂。
    m_area = m * m
    big_rooms = [r for r in rooms if (r[2] - r[0] + 1) * (r[3] - r[1] + 1) >= 2 * m_area]
    if big_rooms:
        for (rx0, ry0, rx1, ry1) in big_rooms:
            for py in range(ry0 + 3, ry1 - 2, 8):
                for px in range(rx0 + 3, rx1 - 2, 8):
                    if px <= 1 or py <= 1 or px >= cols - 2 or py >= rows - 2:
                        continue
                    if collision[py][px]:
                        continue
                    if any(collision[py + dy][px + dx]
                           for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                        continue
                    collision[py][px] = True
    return rooms, corridor_rows


def _open_cells(collision, cols, rows, r=2):
    """房间内部开阔格（以该格为中心 r 半径内全部可走）。

    用于放置刷点 / 机关 / 物件：避免贴在墙角或柱边，保持地图观感工整。
    """
    cells = []
    for y in range(r + 1, rows - r - 1):
        for x in range(r + 1, cols - r - 1):
            if collision[y][x]:
                continue
            ok = True
            for dy in range(-r, r + 1):
                row = collision[y + dy]
                for dx in range(-r, r + 1):
                    if row[x + dx]:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                cells.append((x, y))
    return cells


def build_region(region, seed=None, prev_id=None):
    """根据区域定义生成 Tilemap 数据字典。

    prev_id: 序列中前一个区域的 id（用于生成「返回上一区域」的门）。
    """
    rng = random.Random(seed if seed is not None else stable_seed(region["id"]))
    cols, rows = region["w"], region["h"]
    collision = [[False] * cols for _ in range(rows)]
    decor = [[DECOR_NONE] * cols for _ in range(rows)]

    # 外墙
    for x in range(cols):
        collision[0][x] = True
        collision[rows - 1][x] = True
    for y in range(rows):
        collision[y][0] = True
        collision[y][cols - 1] = True

    # 内部结构：规则房间阵列 + 直线走廊（反应堆核心区使用定制的两室布局）
    rooms, corridor_rows = [], set()
    if region["id"] not in ("reactor_core", "training_sim", "arena"):
        rooms, corridor_rows = _build_room_layout(region, rng, cols, rows, collision)

    # 装饰层（不影响碰撞）：沿墙脚的管道/格栅等，少量点缀
    for _ in range(cols * rows // 40):
        x = rng.randint(1, cols - 2)
        y = rng.randint(1, rows - 2)
        if not collision[y][x]:
            decor[y][x] = rng.choice([DECOR_PIPE, DECOR_GRATE, DECOR_STAIN, DECOR_CABLE])

    # 出入口（对齐到主走廊行，保证门后就是笔直通道）
    doors = []
    if region.get("tutorial"):
        sx, sy = 3, rows // 2
    elif region["id"] == "reactor_core":
        sx, sy = 3, rows - 7        # 入口/返回门在「控制室」左墙（玩家在控制室活动）
    else:
        sy = min(corridor_rows) if corridor_rows else rows // 2
        sy = max(2, min(rows - 3, sy))
        sx = 3
    ex, ey = cols - 4, sy           # 出口点（右侧，同走廊行）
    if region.get("tutorial"):
        pass                        # 训练舱不设入口/返回门，只有右侧出口（结束模拟 → 实战首关）
    elif prev_id:
        # 左侧门 = 返回上一区域（按 E 触发）
        doors.append({"kind": "back", "cx": sx, "cy": sy,
                      "target": prev_id, "tile": T_DOOR_PIPE})
    else:
        doors.append({"kind": "entry", "cx": sx, "cy": sy, "tile": T_DOOR_PIPE})
    if region.get("exit"):
        doors.append({"kind": "exit", "cx": ex, "cy": ey,
                      "target": region["exit"], "tile": T_DOOR_SECURITY})
    if region.get("arena"):
        doors = []                  # 集结区没有门：何时离开由房主统一决定
        sx, sy = cols // 2, rows // 2
        ex, ey = cols // 2, rows // 2

    # 反应堆核心区：固定两室布局（核心室 + 控制室、观察窗、长控制面板）
    reactor_layout = None
    if region["id"] == "reactor_core":
        reactor_layout = _apply_reactor_layout(region, rng, cols, rows, collision)

    # 冷却液室：固定布局（左泵房 / 右储液罐 / 下方长控制面板）
    coolant_layout = None
    if region["id"] == "cooling_room":
        coolant_layout = _apply_coolant_layout(region, rng, cols, rows, collision)

    # 训练模拟舱（教学关）：开阔大厅 + 方柱，无房间隔墙
    training_layout = None
    if region.get("tutorial"):
        training_layout = _apply_training_layout(region, rng, cols, rows, collision)

    # 集结区（联机准备阶段）：大空场 + 对称掩体，无辐射无敌人
    arena_layout = None
    if region.get("arena"):
        arena_layout = _apply_arena_layout(region, rng, cols, rows, collision)

    # 核污染水（仅少数区域：笔直水渠 + 规则矩形水槽）
    water_cells = _build_water(region, rng, cols, rows, collision, doors,
                               corridor_rows, rooms)

    # 辐射区（不规则多边形，按等级散布；核心区/冷却液室为固定源）
    if reactor_layout:
        radiation_zones = reactor_layout["zones"]
    elif coolant_layout is not None:
        radiation_zones = coolant_layout["zones"]      # 冷却液室：无辐射（空列表）
    elif training_layout is not None:
        radiation_zones = training_layout["zones"]     # 训练舱：一个演示用辐射源
    elif arena_layout is not None:
        radiation_zones = []                           # 集结区：完全没有辐射
    else:
        radiation_zones = _build_zones(region, rng, cols, rows, collision)
    # 敌人刷点 / 机关位置 / 净化点 / NPC 刷点（均取房间内部开阔格）
    enemy_spawns = _build_enemy_spawns(region, rng, cols, rows, collision, sx, sy)
    puzzle_spawns = _build_puzzle_spawns(region, rng, cols, rows, collision, sx, sy)
    if region.get("arena"):
        purifiers, npc_spawns, puzzle_spawns = [], [], []
    else:
        purifiers = _build_purifiers(region, rng, cols, rows, collision, sx, sy)
        npc_spawns = _build_npc_spawns(region, rng, cols, rows, collision, sx, sy)
    # 反应堆终端（M12：仅核心区域）
    reactor_terminal = _build_reactor_terminal(region, rng, cols, rows, collision)
    # 分层图块（Ground / Decal / Object）+ 房间家具（成排桌台/应急灯）
    ground_layer, decal_layer, object_layer = _build_layers(
        region, rng, cols, rows, collision, doors, rooms)
    # 覆盖核污染水：把水格的地板换成水面图块，并清除其上的装饰/物件
    for (x, y) in water_cells:
        ground_layer[y][x] = T_WATER_CONTAM
        decal_layer[y][x] = 0
        object_layer[y][x] = 0

    # 反应堆核心区：观察窗玻璃 + 分隔墙 + 控制面板物件排
    if reactor_layout:
        for (x, y) in reactor_layout["window_cells"]:
            ground_layer[y][x] = T_WALL_GLASS
        for (x, y) in reactor_layout["divider_cells"]:
            ground_layer[y][x] = T_WALL_CONCRETE
        for (x, y) in reactor_layout["panel_cells"]:
            object_layer[y][x] = T_OBJ_TERMINAL

    # 冷却液室：泵房 / 储液罐 分隔墙 + 长控制面板物件排
    if coolant_layout:
        for (x, y) in coolant_layout["divider_cells"]:
            ground_layer[y][x] = T_WALL_CONCRETE
        for (x, y) in coolant_layout["panel_cells"]:
            object_layer[y][x] = T_OBJ_TERMINAL

    # 训练模拟舱：支撑柱（碰撞已在布局阶段写入）
    if training_layout:
        for (x, y) in training_layout["divider_cells"]:
            ground_layer[y][x] = T_WALL_CONCRETE

    # 集结区：掩体块 + 中央集结台
    if arena_layout:
        for (x, y) in arena_layout["divider_cells"]:
            ground_layer[y][x] = T_WALL_CONCRETE
        for (x, y) in arena_layout["panel_cells"]:
            decal_layer[y][x] = 0
            object_layer[y][x] = 0

    return {
        "id": region["id"],
        "name": region["name"],
        "tile_size": TILE,
        "cols": cols,
        "rows": rows,
        "collision": collision,
        "decor": decor,
        "ground_layer": ground_layer,
        "decal_layer": decal_layer,
        "object_layer": object_layer,
        "doors": doors,
        "radiation_zones": radiation_zones,
        "enemy_spawns": enemy_spawns,
        "puzzle_spawns": puzzle_spawns,
        "purifiers": purifiers,
        "npc_spawns": npc_spawns,
        "reactor_terminal": reactor_terminal,
        "observation_window": reactor_layout["observation_window"] if reactor_layout else None,
        "steel_door": reactor_layout.get("steel_door") if reactor_layout else None,
        "control_panel": (reactor_layout["control_panel"] if reactor_layout
                          else (coolant_layout["control_panel"] if coolant_layout else None)),
        "coolant_panel": coolant_layout["control_panel"] if coolant_layout else None,
        "coolant_pumps": coolant_layout["pump_spots"] if coolant_layout else None,
        "coolant_tanks": coolant_layout["tank_spots"] if coolant_layout else None,
        "boss_spawn": (reactor_layout["boss_spawn"] if reactor_layout
                       else (training_layout["boss_spawn"] if training_layout else None)),
        "theme": region.get("theme", [50, 60, 70]),
        "radiation": region.get("radiation", "low"),
        "level": region.get("level", 0),
        "entry": (sx, sy),
        "boss": region.get("boss"),
        "arena": bool(region.get("arena")),
    }


def _weighted_choice(rng, weights):
    """按权重随机取一个 key（weights: {key: 权重}）。"""
    items = [(k, v) for k, v in weights.items() if v > 0]
    if not items:
        return None
    total = sum(v for _, v in items)
    r = rng.random() * total
    acc = 0.0
    for k, v in items:
        acc += v
        if r <= acc:
            return k
    return items[-1][0]


# 装饰权重（地板：裂缝 / 血迹 / 锈迹 / 碎纸片 / 废液池 / 藤蔓）
_DECAL_BASE = {
    "crack": 0.30, "rust": 0.24, "blood": 0.14, "paper": 0.12,
    "ooze": 0.10, "vines": 0.10,
}
_DECAL_LEVEL = {
    "safe":    {"paper": 0.30, "crack": 0.30, "rust": 0.22, "blood": 0.04, "ooze": 0.02, "vines": 0.12},
    "low":     {"crack": 0.30, "rust": 0.24, "paper": 0.16, "blood": 0.08, "ooze": 0.08, "vines": 0.14},
    "medium":  {"rust": 0.28, "crack": 0.24, "ooze": 0.16, "vines": 0.16, "blood": 0.10, "paper": 0.06},
    "high":    {"blood": 0.26, "rust": 0.24, "ooze": 0.22, "crack": 0.16, "vines": 0.10, "paper": 0.02},
    "extreme": {"blood": 0.30, "ooze": 0.30, "rust": 0.20, "crack": 0.14, "vines": 0.06, "paper": 0.00},
}
# 个别区域的主题覆盖
_DECAL_REGION = {
    "greenhouse_dome": {"vines": 0.40, "ooze": 0.26, "crack": 0.14, "rust": 0.10, "blood": 0.06, "paper": 0.04},
    "abandoned_quarters": {"paper": 0.30, "crack": 0.24, "blood": 0.20, "rust": 0.16, "ooze": 0.05, "vines": 0.05},
    "underground_lab": {"crack": 0.28, "rust": 0.24, "paper": 0.18, "ooze": 0.16, "blood": 0.10, "vines": 0.04},
    "maintenance_tunnels": {"crack": 0.30, "rust": 0.28, "ooze": 0.18, "vines": 0.12, "blood": 0.08, "paper": 0.04},
    "reactor_core": {"blood": 0.26, "ooze": 0.28, "rust": 0.24, "crack": 0.16, "vines": 0.04, "paper": 0.02},
}
_DECAL_TILE = {
    "crack": T_DECAL_CRACK, "blood": T_DECAL_BLOOD, "rust": T_DECAL_RUST,
    "paper": T_DECAL_PAPER, "ooze": T_DECAL_OOZE, "vines": T_DECAL_VINES,
}

# 物件权重（辐射桶 / 破损终端 / 通风管 / 应急灯）
_OBJ_BASE = {"barrel": 0.34, "terminal": 0.26, "vent": 0.22, "lamp": 0.18}
_OBJ_LEVEL = {
    "safe":    {"vent": 0.34, "terminal": 0.30, "lamp": 0.24, "barrel": 0.12},
    "low":     {"vent": 0.28, "terminal": 0.26, "barrel": 0.24, "lamp": 0.22},
    "medium":  {"barrel": 0.34, "vent": 0.24, "terminal": 0.22, "lamp": 0.20},
    "high":    {"barrel": 0.42, "vent": 0.22, "terminal": 0.18, "lamp": 0.18},
    "extreme": {"barrel": 0.50, "vent": 0.20, "lamp": 0.18, "terminal": 0.12},
}
_OBJ_TILE = {
    "barrel": T_OBJ_BARREL, "terminal": T_OBJ_TERMINAL,
    "vent": T_OBJ_VENT, "lamp": T_OBJ_LAMP,
}


def _build_layers(region, rng, cols, rows, collision, doors, rooms=()):
    """生成三层图块：Ground（地板/墙壁）、Decal（污渍/血迹/裂缝/藤蔓）、Object（桶/终端/通风管/应急灯）。

    物件不再随机散布，而是按房间**成排**摆放（贴墙的桌台、等距的应急灯），
    让厂房内部看起来是「有人规划过的设施」而不是杂物堆。
    """
    floor_id, wall_id = _theme_tiles(region)
    ground = [[floor_id] * cols for _ in range(rows)]
    decal = [[0] * cols for _ in range(rows)]
    obj = [[0] * cols for _ in range(rows)]

    # Ground：墙体格铺墙图块（少量换成涂鸦墙），其余铺地板
    for y in range(rows):
        for x in range(cols):
            if collision[y][x]:
                ground[y][x] = T_WALL_GRAFFITI if rng.random() < 0.07 else wall_id
    # 门：进出口格铺门图块（覆盖地板）
    for d in doors:
        if 0 <= d["cy"] < rows and 0 <= d["cx"] < cols:
            ground[d["cy"]][d["cx"]] = d["tile"]

    free = _free_cells(collision, cols, rows)
    if not free:
        return ground, decal, obj

    rad = region.get("radiation", "low")
    decal_w = _DECAL_REGION.get(region["id"]) or _DECAL_LEVEL.get(rad, _DECAL_BASE)
    obj_w = _OBJ_LEVEL.get(rad, _OBJ_BASE)
    # 密度：辐射越高越脏；整体调低，避免地面显得杂乱
    decal_density = {"safe": 26, "low": 21, "medium": 17, "high": 14, "extreme": 12}[rad]
    obj_density = 90          # 物件随机散布大幅降低，改由房间家具排布

    for (x, y) in free:
        if ground[y][x] != floor_id:
            continue  # 跳过门格
        r = rng.random()
        if r < 1.0 / decal_density:
            key = _weighted_choice(rng, decal_w)
            if key:
                decal[y][x] = _DECAL_TILE[key]
        elif r < 1.0 / decal_density + 1.0 / obj_density:
            key = _weighted_choice(rng, obj_w)
            if key:
                obj[y][x] = _OBJ_TILE[key]

    # ---- 房间家具：成排桌台 + 等距应急灯 + 角落通风管（工整摆放） ----
    for (x0, y0, x1, y1) in rooms:
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if w < 6 or h < 6:
            continue
        style = rng.random()
        if style < 0.55:
            # 贴下墙内侧摆一排桌台（每 2 格一台，留过道）
            ry = y1 - 1
            for x in range(x0 + 1, x1, 2):
                if not collision[ry][x] and ground[ry][x] == floor_id:
                    obj[ry][x] = T_OBJ_TERMINAL
            if h >= 12:
                # 大房间再来一排（形成图里那种成排工位）
                ry2 = y1 - 1 - max(4, h // 3)
                if y0 < ry2 < y1 and not collision[ry2][x0 + 2]:
                    for x in range(x0 + 1, x1, 2):
                        if not collision[ry2][x] and ground[ry2][x] == floor_id:
                            obj[ry2][x] = T_OBJ_TERMINAL
        elif style < 0.78:
            # 贴左墙内摆一排桌台（竖向）
            rx = x0 + 1
            for y in range(y0 + 1, y1, 2):
                if not collision[y][rx] and ground[y][rx] == floor_id:
                    obj[y][rx] = T_OBJ_TERMINAL
        # 应急灯：沿上墙等距
        ly = y0 + 1
        for x in range(x0 + 2, x1 - 1, 6):
            if not collision[ly][x] and ground[ly][x] == floor_id:
                obj[ly][x] = T_OBJ_LAMP
        # 角落通风管 / 油桶
        if w >= 8 and h >= 8:
            corner = (x0 + 1, y0 + 1)
            if not collision[corner[1]][corner[0]] and ground[corner[1]][corner[0]] == floor_id:
                obj[corner[1]][corner[0]] = T_OBJ_VENT
            corner2 = (x1 - 1, y0 + 1)
            if not collision[corner2[1]][corner2[0]] and ground[corner2[1]][corner2[0]] == floor_id:
                obj[corner2[1]][corner2[0]] = T_OBJ_BARREL
    return ground, decal, obj


def _build_reactor_terminal(region, rng, cols, rows, collision):
    """仅反应堆核心区域放置控制终端（固定在核心室中央、反应堆本体正前方）。"""
    if region["id"] != "reactor_core":
        return None
    return {"x": 22 * TILE + TILE // 2, "y": 16 * TILE + TILE // 2}


def _apply_reactor_layout(region, rng, cols, rows, collision):
    """反应堆核心区固定布局：北侧核心室（反应堆本体）+ 南侧控制室（长控制面板），
    中间隔墙嵌一段观察窗（玻璃）与一个过道门。

    - 控制室无怪物、无净化点；辐射仅存在于观察窗附近（圆形单源）。
    - 观察窗交互：靠近后按 E 查看堆芯；控制面板交互：靠近长面板按 E 操作。
    """
    div1, div2 = rows - 15, rows - 14          # 分隔墙两行（29/30）
    win_x1, win_x2 = 14, 29                    # 观察窗列范围
    door_x1, door_x2 = 33, 35                  # 过道门列范围
    panel_row = rows - 12                      # 控制面板物件排（行 32）
    panel_x1, panel_x2 = 9, cols - 6

    # 防辐射钢门：观察窗中段 x=20~22 做成可按 E 开关的钢门。
    # 关闭时与普通玻璃一样碰撞 True（挡人挡子弹），打开时置 False。
    # 这样玩家不必绕到最右侧过道门 x=33~35，能直接穿过观察窗打核心室的 BOSS。
    door_x1_s, door_x2_s = 20, 22
    steel_door_cells = [(x, y) for y in (div1, div2)
                        for x in range(door_x1_s, door_x2_s + 1)]

    window_cells, divider_cells, panel_cells = [], [], []
    for y in (div1, div2):
        for x in range(1, cols - 1):
            collision[y][x] = True
            if win_x1 <= x <= win_x2:
                window_cells.append((x, y))     # 观察窗：玻璃（钢门格子也在其中）
            else:
                divider_cells.append((x, y))    # 其余分隔墙：混凝土
        for x in range(door_x1, door_x2 + 1):
            collision[y][x] = False             # 过道门（可通行）
    for x in range(panel_x1, panel_x2 + 1):
        panel_cells.append((x, panel_row))      # 长控制面板（终端物件排）

    # 反应堆本体基座（核心室中央碰撞块，终端画在正前方）
    for y in range(11, 15):
        for x in range(20, 25):
            collision[y][x] = True

    T = TILE
    win_cx, win_cy = (win_x1 + win_x2 + 1) / 2 * T, (div2 + 0.5) * T
    return {
        "window_cells": window_cells,
        "divider_cells": divider_cells,
        "panel_cells": panel_cells,
        # 观察窗交互/辐射：圆形单源骑在隔墙上（控制室一侧贴近窗即受辐照）
        "observation_window": {"cx": win_cx, "cy": win_cy,
                               "half_w": (win_x2 - win_x1 + 1) / 2 * T, "radius": 150.0},
        # 控制面板交互区：控制室内沿面板排的矩形带
        "control_panel": {"x1": panel_x1 * T, "x2": (panel_x2 + 1) * T,
                          "y1": (panel_row - 1) * T, "y2": (panel_row + 2) * T},
        "boss_spawn": (8 * T, 8 * T),
        # 防辐射钢门：cells 为门占据的格子，cx/cy 为交互中心（像素），open=False 关闭
        "steel_door": {
            "cells": steel_door_cells,
            "cx": (door_x1_s + door_x2_s + 1) / 2 * T,
            "cy": (div2 + 0.5) * T,
            "open": False,
        },
        # 辐射：仅观察窗附近（strength 20/s，半径 150px 平滑衰减）
        # 贴近玻璃最危险；沿控制面板向后退，剂量迅速衰减
        "zones": [{"x": win_cx, "y": win_cy, "radius": 150.0, "strength": 20.0}],
    }


def _apply_coolant_layout(region, rng, cols, rows, collision):
    """冷却液室固定布局（按手绘草图）：

    ┌──────────────────────────────┐
    │   冷却液泵   │   冷却液罐     │  ← 上方一台纵向分隔墙，中线留过道门
    ├──────────────┴───────────────┤  ← 横向分隔墙（区分工作区/控制区）
    │        ▬▬ 控制面板 ▬▬        │  ← 长控制面板（终端物件排）
    │                              │
    └──────────────────────────────┘
    入口 / 返回门在左墙中部。

    本区域**无怪物、无辐射**（zones 返回空列表）。
    """
    # 纵向分隔墙（泵房 | 储液罐）：置于右侧 2/3 处，门在中段
    div_v = int(cols * 0.62)
    div_rows = list(range(2, rows - 13))
    door_gap = (min(div_rows) + max(div_rows)) // 2 if div_rows else rows // 2

    # 横向分隔墙（工作区 | 控制区）：控制面板正上方一行
    panel_row = rows - 10
    div_h = panel_row - 3

    divider_cells = []
    for y in div_rows:
        if abs(y - door_gap) <= 1:
            continue                       # 过道门（可通行）
        collision[y][div_v] = True
        divider_cells.append((div_v, y))
    for x in range(2, cols - 2):
        if x in (div_v, div_v - 1, div_v + 1):
            continue                       # 与纵向墙交汇处开口，保持连通
        collision[div_h][x] = True
        divider_cells.append((x, div_h))

    # 长控制面板（终端物件排）：横向分隔墙下方一排
    panel_x1, panel_x2 = 6, cols - 7
    panel_cells = [(x, panel_row) for x in range(panel_x1, panel_x2 + 1)]

    # 泵 / 罐 的视觉锚点（供贴图摆放；碰撞不加，保持可通行）
    pump_spots = [(4, 4), (4, 8)]
    tank_spots = [(cols - 6, 4), (cols - 6, 9)]

    T = TILE
    return {
        "divider_cells": divider_cells,
        "panel_cells": panel_cells,
        "pump_spots": pump_spots,
        "tank_spots": tank_spots,
        # 控制面板交互区：面板排一带（与反应堆控制面板同构，供 _panel_in_range 复用）
        "control_panel": {"x1": panel_x1 * T, "x2": (panel_x2 + 1) * T,
                          "y1": (panel_row - 1) * T, "y2": (panel_row + 2) * T},
        # 无怪物、无辐射
        "zones": [],
    }


def _apply_training_layout(region, rng, cols, rows, collision):
    """训练模拟舱：开阔大厅 + 4 根方柱，按教学动线自然分区。

    ┌──────────────────────────────────┐
    │  [出生]        ▣        ☢ 辐射区 │
    │        ▣            ▣            │  ← 中央开阔：敌人 / 拾取物
    │            ▼ Boss 演练            │
    └──────────────────────────────────┘                      出口 →
    柱子只占 2×2，位于 y≈rows/3 与 2rows/3，不阻断中间主通道。
    """
    T = TILE
    divider_cells = []
    for (px, py) in ((cols // 3, rows // 3 - 1), (cols * 2 // 3, rows // 3 - 1),
                     (cols // 3, rows * 2 // 3), (cols * 2 // 3, rows * 2 // 3)):
        for dx in (0, 1):
            for dy in (0, 1):
                cx, cy = px + dx, py + dy
                if 1 <= cx < cols - 1 and 1 <= cy < rows - 1:
                    collision[cy][cx] = True
                    divider_cells.append((cx, cy))
    # 辐射演练区：右上角固定圆源（模拟舱无负面效果，仅用于盖格读数演示）
    rz = {"x": (cols - 9) * T, "y": 5 * T, "radius": 150.0, "strength": 24.0}
    return {
        "divider_cells": divider_cells,
        "panel_cells": [],
        "zones": [rz],
        "boss_spawn": (cols * T // 2, (rows - 6) * T),
    }




def _apply_arena_layout(region, rng, cols, rows, collision):
    """集结区：一张严格对称的大空场。

    设计意图是「试枪场」——中央必须完全空（出生点/复活点都在正中），
    掩体只摆在四个象限、并且彼此镜像，玩家绕圈时不会撞上随机障碍。
    刻意不用 rng：位置写死，保证每次开局、每个客户端看到的地图一致。
    """
    divider = []
    panel = []

    def block(cx, cy, w, h):
        for dx in range(w):
            for dy in range(h):
                x, y = cx + dx, cy + dy
                if 2 <= x < cols - 2 and 2 <= y < rows - 2:
                    collision[y][x] = True
                    divider.append((x, y))

    cx, cy = cols // 2, rows // 2
    half_v = max(9, cols // 4)          # 竖条离中心的距离
    v_len = 8
    for sx in (-1, 1):
        vx = cx + sx * half_v
        vx0 = vx - 1                    # 竖条宽 2，统一以 vx-1 为左列
        for sy in (-1, 1):
            vy0 = cy + sy * 7 - v_len // 2
            block(vx0, vy0, 2, v_len)
            # 横条一定朝**中心**伸：左象限向右、右象限向左
            hx = vx - 6 if sx > 0 else vx + 1
            hy = vy0 + v_len - 2 if sy < 0 else vy0
            block(hx, hy, 5, 2)

    # 中央集结台：只清装饰，不改碰撞（保证出生点完全是空地）
    for dx in range(-3, 4):
        for dy in range(-2, 3):
            x, y = cx + dx, cy + dy
            if 0 <= x < cols and 0 <= y < rows:
                panel.append((x, y))

    return {"divider_cells": divider, "panel_cells": panel,
            "zones": [], "boss_spawn": None}


def _spawn_pick(cells, used, min_dist=6):
    if not cells:
        return None
    shuffled = cells[:]
    random.Random(len(cells)).shuffle(shuffled)
    for (x, y) in shuffled:
        if all((x - ux) ** 2 + (y - uy) ** 2 >= min_dist * min_dist for (ux, uy) in used):
            used.append((x, y))
            return (x, y)
    used.append(cells[0])
    return cells[0]


def _build_enemy_spawns(region, rng, cols, rows, collision, ex=None, ey=None):
    """敌人刷点：在房间内部空旷处分散放置（数量随区域面积）。"""
    types = region.get("enemies") or []
    if not types:
        return []
    cells = _open_cells(collision, cols, rows, r=2)
    if not cells:
        return []
    used = []
    if ex is not None:
        used.append((ex, ey))          # 不刷在入口门口
    n = max(2, min(8, (cols * rows) // 420))
    out = []
    for i in range(n):
        cell = _spawn_pick(cells, used, min_dist=8)
        if cell is None:
            break
        t = types[i % len(types)]
        out.append({"type": t, "x": cell[0] * TILE + TILE // 2,
                    "y": cell[1] * TILE + TILE // 2})
    return out


def _build_npc_spawns(region, rng, cols, rows, collision, ex=None, ey=None):
    """在区域房间内的开阔处放置 NPC 刷点（具体 NPC 由 GameManager 依 npcs.json 绑定）。"""
    cells = _open_cells(collision, cols, rows, r=2)
    if not cells:
        cells = _free_cells(collision, cols, rows)
    if not cells:
        return []
    used = []
    if ex is not None:
        used.append((ex, ey))
    cell = _spawn_pick(cells, used, min_dist=6) or cells[0]
    return [{"x": cell[0] * TILE + TILE // 2, "y": cell[1] * TILE + TILE // 2}]


def _build_purifiers(region, rng, cols, rows, collision, ex=None, ey=None):
    """安全区内放净化点；其余区域 1/3 概率放一个（反应堆核心区不放）。"""
    if region["id"] == "reactor_core":
        return []
    cells = _open_cells(collision, cols, rows, r=2)
    if not cells:
        cells = _free_cells(collision, cols, rows)
    out = []
    if region["radiation"] == "safe" and cells:
        cell = min(cells, key=lambda c: abs(c[0] - cols * 0.75) + abs(c[1] - rows * 0.5))
        out.append({"x": cell[0] * TILE + TILE // 2, "y": cell[1] * TILE + TILE // 2,
                    "radius": 96})
    elif cells and rng.random() < 0.35:
        cell = cells[len(cells) // 2]
        out.append({"x": cell[0] * TILE + TILE // 2, "y": cell[1] * TILE + TILE // 2,
                    "radius": 88})
    return out


def _build_water(region, rng, cols, rows, collision, doors, corridor_rows=(), rooms=()):
    """核污染水（仅少数区域）：沿主走廊一侧的**笔直水渠** + 规则矩形水槽。

    返回可涉水的水格集合 {(x, y)}。水格不参与碰撞（可通行），但网格会
    标为水面图块，供 Scene.is_in_water() 判定「涉水增污」。
    """
    cfg = _water_cfg()
    if region["id"] not in (cfg.get("regions") or []):
        return set()
    ch = cfg.get("channel", {})
    hw = max(1, int(ch.get("half_width", 1)))
    clear = max(1, int(cfg.get("door_clear", 3)))
    door_cells = [(d["cx"], d["cy"]) for d in doors]

    def ok(x, y):
        if not (1 <= x < cols - 1 and 1 <= y < rows - 1):
            return False
        if collision[y][x]:
            return False
        for (dx, dy) in door_cells:
            if abs(dx - x) <= clear and abs(dy - y) <= clear:
                return False
        return True

    cells = set()
    # 主水渠：与主走廊**平行相邻**的一条笔直渠道（宽度固定，横贯全区 —— 工整）
    if corridor_rows:
        cmin, cmax = min(corridor_rows), max(corridor_rows)
        above = cmin - hw - 2
        below = cmax + 2
        if above >= 2:
            base = above
        elif below + hw - 1 <= rows - 2:
            base = below
        else:
            base = max(2, min(rows - 2 - hw, above))
    else:
        base = rows // 2 - hw - 2
    base = max(2, min(rows - 2 - hw, base))
    for x in range(3, cols - 3):
        for dy in range(hw):
            y = base + dy
            if ok(x, y):
                cells.add((x, y))
    # 水槽：在 1~2 个房间里铺一块规则的矩形水池（贴房间中心）
    pool_rooms = [r for r in rooms if (r[2] - r[0]) >= 7 and (r[3] - r[1]) >= 7]
    rng.shuffle(pool_rooms)
    for (x0, y0, x1, y1) in pool_rooms[:2]:
        cxm, cym = (x0 + x1) // 2, (y0 + y1) // 2
        for dy in range(-2, 3):
            for dx in range(-3, 4):
                x, y = cxm + dx, cym + dy
                if x0 < x < x1 and y0 < y < y1 and ok(x, y):
                    cells.add((x, y))
    return cells


def _free_cells(collision, cols, rows):
    cells = []
    for y in range(2, rows - 2):
        for x in range(2, cols - 2):
            if not collision[y][x]:
                cells.append((x, y))
    return cells


def _rng_range(rng, v, scale=1.0):
    """[min,max] 区间随机，或单值直接返回（乘 scale）。"""
    if isinstance(v, (list, tuple)):
        return rng.uniform(v[0], v[1]) * scale
    return float(v) * scale


def _clamp_pt(x, y, w, h, m):
    return (max(m, min(w - m, x)), max(m, min(h - m, y)))


def _gen_band(arch, rng, cx, cy, w, h, m):
    """长条形管道泄漏带：沿随机方向延伸的带状多边形，带锯齿、两端收窄。"""
    ang = rng.uniform(0, math.tau)
    short = min(w, h)
    length = _rng_range(rng, arch.get("length_frac", [0.3, 0.55])) * short
    half_w = _rng_range(rng, arch.get("width", [40, 80])) * 0.5
    jit = arch.get("jitter", [8, 24])
    segs = max(4, int(round(_rng_range(rng, arch.get("_segs", [8, 12])))))
    nx, ny = -math.sin(ang), math.cos(ang)
    dx, dy = math.cos(ang), math.sin(ang)
    left, right = [], []
    for i in range(segs + 1):
        t = i / segs
        along = (t - 0.5) * length
        px, py = cx + dx * along, cy + dy * along
        taper = 1.0 - 0.55 * abs(t - 0.5) * 2.0  # 两端收窄
        ww = half_w * taper * rng.uniform(0.75, 1.3)
        j = lambda: rng.uniform(-_rng_range(rng, jit), _rng_range(rng, jit))
        left.append((px + nx * ww + j(), py + ny * ww + j()))
        right.append((px - nx * ww + j(), py - ny * ww + j()))
    poly = left + right[::-1]
    return [_clamp_pt(x, y, w, h, m) for (x, y) in poly]


def _gen_blob(arch, rng, cx, cy, w, h, m, size_scale=1.0):
    """单个大型不规则多边形（两段噪声叠加，边缘凹凸不平）。"""
    R = _rng_range(rng, arch.get("size", [220, 380])) * 0.5 * size_scale
    irr = _rng_range(rng, arch.get("irregularity", [0.2, 0.4]))
    segs = max(8, int(round(_rng_range(rng, arch.get("_segs", [12, 20])))))
    phase = rng.uniform(0, math.tau)
    phase2 = rng.uniform(0, math.tau)
    poly = []
    for i in range(segs):
        a = i / segs * math.tau
        n1 = math.sin(a * 3 + phase) * irr
        n2 = math.sin(a * 5 + phase2) * irr * 0.5
        rr = R * (1.0 + n1 + n2)
        poly.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr))
    return [_clamp_pt(x, y, w, h, m) for (x, y) in poly]


def _gen_scatter(arch, rng, cells, w, h, m):
    """零碎辐射桶污染点：3~5 个小斑块，散布在区域自由格上。"""
    n = max(1, int(round(_rng_range(rng, arch.get("blobs", [3, 5])))))
    polys = []
    for _ in range(n):
        gx, gy = rng.choice(cells)
        cx, cy = gx * TILE + TILE // 2, gy * TILE + TILE // 2
        polys.append(_gen_blob(arch, rng, cx, cy, w, h, m, size_scale=1.0))
    return polys


def _build_zones(region, rng, cols, rows, collision):
    """按区域辐射等级生成不规则多边形辐射区（替代旧圆形放射源）。"""
    level = region.get("radiation", "low")
    cfg = _zone_cfg()
    names = cfg.get("level_zones", {}).get(level, [])
    if not names:
        return []
    archetypes = cfg.get("archetypes", {})
    base = cfg.get("level_strength", {}).get(level, 20.0)
    resol = cfg.get("polygon_resolution", {})
    margin = cfg.get("clamp_margin", 10)
    w, h = cols * TILE, rows * TILE
    cells = _open_cells(collision, cols, rows, r=3) or _free_cells(collision, cols, rows)
    if not cells:
        return []

    seg_map = {"band": resol.get("band_segments", [8, 12]),
               "blob": resol.get("blob_segments", [12, 20]),
               "scatter": resol.get("scatter_segments", [8, 13])}

    zones = []
    for idx, name in enumerate(names):
        arch = dict(archetypes.get(name, {}))
        if not arch:
            continue
        shape = arch.get("shape", "blob")
        arch["_segs"] = seg_map.get(shape, [10, 16])
        polys = []
        if shape == "band":
            gx, gy = rng.choice(cells)
            cx, cy = gx * TILE + TILE // 2, gy * TILE + TILE // 2
            polys = [_gen_band(arch, rng, cx, cy, w, h, margin)]
        elif shape == "scatter":
            polys = _gen_scatter(arch, rng, cells, w, h, margin)
        else:  # blob
            gx, gy = rng.choice(cells)
            cx, cy = gx * TILE + TILE // 2, gy * TILE + TILE // 2
            polys = [_gen_blob(arch, rng, cx, cy, w, h, margin)]
        polys = [[[round(px, 1), round(py, 1)] for (px, py) in poly]
                 for poly in polys if len(poly) >= 3]
        if not polys:
            continue
        zones.append({
            "id": f"{region['id']}_z{idx}",
            "name": arch.get("name", "辐射区"),
            "shape": shape,
            "polys": polys,
            "strength": base * arch.get("strength_scale", 1.0),
            "falloff": arch.get("falloff", 120),
            "level": level,
        })
    return zones


def _build_puzzle_spawns(region, rng, cols, rows, collision, ex=None, ey=None):
    """机关布点：优先用 data/regions.py 的 PUZZLE_PLAN（可指定类型/解法/名称），
    未列出的区域回退到旧的「按等级映射一个机关」规则。"""
    from data.regions import PUZZLE_PLAN
    plan = PUZZLE_PLAN.get(region["id"])
    if plan is None:
        if region["level"] in (1, 4, 8):
            plan = [{"type": {1: "valve", 4: "circuit", 8: "keypad"}[region["level"]]}]
        else:
            plan = []
    spawns = []
    if not plan:
        return spawns
    cells = _open_cells(collision, cols, rows, r=2) or _free_cells(collision, cols, rows)
    used = [(ex, ey)] if ex is not None else []
    for spec in plan:
        cell = _spawn_pick(cells, used, min_dist=7) if cells else (cols // 2, rows // 2)
        if cell is None:
            cell = (cols // 2, rows // 2)
        used.append(cell)
        spawns.append({
            "type": spec["type"],
            "x": cell[0] * TILE + TILE // 2,
            "y": cell[1] * TILE + TILE // 2,
            "name": spec.get("name"),
            "difficulty": spec.get("difficulty"),
            "solution": spec.get("solution"),
            "on_solve": spec.get("on_solve"),
        })
    return spawns

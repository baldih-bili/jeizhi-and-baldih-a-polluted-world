"""区域定义：第 0 张为新手教学关「训练模拟舱」，其后 14 张为正式关卡。

区域线性推进：训练模拟舱 → 管道入口 → …… → 反应堆核心控制室 → 冷却液室。
每个区域含：id / 名称 / 尺寸 / 辐射源 / 敌人 / 机关 / 出入口 / 区域主题色。
Tilemap 由 region_builder 程序化生成（含碰撞层与装饰层分离）。
"""

REGIONS = [
    # 训练模拟舱（新手教学关，第 0 张地图）：剧情上是赫利俄斯-9 的数字孪生预演。
    # 玩家在此熟悉操作；无敌、无辐射负面效果，出口直接进入管道入口。
    # 正式进入实战（管道入口）时会清空背包、重置人物状态。
    {"id": "training_sim",    "name": "训练模拟舱",       "w": 44, "h": 26, "theme": [38, 56, 70],
     "radiation": "low",    "level": -1, "enemies": ["mutant_rat"],
     # 修复：教学 boss_hit 步骤要求对 BOSS 造成 120 伤害，但此前本区域没有 boss 字段，
     # _spawn_enemies 根本不会生成 BOSS，导致该步骤永远无法完成、教学卡死。
     # 用血量最低的 turbine_vine 作演练对象（布局里已有 boss_spawn）。
     "boss": "turbine_vine",
     "exit": "pipe_entrance", "tutorial": True},
    {"id": "pipe_entrance",   "name": "管道入口",         "w": 34, "h": 22, "theme": [40, 60, 70],
     "radiation": "safe",   "level": 0, "enemies": [], "exit": "coolant_channel"},
    {"id": "coolant_channel", "name": "冷却水渠",         "w": 58, "h": 20, "theme": [35, 70, 75],
     "radiation": "low",    "level": 1, "enemies": ["mutant_rat"], "exit": "abandoned_quarters"},
    {"id": "abandoned_quarters", "name": "废弃生活区",    "w": 46, "h": 32, "theme": [60, 55, 50],
     "radiation": "low",    "level": 2, "enemies": ["mutant_rat", "ghoul_stalker"], "exit": "turbine_hall"},
    {"id": "turbine_hall",    "name": "涡轮机房",         "w": 60, "h": 46, "theme": [55, 62, 72],
     "radiation": "medium", "level": 3, "enemies": ["ghoul_stalker", "spore_lurker"],
     # 修复：主线任务要求击败涡轮藤蔓，此前无区域配置 boss，实体从未生成
     "boss": "turbine_vine",
     "exit": "substation"},
    {"id": "substation",      "name": "变电站",           "w": 38, "h": 28, "theme": [58, 58, 45],
     "radiation": "medium", "level": 4, "enemies": ["ghoul_stalker"], "exit": "greenhouse_dome"},
    {"id": "greenhouse_dome", "name": "温室穹顶",         "w": 54, "h": 42, "theme": [45, 70, 50],
     "radiation": "medium", "level": 5, "enemies": ["spore_lurker", "mutant_rat"],
     # 修复：主线任务要求击败孢子母体
     "boss": "spore_mother",
     "exit": "waste_storage"},
    {"id": "waste_storage",   "name": "核废料暂存库",     "w": 42, "h": 30, "theme": [70, 65, 35],
     "radiation": "high",   "level": 6, "enemies": ["ghoul_stalker", "mutant_rat"], "exit": "underground_lab"},
    {"id": "underground_lab", "name": "地下实验层",       "w": 50, "h": 38, "theme": [50, 45, 70],
     "radiation": "high",   "level": 7, "enemies": ["ghoul_stalker", "spore_lurker"],
     "exit": "maintenance_tunnels"},
    {"id": "maintenance_tunnels", "name": "维修隧道网",   "w": 64, "h": 26, "theme": [48, 48, 55],
     "radiation": "high",   "level": 8, "enemies": ["mutant_rat", "ghoul_stalker"], "exit": "reactor_ring"},
    {"id": "reactor_ring",    "name": "反应堆外围环廊",   "w": 62, "h": 50, "theme": [65, 50, 40],
     "radiation": "extreme", "level": 9, "enemies": ["ghoul_stalker", "spore_lurker"],
     # 修复：主线任务要求击败辐射巨兽
     "boss": "radiation_behemoth",
     "exit": "control_rod_loop"},
    {"id": "control_rod_loop", "name": "控制棒冷却回路",  "w": 46, "h": 40, "theme": [70, 45, 45],
     "radiation": "extreme", "level": 10, "enemies": ["ghoul_stalker"],
     "exit": "control_lobby"},
    {"id": "control_lobby",   "name": "主控室前厅",       "w": 36, "h": 26, "theme": [60, 55, 65],
     "radiation": "extreme", "level": 11, "enemies": ["ghoul_stalker", "spore_lurker"], "exit": "reactor_core"},
    {"id": "reactor_core",    "name": "反应堆核心控制室", "w": 44, "h": 44, "theme": [90, 40, 60],
     "radiation": "safe",   "level": 12, "enemies": [],
     "boss": "meltdown_avatar", "exit": "cooling_room"},
    # 冷却液室：反应堆核心控制室之后的独立区域（第 14 张地图）。
    # 无怪物、无辐射；核心房间按草图：左「冷却液泵」、右「冷却液罐」、下方长控制面板。
    # 玩家在此手动开启两台泵（默认全关）→ 独立于控制室冷却液地为堆芯降温。
    {"id": "cooling_room",    "name": "冷却液室",         "w": 40, "h": 30, "theme": [45, 65, 80],
     "radiation": "safe",   "level": 13, "enemies": [],
     # 修复：此前 exit=None，玩家开完泵后无出口、温度还在涨，永久卡关。
     # 加返回门回核心室（可去终端操作引爆手续，这才是切断热源的正确流程）。
     "exit": "reactor_core"},
    # 集结区（联机准备阶段）：一张大空场，供玩家在正式推进前互相试枪。
    # 无敌人、无辐射、无机关、无出入口 —— 出口由房主按 Enter 统一放行，
    # 所以不生成任何门（见 region_builder 的 arena 分支）。
    {"id": "arena",           "name": "集结区",           "w": 58, "h": 34, "theme": [48, 56, 66],
     "radiation": "safe",   "level": 99, "enemies": [], "exit": None, "arena": True},
    # 注：reactor_core 辐射标记为 safe（控制室/核心室无背景辐射），
    # 仅观察窗附近存在一个固定圆形辐射源（region_builder._apply_reactor_layout）。
    # cooling_room 同为 safe 且无任何辐射源（_apply_coolant_layout 返回空 zones）。
    # 区域尺寸刻意拉开差异：小机房 (34×22) → 细长水渠/隧道 (58×20 / 64×26) → 大厂房 (60×46 / 62×50)。
]

REGION_INDEX = {r["id"]: i for i, r in enumerate(REGIONS)}

# 机关布点（M6 扩容）：区域 id → 机关清单。
# 每项覆盖 puzzles.json 模板的 name / difficulty / solution / on_solve；
# 未列出的区域沿用旧规则（level 1/4/8 各一个），列了空列表则明确表示「本区无机关」。
# 机关未解 → 前进门锁闭（GameManager.exit_locked），所以每区最多放 2 个，避免节奏拖沓。
PUZZLE_PLAN = {
    # 1. 冷却水渠：三通阀门（原关卡，恢复反应堆冷却通道）
    "coolant_channel": [
        {"type": "valve", "name": "冷却管道阀门",
         "solution": {"target_angle": 90, "tolerance": 12},
         "on_solve": {"open_region": "abandoned_quarters", "restore_coolant": True}},
    ],
    # 2. 废弃生活区：双路供水压力平衡（新类型）
    "abandoned_quarters": [
        {"type": "pressure", "name": "生活区供水压力平衡", "difficulty": 2,
         "solution": {"target": 40, "tolerance": 8, "balance": 6},
         "on_solve": {"open_region": "turbine_hall"}},
    ],
    # 3. 涡轮机房：蒸汽旁通阀
    "turbine_hall": [
        {"type": "valve", "name": "涡轮蒸汽旁通阀", "difficulty": 2,
         "solution": {"target_angle": 180, "tolerance": 10},
         "on_solve": {"open_region": "substation"}},
    ],
    # 4. 变电站：供电回路（原关卡）
    "substation": [
        {"type": "circuit", "name": "变电站供电回路", "difficulty": 2,
         "solution": {"switches": [1, 0, 1, 1]},
         "on_solve": {"open_region": "greenhouse_dome"}},
    ],
    # 5. 温室穹顶：营养液压力平衡
    "greenhouse_dome": [
        {"type": "pressure", "name": "穹顶营养液压力", "difficulty": 2,
         "solution": {"target": 55, "tolerance": 7, "balance": 5},
         "on_solve": {"open_region": "waste_storage"}},
    ],
    # 6. 核废料暂存库：泄压阀（角度更刁）
    "waste_storage": [
        {"type": "valve", "name": "废料舱泄压阀", "difficulty": 3,
         "solution": {"target_angle": 315, "tolerance": 8},
         "on_solve": {"open_region": "underground_lab"}},
    ],
    # 7. 地下实验层：隔离供电（组合与变电站不同）
    "underground_lab": [
        {"type": "circuit", "name": "实验层隔离供电", "difficulty": 3,
         "solution": {"switches": [0, 1, 1, 0]},
         "on_solve": {"open_region": "maintenance_tunnels"}},
    ],
    # 8. 维修隧道网：主控室门禁密码盘（v1.3 起只认密码，不再强制 A 级权限卡，
    #    避免玩家在 substation 漏拿卡后到此无法回头、永久卡关）
    "maintenance_tunnels": [
        {"type": "keypad", "name": "主控室门禁密码盘", "difficulty": 3,
         "solution": {"code": [4, 1, 4, 7, 0, 9]},
         "on_solve": {"open_region": "reactor_ring"}},
    ],
    # 9. 反应堆外围环廊：冷却环路压力
    "reactor_ring": [
        {"type": "pressure", "name": "环廊冷却压力", "difficulty": 3,
         "solution": {"target": 62, "tolerance": 6, "balance": 4},
         "on_solve": {"open_region": "control_rod_loop"}},
    ],
    # 10. 控制棒冷却回路：两连机关（电路 + 阀门）
    "control_rod_loop": [
        {"type": "circuit", "name": "控制棒回路供电", "difficulty": 4,
         "solution": {"switches": [1, 1, 0, 1]},
         "on_solve": {"open_region": "control_lobby"}},
        {"type": "valve", "name": "控制棒泄压阀", "difficulty": 4,
         "solution": {"target_angle": 270, "tolerance": 6},
         "on_solve": {"open_region": "control_lobby"}},
    ],
    # 11. 主控室前厅：最终门禁（沿用老陈给的同一组授权码，避免出现无处可查的第二次密码）
    "control_lobby": [
        {"type": "keypad", "name": "核心室最终门禁", "difficulty": 4,
         "solution": {"code": [4, 1, 4, 7, 0, 9]},
         "on_solve": {"open_region": "reactor_core"}},
    ],
    # 12. 管道入口 / 反应堆核心 / 冷却液室：无机关（战斗 / 最终操作 / 泵房）
    "pipe_entrance": [],
    "reactor_core": [],
    "cooling_room": [],
}

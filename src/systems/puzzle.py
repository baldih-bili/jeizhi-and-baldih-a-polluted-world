import random


class Puzzle:
    """单个机关解谜的运行时状态。"""

    def __init__(self, data):
        self.data = data
        self.id = data["id"]
        self.name = data.get("name", "机关")
        self.type = data.get("type", "valve")
        self.difficulty = data.get("difficulty", 1)
        self.x = data.get("x", 0.0)
        self.y = data.get("y", 0.0)
        self.desc = data.get("desc", "")
        self.solution = data.get("solution", {})
        self.requires = data.get("requires")
        self.on_solve = data.get("on_solve", {})
        self.on_error = data.get("on_error", {})
        self.solved = False
        self.failed_attempts = 0
        self.radius = 26
        # 解谜交互状态（按类型）
        self.angle = 0.0
        self.switches = [0, 0, 0, 0]
        self.input_code = []
        self.pressures = [0.0, 0.0]   # pressure 双路压力
        self.sel_channel = 0
        self._generate_initial_state()

    def _generate_initial_state(self):
        if self.type == "valve":
            target = self.solution.get("target_angle", 90)
            self.angle = (target + random.choice([45, 90, 135, 180, 225, 270])) % 360
        elif self.type == "circuit":
            target = self.solution.get("switches", [1, 0, 1, 1])
            self.switches = [1 - b for b in target]  # 初始与目标相反
        elif self.type == "pressure":
            target = float(self.solution.get("target", 50))
            off = float(self.solution.get("tolerance", 8)) + 12
            self.pressures = [max(0.0, min(100.0, target - off)),
                              max(0.0, min(100.0, target + off + 10))]
            self.sel_channel = 0

    # ------------------------------------------------------ 求解判定
    def is_valve_correct(self):
        tol = self.solution.get("tolerance", 12)
        target = self.solution.get("target_angle", 90)
        diff = abs((self.angle - target + 180) % 360 - 180)
        return diff <= tol

    def is_circuit_correct(self):
        return self.switches == self.solution.get("switches", [])

    def is_keypad_correct(self):
        return self.input_code == self.solution.get("code", [])

    def pressure_state(self):
        """返回 (每路是否在目标区间, 差值是否可接受, 差值)。"""
        target = float(self.solution.get("target", 50))
        tol = float(self.solution.get("tolerance", 8))
        bal = float(self.solution.get("balance", 6))
        a, b = self.pressures
        ok_each = abs(a - target) <= tol and abs(b - target) <= tol
        diff = abs(a - b)
        return ok_each, diff <= bal, diff

    def is_pressure_correct(self):
        ok_each, ok_bal, _ = self.pressure_state()
        return ok_each and ok_bal


class PuzzleSystem:
    """机关解谜系统：管理所有机关，处理交互、错误惩罚与推进。"""

    def __init__(self, config):
        self.config = config
        self.load(config)
        self.active = None       # 当前正在交互的机关
        self.messages = []

    def load(self, config):
        raw = config.get("puzzles.json").get("puzzles", [])
        self.puzzles = [Puzzle(d) for d in raw]

    def reload_config(self, config):
        solved_ids = {p.id for p in getattr(self, "puzzles", []) if p.solved}
        self.load(config)
        for p in self.puzzles:
            if p.id in solved_ids:
                p.solved = True

    def nearest(self, x, y, max_dist=70):
        best = None
        for p in self.puzzles:
            if p.solved:
                continue
            d = ((p.x - x) ** 2 + (p.y - y) ** 2) ** 0.5
            if d <= max_dist and (best is None or d < best[1]):
                best = (p, d)
        return best[0] if best else None

    # ------------------------------------------------------ 交互（由界面状态调用）
    def check_requirements(self, puzzle, game):
        if puzzle.requires and not game.inventory.has(puzzle.requires):
            item = game.inventory.item_defs.get(puzzle.requires)
            name = item.name if item else puzzle.requires
            return False, f"需要 {name}"
        return True, ""

    def solve_success(self, puzzle, game):
        puzzle.solved = True
        region = puzzle.on_solve.get("open_region")
        # 联机：**房主权威**。客户端不要自己结算，把结果发给房主，
        # 由房主标记 + 广播 PZ 全量状态；否则会出现「我这边解开了、别人还锁着门」。
        lan = getattr(game, "lan", None)
        if lan is not None and getattr(lan, "in_game", False):
            lan.puzzle_solved_send(puzzle.id)
            msg = f"{puzzle.name} 已解除"
            self.messages.append(msg)
            return True
        # 单机：交给 GameManager 统一处理（记录进度 + 特效 + 自动存档）
        if hasattr(game, "on_puzzle_solved"):
            game.on_puzzle_solved(puzzle, opened_region=region)
        else:
            msg = f"{puzzle.name} 已解除"
            game.toast(msg)
            self.messages.append(msg)
        return True

    def solve_failure(self, puzzle, game):
        """错误操作：提高辐射 + 可能刷新敌人。

        `on_error.spawn_enemy` 可以是单个 id，也可以是**id 列表**（每次随机挑一种）；
        `on_error.spawn_count` 指定刷几只（缺省 1，老数据行为不变）。多头刷新沿玩家
        周围环形排布，撞墙时按角度重试，兜底落在玩家脚边 —— 十只怪叠在同一个点上
        会瞬间叠成一团影子，也容易卡进墙里。
        """
        puzzle.failed_attempts += 1
        err = puzzle.on_error
        # 提高污染
        amount = err.get("contamination", 0)
        if amount:
            game.contamination.add_contamination(game.player, amount)
        # 刷新敌人
        raw = err.get("spawn_enemy")
        pool = ([raw] if isinstance(raw, str) else list(raw or []))
        defs = getattr(game, "enemy_defs", {}) or {}
        pool = [pid for pid in pool if pid in defs]
        count = max(1, int(err.get("spawn_count", 1) or 1))
        spawned = 0
        if pool:
            from src.entities.enemy import Enemy
            import math
            import random as _r
            ang0 = _r.uniform(0, 6.283)
            for i in range(count):
                ang = ang0 + math.tau * i / count
                ex, ey = None, None
                for dist in (120.0, 150.0, 95.0, 70.0):
                    cx = game.player.x + math.cos(ang) * dist
                    cy = game.player.y + math.sin(ang) * dist
                    if not game.blocked(cx, cy, 12):
                        ex, ey = cx, cy
                        break
                    ang += 0.42                      # 撞墙就挪一点再试
                if ex is None:
                    ex, ey = game.player.x + _r.uniform(-24, 24), game.player.y + _r.uniform(-24, 24)
                data = defs[_r.choice(pool)]
                game.enemies.append(Enemy(data, ex, ey, getattr(game, "assets", None)))
                spawned += 1
        # 触发警报（增援 + 音效 + HUD 倒计时）
        alarmed = False
        if err.get("alarm") and hasattr(game, "trigger_alarm"):
            game.trigger_alarm(duration=err.get("alarm_duration", 8.0),
                               spawn=err.get("alarm_spawn", 2),
                               enemy_id=(pool[0] if pool else "mutant_rat"))
            alarmed = True
        msg = "操作失误！"
        if amount:
            msg += f" 污染 +{amount}"
        if spawned:
            msg += f" 引来 {spawned} 只变异体" if spawned > 1 else " 引来变异体"
        if alarmed:
            msg += " 触发警报"
        game.toast(msg)
        return False

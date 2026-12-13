"""武器数值优化系统（废料改装）：把废料换成永久属性成长。

与 `ModSystem`（改装件占槽位、可装可卸）不同，这里的优化是**逐级叠加、不可撤回**的：
每点一次花 `cost` 废料，把差值累加进 `WeaponState.upgrades`，由 `WeaponState.stat()`
统一结算（改装件加成 + 优化加成）。

数值全部来自 `data/upgrade.json`，代码不硬编码任何步长/下限：

  key           属性名（必须是 WeaponState 上真实存在的字段）
  delta         每次优化的增量（负值 = 数值变小）
  delta_ratio   追加增量 = 基础值 × 该比例（伤害用：高伤武器不该被绝对值稀释）
  floor         该属性的绝对下限（None = 不设下限）
  floor_ratio   相对下限 = 武器基础值 × 该比例，与 floor 取较大值
  lower_is_better  越小越好（散布 / 射击间隔），用于提示文案

`magazine_size` / `damage` 不设 floor，可无限叠加；`spread_degrees` 有下限，触底后
拒绝继续优化。`upgrade_all()` 是「一键升级」：把背包里的废料按轮转顺序花到花不动
为止（每项各升一级再进入下一轮），所以不会一股脑全塞进某一项。
"""


class UpgradeSystem:
    """数值优化：校验（下限 / 废料）→ 扣废料 → 累加成长。"""

    def __init__(self, config):
        self.config = config
        self.load(config)

    def load(self, config):
        data = config.get("upgrade.json") or {}
        self.cost = int(data.get("cost", 2))
        self.currency = data.get("currency", "scrap")
        self.currency_name = data.get("currency_name", "废料")
        self.options = [dict(o) for o in (data.get("options") or [])]

    def reload_config(self, config):
        self.load(config)

    # ---------------------------------------------------------- 查询
    def option(self, key):
        for opt in self.options:
            if opt.get("key") == key:
                return opt
        return None

    def value(self, ws, key):
        """当前生效数值（含改装件与已完成的优化）。"""
        return ws.stat(key)

    def level(self, ws, key):
        """已优化次数。"""
        return int((getattr(ws, "upgrade_levels", None) or {}).get(key, 0))

    def floor_value(self, ws, opt):
        """该武器这项属性的最低允许值；None = 不设下限。"""
        if not opt:
            return None
        floor = opt.get("floor")
        if floor is None:
            return None
        f = float(floor)
        ratio = opt.get("floor_ratio")
        if ratio is not None:
            base = float(getattr(ws, opt.get("key"), 0.0) or 0.0)
            f = max(f, base * float(ratio))
        return f

    def at_floor(self, ws, opt):
        """是否已经触底（再优化一步就会低于下限）。"""
        floor = self.floor_value(ws, opt)
        if floor is None:
            return False
        cur = float(self.value(ws, opt["key"]))
        nxt = cur + self.step(ws, opt)
        return nxt < floor - 1e-9

    def step(self, ws, opt):
        """这一步的实际增量：绝对值 + 基础值比例（伤害项靠它不被绝对值稀释）。"""
        if not opt:
            return 0.0
        d = float(opt.get("delta", 0) or 0)
        ratio = opt.get("delta_ratio")
        if ratio:
            base = float(getattr(ws, opt.get("key"), 0.0) or 0.0)
            d += base * float(ratio)
        return d

    def can_afford(self, game, ws=None):
        return game.inventory.count(self.currency) >= self.cost

    def can_upgrade(self, game, ws, key):
        """能不能优化这一项。返回 (ok, 原因文案)。"""
        opt = self.option(key)
        if opt is None:
            return False, "未知的优化项"
        if self.at_floor(ws, opt):
            floor = self.floor_value(ws, opt)
            return False, (f"{opt['name']}已达下限 {self.format_value(opt, floor)}，"
                           f"无法继续优化")
        if not self.can_afford(game):
            return False, (f"{self.currency_name}不足（需 {self.cost}，"
                           f"现有 {game.inventory.count(self.currency)}）")
        return True, ""

    def format_value(self, opt, value):
        if value is None:
            return "-"
        try:
            return str(opt.get("fmt", "{}")).format(value)
        except (ValueError, TypeError):
            return f"{value}"

    # ---------------------------------------------------------- 操作
    def upgrade(self, game, ws, key):
        """执行一次优化。返回 (成功, 消息)。"""
        opt = self.option(key)
        ok, reason = self.can_upgrade(game, ws, key)
        if not ok:
            return False, reason

        before = float(self.value(ws, key))
        game.inventory.remove(self.currency, self.cost)
        ups = getattr(ws, "upgrades", None)
        if ups is None:
            ups = ws.upgrades = {}
        ups[key] = float(ups.get(key, 0.0)) + self.step(ws, opt)
        levels = getattr(ws, "upgrade_levels", None)
        if levels is None:
            levels = ws.upgrade_levels = {}
        levels[key] = int(levels.get(key, 0)) + 1
        after = float(self.value(ws, key))

        # 弹匣变大不用补弹；但备弹上限变了，别让 reserve 超上限
        try:
            ws.ammo = min(ws.ammo, ws.magazine)
            ws.reserve = min(ws.reserve, ws.reserve_cap)
        except AttributeError:
            pass
        return True, (f"{opt['name']}完成 {self.format_value(opt, before)} → "
                      f"{self.format_value(opt, after)}"
                      f"（-{self.cost} {self.currency_name}）")

    def reset(self, ws):
        """清空优化（读档/新开局用）。"""
        ws.upgrades = {}
        ws.upgrade_levels = {}

    def upgrade_all(self, game, ws, limit=400):
        """一键升级：按**轮转**顺序把能升的项各升一级，直到废料不够 / 全部触底。

        为什么轮转而不是「挑一项堆到底」：五项同价，轮转能让一次按键把每项都推
        一点（散布/射速/过热都有下限，很快会自己退出轮转），最后剩下的废料才落到
        弹容量与伤害这两个无上限项上 —— 既是「废料花完的最高等级」，又不会一股脑
        全倒进弹匣。返回 (次数, 花费, 最后一条消息)。
        """
        count = 0
        spent = 0
        last = ""
        for _ in range(max(1, int(limit))):
            if game.inventory.count(self.currency) < self.cost:
                break
            moved = False
            for opt in self.options:
                ok, _why = self.can_upgrade(game, ws, opt["key"])
                if not ok:
                    continue
                ok, msg = self.upgrade(game, ws, opt["key"])
                if not ok:
                    continue
                count += 1
                spent += self.cost
                last = msg
                moved = True
                if game.inventory.count(self.currency) < self.cost:
                    break
            if not moved:
                break
        return count, spent, last

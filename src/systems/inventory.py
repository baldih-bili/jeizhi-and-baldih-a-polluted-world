"""背包系统：网格制，物品分类、堆叠、快捷栏。

初始 30 格（6×5），可通过扩展至 60 格。物品定义来自 data/items.json。
v7.20 从 20 格涨到 30 格：新增的掉落物（特殊怪只掉废料）与一键升级都在吃背包
空间，20 格在中后期经常「捡不下」，而「背包满就不能捡」会让这种憋屈变成硬卡关。
"""


class Item:
    def __init__(self, data):
        self.id = data["id"]
        self.name = data.get("name", self.id)
        self.category = data.get("category", "material")
        self.color = tuple(data.get("color", [180, 180, 180]))
        self.stack = data.get("stack", 1)
        self.desc = data.get("desc", "")
        self.effect = data.get("effect", None)


class ItemStack:
    def __init__(self, item, amount=1):
        self.item = item
        self.amount = amount

    @property
    def full(self):
        return self.amount >= self.item.stack


class Inventory:
    """网格制背包 + 快捷栏。"""

    def __init__(self, config, capacity=30, quick_slots=4):
        self.config = config
        self.capacity = capacity
        self.max_capacity = 60
        self.quick_slots = quick_slots
        self.slots = [None] * capacity
        self.load_items(config)

    def load_items(self, config):
        from src.core.config import Config  # noqa
        raw = config.get("items.json").get("items", [])
        self.item_defs = {d["id"]: Item(d) for d in raw}

    def expand(self, amount=1):
        if self.capacity >= self.max_capacity:
            return False
        add = min(amount, self.max_capacity - self.capacity)
        self.slots.extend([None] * add)
        self.capacity += add
        return True

    # ------------------------------------------------------ 增删
    def add(self, item_id, amount=1):
        """返回实际放入的数量。"""
        item = self.item_defs.get(item_id)
        if item is None:
            return 0
        remaining = amount
        # 先堆叠到已有同类
        for s in self.slots:
            if s is not None and s.item.id == item_id and not s.full:
                space = s.item.stack - s.amount
                take = min(space, remaining)
                s.amount += take
                remaining -= take
                if remaining <= 0:
                    return amount
        # 再放入空格
        for i, s in enumerate(self.slots):
            if s is None:
                take = min(item.stack, remaining)
                self.slots[i] = ItemStack(item, take)
                remaining -= take
                if remaining <= 0:
                    return amount
        return amount - remaining

    def remove(self, item_id, amount=1):
        remaining = amount
        for i in range(len(self.slots) - 1, -1, -1):
            s = self.slots[i]
            if s is not None and s.item.id == item_id:
                take = min(s.amount, remaining)
                s.amount -= take
                remaining -= take
                if s.amount <= 0:
                    self.slots[i] = None
                if remaining <= 0:
                    return amount
        return amount - remaining

    def count(self, item_id):
        return sum(s.amount for s in self.slots if s is not None and s.item.id == item_id)

    def has(self, item_id, amount=1):
        return self.count(item_id) >= amount

    @property
    def used(self):
        return sum(1 for s in self.slots if s is not None)

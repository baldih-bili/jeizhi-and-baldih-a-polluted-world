"""区域管理器：加载当前区域、处理区域切换、维护战争迷雾探索状态。"""

import os
import sys

from src.core.paths import data_dir

sys.path.insert(0, data_dir())
from regions import REGIONS, REGION_INDEX  # noqa: E402
from src.world.region_builder import build_region, TILE  # noqa: E402


class RegionManager:
    """管理 13 个区域的加载与切换。"""

    def __init__(self, config):
        self.config = config
        self.region_defs = REGIONS
        self.current_id = REGIONS[0]["id"]
        self.current = None
        # 战争迷雾：每区域一份已探索格子集合
        self.explored = {}
        self.cleared_bosses = set()
        self.solved_puzzles = set()
        self.unlocked = {REGIONS[0]["id"]}  # 已解锁区域

    # ------------------------------------------------------ 加载
    def load(self, region_id):
        if region_id not in REGION_INDEX:
            return False
        self.current_id = region_id
        idx = REGION_INDEX[region_id]
        data = self.region_defs[idx]
        # 返回门：跳过教学关（training_sim 不是正式主线，实战首关不应能退回训练舱）
        prev_id = None
        if idx > 0 and not self.region_defs[idx - 1].get("tutorial"):
            prev_id = self.region_defs[idx - 1]["id"]
        self.current = build_region(data, prev_id=prev_id)
        self._inject_escape_door(region_id)
        self.explored.setdefault(region_id, set())
        return True

    def _inject_escape_door(self, region_id):
        """在撤离区域把入口门改为「撤离设施」门（触发逃离结局）。"""
        cfg = (self.config.get("reactor.json") or {}).get("escape", {})
        if not cfg.get("enabled", True) or cfg.get("region") != region_id:
            return
        for d in self.current["doors"]:
            if d["kind"] == "entry":
                d["kind"] = "escape"
                return

    def reload_current(self):
        self.load(self.current_id)

    # ------------------------------------------------------ 尺寸 / 坐标
    @property
    def world_width(self):
        return self.current["cols"] * TILE if self.current else 0

    @property
    def world_height(self):
        return self.current["rows"] * TILE if self.current else 0

    def entry_pixel(self, side="left"):
        """区域入口像素坐标。

        side='left'  → 左侧入口（从上一区域前进进入）；
        side='right' → 右侧出口内侧（从下一区域返回时落到该侧）。

        行坐标取区域布局定义的 entry 行（普通区域即 rows//2；反应堆核心区
        等定制布局会在 entry 里指定控制室内的入口行）。
        """
        cols = self.current["cols"]
        ex, ey = self.current["entry"]
        if self.current.get("arena"):
            # 集结区：出生点 / 复活点都在正中（地图严格对称，中央是空场）
            return (cols // 2) * TILE + TILE // 2, (self.current["rows"] // 2) * TILE + TILE // 2
        if side == "right":
            cx = max(2, cols - 6)
            cy = ey
        else:
            # 比入口门右移 3 格，避免刚进入就正好站在「返回上一区域」的门上
            cx = min(cols - 4, ex + 3)
            cy = ey
        return cx * TILE + TILE // 2, cy * TILE + TILE // 2

    # ------------------------------------------------------ 序列查询
    def region_name(self, region_id):
        info = next((r for r in self.region_defs if r["id"] == region_id), None)
        return info["name"] if info else region_id

    def next_region_id(self):
        idx = REGION_INDEX.get(self.current_id, 0)
        if idx + 1 < len(self.region_defs):
            return self.region_defs[idx + 1]["id"]
        return None

    def prev_region_id(self):
        idx = REGION_INDEX.get(self.current_id, 0)
        if idx - 1 >= 0:
            return self.region_defs[idx - 1]["id"]
        return None

    def go_to_region(self, target):
        """切换到指定区域（不限前进/返回）。返回新区域 id 或 None。"""
        if target not in REGION_INDEX:
            return None
        self.load(target)
        self.unlocked.add(target)
        return target

    # ------------------------------------------------------ 区域切换
    def door_at(self, x, y):
        """检测玩家是否站在出入口上。返回 door 字典或 None。"""
        if not self.current:
            return None
        ts = TILE
        cx, cy = int(x // ts), int(y // ts)
        for d in self.current["doors"]:
            if abs(d["cx"] - cx) <= 1 and abs(d["cy"] - cy) <= 1:
                return d
        return None

    def exit_door(self):
        """当前区域的前进出口门（无则 None）。"""
        return next((d for d in self.current["doors"] if d["kind"] == "exit"), None)

    # ------------------------------------------------------ 战争迷雾
    def mark_explored(self, x, y, radius_tiles=3):
        """标记玩家周围格子为已探索（供小地图点亮）。"""
        if not self.current:
            return
        exp = self.explored[self.current_id]
        cx, cy = int(x // TILE), int(y // TILE)
        for dy in range(-radius_tiles, radius_tiles + 1):
            for dx in range(-radius_tiles, radius_tiles + 1):
                if dx * dx + dy * dy <= radius_tiles * radius_tiles:
                    exp.add((cx + dx, cy + dy))

    def is_explored(self, cx, cy):
        return (cx, cy) in self.explored.get(self.current_id, set())

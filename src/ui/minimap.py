"""小地图 / 大地图系统（M13）。

小地图只读取区域的 collision_layer（真实墙体），装饰层（藤蔓/污渍等）不渲染，
因为小地图用于走位判断，不能把装饰画成墙。

功能：
  - 常驻小地图（右上角，方形遮罩，可缩放）
  - M 键切换缩放级别
  - 大地图（全屏，展示全部 13 区域、已探索、已击败 Boss、传送点）
  - 辐射区色块叠加、战争迷雾、自定义标记
"""

import pygame

from src.world.region_builder import TILE, T_WATER_CONTAM

# 元素颜色
COL_WALL = (110, 120, 132)
COL_FLOOR = (34, 40, 48)
COL_WATER = (52, 150, 138)
COL_UNEXPLORED = (18, 20, 24)
COL_PLAYER = (255, 255, 255)
COL_ENEMY = (235, 60, 60)
COL_BOSS = (150, 20, 40)
COL_NPC = (110, 230, 120)
COL_OBJECTIVE = (255, 220, 80)
COL_SAFE = (90, 180, 255)
COL_EXIT = (90, 230, 220)
COL_BACK = (235, 185, 90)

RAD_COLORS = {
    "low": (150, 200, 60),
    "medium": (230, 180, 40),
    "high": (235, 120, 40),
    "extreme": (200, 60, 150),
}


class Minimap:
    """常驻小地图：右上角方形，含战争迷雾、辐射色块、实体点、玩家箭头。"""

    def __init__(self, game):
        self.game = game
        meta = game.config.get("settings.json").get("minimap", {})
        self.size = meta.get("size", 200)
        self.zoom_levels = meta.get("zoom_levels", [0.5, 0.75, 1.0, 1.5, 2.0])
        self.zoom_index = meta.get("default_zoom_index", 2)
        self.radius_tiles = meta.get("radius_tiles", 16)
        self.margin = 16
        self.font = None

    @property
    def zoom(self):
        return self.zoom_levels[self.zoom_index]

    def cycle_zoom(self):
        self.zoom_index = (self.zoom_index + 1) % len(self.zoom_levels)

    # ------------------------------------------------------ 绘制
    def draw(self, surface):
        from src.ui.fonts import get_font
        if self.font is None:
            self.font = get_font(12)
        g = self.game
        rm = g.region_mgr
        if rm.current is None:
            return

        px = g.sw - self.size - self.margin
        py = self.margin
        panel = pygame.Surface((self.size, self.size), pygame.SRCALPHA)
        panel.fill((8, 10, 14, 215))

        ts = TILE
        tile_px = max(2, int(ts * self.zoom * 0.14))  # 每格在小地图上的像素
        half = self.size // 2
        pcol = int(g.player.x // ts)
        prow = int(g.player.y // ts)
        span = self.radius_tiles

        coll = rm.current["collision"]
        ground = rm.current.get("ground_layer")
        rows = rm.current["rows"]
        cols = rm.current["cols"]

        for ty in range(prow - span, prow + span + 1):
            for tx in range(pcol - span, pcol + span + 1):
                if not (0 <= tx < cols and 0 <= ty < rows):
                    continue
                sx = half + (tx - pcol) * tile_px
                sy = half + (ty - prow) * tile_px
                if sx < -tile_px or sy < -tile_px or sx > self.size or sy > self.size:
                    continue
                rect = pygame.Rect(sx, sy, tile_px, tile_px)
                if not rm.is_explored(tx, ty):
                    panel.fill(COL_UNEXPLORED, rect)
                elif ground and ground[ty][tx] == T_WATER_CONTAM:
                    panel.fill(COL_WATER, rect)
                elif coll[ty][tx]:
                    panel.fill(COL_WALL, rect)
                else:
                    panel.fill(COL_FLOOR, rect)

        # 污染区色块叠加（不规则多边形）
        # 【硬性规则】默认 100% 完全隐藏：无论是否曾经到过该区域都不显示。
        # 唯一显示方式是玩家按 Q 主动扫描（reveal>0），显形后再缓缓褪色至 0。
        scan = getattr(g, "scan_cfg", {}) or {}
        max_a = scan.get("minimap_max_alpha", 62)
        reveal = g.scan_reveal() if hasattr(g, "scan_reveal") else 0.0
        rad_alpha = int(max_a * reveal) if reveal > 0 else 0
        if rad_alpha > 0:
            rad_layer = pygame.Surface((self.size, self.size), pygame.SRCALPHA)
            for z in rm.current.get("radiation_zones", []):
                color = RAD_COLORS.get(z.get("level"), (150, 150, 150))
                for poly in z.get("polys", []):
                    pts = [self._w2m(px, py, pcol, prow, tile_px, half) for (px, py) in poly]
                    if len(pts) >= 3:
                        pygame.draw.polygon(rad_layer, (*color, rad_alpha), pts)
            panel.blit(rad_layer, (0, 0))

        # 扫描波纹（显形期间以玩家为中心扩散）
        if reveal > 0:
            total = max(0.001, scan.get("duration", 5.0) + scan.get("fade", 2.0))
            k = 1.0 - (g.scan_timer / total)
            rr = int((self.radius_tiles * tile_px) * max(0.0, min(1.0, k)))
            if rr > 2:
                pygame.draw.circle(panel, (120, 255, 200, 90), (half, half), rr, 1)

        # 净化点（蓝）
        for p in rm.current.get("purifiers", []):
            self._dot(panel, p["x"], p["y"], pcol, prow, tile_px, half, COL_SAFE, 3)

        # 敌人（红 / Boss 深红）
        for e in g.enemies:
            if e.dead:
                continue
            col = COL_BOSS if e.type == "boss" else COL_ENEMY
            self._dot(panel, e.x, e.y, pcol, prow, tile_px, half, col, 3)

        # 机关目标（黄）
        for pz in getattr(g.puzzles, "puzzles", []):
            if not pz.solved:
                self._dot(panel, pz.x, pz.y, pcol, prow, tile_px, half, COL_OBJECTIVE, 3)

        # 出入口（青=前进 / 琥珀=返回上一区域）
        for d in rm.current["doors"]:
            if d["kind"] == "exit":
                self._dot(panel, d["cx"] * ts, d["cy"] * ts, pcol, prow, tile_px, half, COL_EXIT, 3)
            elif d["kind"] == "back":
                self._dot(panel, d["cx"] * ts, d["cy"] * ts, pcol, prow, tile_px, half, COL_BACK, 3)

        # 玩家箭头（白，朝向）
        import math
        ang = g.player.aim_angle
        pts = []
        for da, r in ((0, 7), (2.5, 5), (-2.5, 5)):
            a = ang + da
            pts.append((half + math.cos(a) * r, half + math.sin(a) * r))
        pygame.draw.polygon(panel, COL_PLAYER, pts)

        # 边框与标题
        surface.blit(panel, (px, py))
        pygame.draw.rect(surface, (90, 110, 130), (px, py, self.size, self.size), 2)
        name = rm.current["name"]
        label = self.font.render(f"{name}  ×{self.zoom:g}", True, (200, 215, 230))
        surface.blit(label, (px, py - 16))
        hint = self.font.render("Q 扫描 | Z 缩放 | M 大地图", True, (130, 145, 160))
        surface.blit(hint, (px, py + self.size + 4))

        # 扫描期间显示辐射等级图例（绿/橙/紫）
        if reveal > 0:
            ly = py + self.size + 22
            items = [("low", "低"), ("medium", "中"), ("high", "高"), ("extreme", "极高")]
            lx = px
            for key, label in items:
                col = RAD_COLORS.get(key, (150, 150, 150))
                pygame.draw.rect(surface, col, (lx, ly + 3, 10, 10))
                surface.blit(self.font.render(label, True, col), (lx + 13, ly))
                lx += 46

    def _w2m(self, wx, wy, pcol, prow, tile_px, half):
        """世界坐标 → 小地图局部像素坐标。"""
        tx = wx / TILE
        ty = wy / TILE
        return (half + (tx - pcol) * tile_px, half + (ty - prow) * tile_px)

    def _dot(self, panel, wx, wy, pcol, prow, tile_px, half, color, r):
        tx = wx / TILE
        ty = wy / TILE
        sx = half + (tx - pcol) * tile_px
        sy = half + (ty - prow) * tile_px
        if -r <= sx <= self.size + r and -r <= sy <= self.size + r:
            pygame.draw.circle(panel, color, (int(sx), int(sy)), r)


class WorldMap:
    """大地图：全屏展示 13 区域、已探索、已击败 Boss、传送点与自定义标记。"""

    def __init__(self, game):
        self.game = game
        self.cursor = 0
        self.markers = []  # [(region_id, cx, cy)]

    def draw(self, surface):
        from src.ui.fonts import get_font
        g = self.game
        rm = g.region_mgr
        font = get_font(16)
        font_small = get_font(13)
        font_big = get_font(28)

        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((6, 8, 12, 235))
        surface.blit(overlay, (0, 0))

        title = font_big.render("RBMK-4号机组 · 区域全图", True, (220, 230, 240))
        surface.blit(title, (60, 30))

        # 区域列表（纵向排列；训练模拟舱属教学关，不列入正式区域全图）
        defs = [r for r in rm.region_defs if not r.get("tutorial")]
        x0, y0 = 60, 100
        row_h = 34
        for i, r in enumerate(defs):
            y = y0 + i * row_h
            unlocked = r["id"] in rm.unlocked
            visited = r["id"] in rm.explored
            is_current = r["id"] == rm.current_id
            boss_done = r["id"] in rm.cleared_bosses
            if not unlocked:
                color = (70, 75, 82)
            elif is_current:
                color = (255, 235, 150)
            elif visited:
                color = (170, 200, 180)
            else:
                color = (120, 130, 145)
            mark = "◆ " if is_current else "  "
            text = f"{mark}{i + 1:2d}. {r['name']}"
            surface.blit(font.render(text, True, color), (x0, y))
            if r.get("boss"):
                boss_txt = "已击败" if boss_done else "Boss 未清"
                bcolor = (110, 230, 120) if boss_done else (230, 120, 120)
                surface.blit(font_small.render(boss_txt, True, bcolor), (x0 + 240, y + 3))
            rad = RAD_COLORS.get(r["radiation"])
            if rad:
                pygame.draw.rect(surface, rad, (x0 + 340, y + 4, 14, 14))
                surface.blit(font_small.render(r["radiation"], True, rad), (x0 + 362, y + 3))

        # 右侧：当前区域简图 + 图例
        self._draw_current_region(surface, font, font_small)
        hint = "Esc/M 关闭 | 战争迷雾：已探索区域亮起"
        surface.blit(font_small.render(hint, True, (130, 145, 160)), (60, g.sh - 36))

    def _draw_current_region(self, surface, font, font_small):
        g = self.game
        rm = g.region_mgr
        if rm.current is None:
            return
        size = 300
        px, py = g.sw - size - 60, 100
        panel = pygame.Surface((size, size))
        panel.fill(COL_UNEXPLORED)
        tile_px = max(1, size // max(rm.current["cols"], rm.current["rows"]))
        off_x = (size - rm.current["cols"] * tile_px) // 2
        off_y = (size - rm.current["rows"] * tile_px) // 2
        coll = rm.current["collision"]
        ground = rm.current.get("ground_layer")
        for ty in range(rm.current["rows"]):
            for tx in range(rm.current["cols"]):
                if not rm.is_explored(tx, ty):
                    color = COL_UNEXPLORED
                elif ground and ground[ty][tx] == T_WATER_CONTAM:
                    color = COL_WATER
                elif coll[ty][tx]:
                    color = COL_WALL
                else:
                    color = COL_FLOOR
                pygame.draw.rect(panel, color, (off_x + tx * tile_px, off_y + ty * tile_px,
                                                tile_px, tile_px))
        surface.blit(panel, (px, py))
        pygame.draw.rect(surface, (90, 110, 130), (px, py, size, size), 2)
        surface.blit(font.render(rm.current["name"], True, (200, 215, 230)), (px, py - 24))

        # 图例
        legend = [
            (COL_PLAYER, "玩家"), (COL_ENEMY, "敌人"), (COL_BOSS, "Boss"),
            (COL_OBJECTIVE, "任务目标"), (COL_SAFE, "净化点"), (COL_WALL, "墙体"),
            (COL_WATER, "污染水"), (COL_EXIT, "前进门"), (COL_BACK, "返回门"),
        ]
        lx, ly = px, py + size + 16
        for i, (c, label) in enumerate(legend):
            yy = ly + (i // 2) * 22
            xx = lx + (i % 2) * 150
            pygame.draw.rect(surface, c, (xx, yy + 3, 12, 12))
            surface.blit(font_small.render(label, True, (180, 190, 200)), (xx + 18, yy))

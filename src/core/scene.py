import math

import pygame

from src.ui.fonts import get_font

WATER_TILE_ID = 21   # 与 data/tiles.json 的 water_contaminated 对应


class Scene:
    """测试场景：世界边界、网格、放射源实体、净化点。

    M8 将扩展为 13 个区域的 Tilemap。已预留接口：
      - collision_layer / decor_layer：碰撞层（真实墙体）与装饰层（视觉）分离，
        小地图（M13）只读取 collision_layer，保证"装饰藤蔓不算墙"。
      - blocked(x, y, radius)：供玩家/敌人/A* 使用的碰撞查询。
    """

    def __init__(self, config):
        self.config = config
        # Tilemap 数据（M8 填充）。无 Tilemap 时为空。
        self.tile_size = 32
        self.cols = 0
        self.rows = 0
        self.collision_layer = None  # 二维布尔：True=真实墙体
        self.decor_layer = None      # 二维 int：装饰/地形视觉 id（旧）
        self.ground_layer = None     # 二维 int：地板/墙壁图块 id
        self.decal_layer = None      # 二维 int：污渍/藤蔓图块 id
        self.object_layer = None     # 二维 int：桶/终端图块 id
        self.assets = None           # AssetManager（由 GameManager 注入）
        self.emissive_tiles = []     # 自发光图块索引 [(cx, cy, tile_id)]
        self.emissive_enabled = True  # 画质设置：关闭后不叠加发光层
        self.zone_reveal = 1.0       # 辐射区显形系数（Q 扫描时变亮，默认 0=完全隐藏）
        self.anim_time = 0.0         # 发光/闪烁动画时钟（由 GameManager 每帧写入）
        self.reload_config(config)
        self.font = get_font(16)
        self.font_small = get_font(13)
        self._build_surfaces()

    def reload_config(self, config):
        self.config = config
        sc = config.get("scene.json")
        self.world_width = sc.get("world_width", 3000)
        self.world_height = sc.get("world_height", 2000)
        self.player_spawn = sc.get("player_spawn", [300, 300])
        self.purifiers = sc.get("purifiers", [])
        self.enemy_spawns = sc.get("enemy_spawns", [])
        rc = config.get("radiation_config.json")
        self.sources = rc.get("sources") or sc.get("radiation_zones", [])
        self.levels = rc.get("levels", {})
        self._load_tilemap(sc.get("tilemap"))

    # ------------------------------------------------------ Tilemap 预留接口（M8）
    def _load_tilemap(self, tilemap_ref):
        """加载区域 Tilemap。M8 实现：从 data/regions/*.json 读取碰撞层与装饰层。

        数据结构约定（M8 起生效）：
          {
            "tile_size": 32,
            "cols": 64, "rows": 48,
            "collision": ["1111...", ...],   # 每字符 '1'=墙 '0'=可通行
            "decor":     [[...], ...]        # 视觉层 id，仅用于渲染，不参与碰撞
          }
        """
        self.collision_layer = None
        self.decor_layer = None
        if not tilemap_ref:
            return
        # M8 接入真实数据；此处保持接口稳定
        # 详见 M8 实现
        pass

    def set_tilemap(self, tilemap):
        """外部（M8 区域加载器）注入 Tilemap 数据。"""
        if not tilemap:
            return
        self.tile_size = tilemap.get("tile_size", 32)
        self.cols = tilemap.get("cols", 0)
        self.rows = tilemap.get("rows", 0)
        coll = tilemap.get("collision")
        self.collision_layer = None
        if coll:
            self.collision_layer = []
            for row in coll:
                if isinstance(row, str):
                    self.collision_layer.append([c == "1" for c in row])
                else:
                    self.collision_layer.append([bool(c) for c in row])
        self.decor_layer = tilemap.get("decor")
        self.ground_layer = tilemap.get("ground_layer")
        self.decal_layer = tilemap.get("decal_layer")
        self.object_layer = tilemap.get("object_layer")
        # 水格掩码（核污染水）：供「涉水增污」判定，避免每帧比对图块 id
        self.water_layer = None
        if self.ground_layer:
            self.water_layer = [[1 if t == WATER_TILE_ID else 0 for t in row]
                                for row in self.ground_layer]
        self.theme = tilemap.get("theme", [50, 60, 70])
        self.region_name = tilemap.get("name", "")
        self._build_emissive_index()

    def load_region_tilemap(self, tilemap):
        """加载区域：更新尺寸、Tilemap、辐射区、敌人刷点、净化点、出入口。"""
        self.set_tilemap(tilemap)
        if not tilemap:
            return
        from src.world.region_builder import TILE
        self.world_width = tilemap["cols"] * TILE
        self.world_height = tilemap["rows"] * TILE
        self.sources = (tilemap.get("radiation_zones")
                        or tilemap.get("sources") or [])
        self.enemy_spawns = tilemap.get("enemy_spawns", [])
        self.purifiers = tilemap.get("purifiers", [])
        self._build_surfaces()

    def blocked(self, x, y, radius=0.0):
        """碰撞查询：无 Tilemap 时只做世界边界判定。"""
        if not (0 <= x <= self.world_width and 0 <= y <= self.world_height):
            return True
        if self.collision_layer is None:
            return False
        ts = self.tile_size
        # 采样圆形的四角与中心
        for dx, dy in ((0, 0), (-radius, 0), (radius, 0), (0, -radius), (0, radius)):
            cx = int((x + dx) // ts)
            cy = int((y + dy) // ts)
            if 0 <= cx < self.cols and 0 <= cy < self.rows:
                if self.collision_layer[cy][cx]:
                    return True
        return False

    # ------------------------------------------------------ 净化点
    def is_in_purifier(self, x, y):
        for p in self.purifiers:
            if (x - p["x"]) ** 2 + (y - p["y"]) ** 2 <= p.get("radius", 80) ** 2:
                return True
        return False

    def is_in_water(self, x, y):
        """该世界坐标是否位于核污染水面（涉水持续增污）。"""
        if self.water_layer is None:
            return False
        ts = self.tile_size
        cx, cy = int(x // ts), int(y // ts)
        if 0 <= cx < self.cols and 0 <= cy < self.rows:
            return self.water_layer[cy][cx] == 1
        return False

    def in_bounds(self, x, y):
        return 0 <= x <= self.world_width and 0 <= y <= self.world_height

    # ------------------------------------------------------ 渲染
    def _level_color(self, level):
        return self.levels.get(level, {}).get("color", [120, 120, 120])

    def _build_surfaces(self):
        """为每个辐射区预烘焙一张软边多边形贴图（不规则形状 + 渐隐光晕）。

        比逐帧画多边形便宜；多边形顶点来自 region_builder 生成的 polys。
        """
        from src.core.geometry import poly_bbox, poly_centroid
        self.source_surfaces = []
        for z in self.sources:
            color = self._level_color(z.get("level", "low"))
            polys = z.get("polys")
            if not polys:
                # 兼容旧圆形源
                r = int(z.get("radius", 300) * 0.85)
                if r <= 0:
                    continue
                surf = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
                for i in range(24):
                    frac = i / 24
                    rad = int(r * (1.0 - frac))
                    if rad > 0:
                        pygame.draw.circle(surf, (*color, int(34 * frac ** 2.0)), (r, r), rad)
                self.source_surfaces.append((z, surf, color, z.get("x", 0) - r, z.get("y", 0) - r, None))
                continue

            allpts = [p for poly in polys for p in poly]
            minx, miny, maxx, maxy = poly_bbox(allpts)
            falloff = float(z.get("falloff", 120.0))
            pad = falloff + 14
            ox, oy = minx - pad, miny - pad
            w = int(maxx - minx + pad * 2)
            h = int(maxy - miny + pad * 2)
            if w <= 0 or h <= 0:
                continue
            surf = pygame.Surface((w, h), pygame.SRCALPHA)
            local = [[(px - ox, py - oy) for (px, py) in poly] for poly in polys]
            extent = max(1.0, max(w, h) * 0.5)
            grow = falloff / extent
            # 由外向内叠画，形成软边光晕
            layers = 9
            for i in range(layers, 0, -1):
                frac = i / layers
                alpha = int(48 * ((1.0 - frac) ** 1.7))
                if alpha <= 0:
                    continue
                s = 1.0 + frac * grow
                for poly in local:
                    pcx, pcy = poly_centroid(poly)
                    pts = [(pcx + (px - pcx) * s, pcy + (py - pcy) * s) for (px, py) in poly]
                    pygame.draw.polygon(surf, (*color, alpha), pts)
            # 核心填充（区内统一淡色，示意"已被污染"）
            for poly in local:
                pygame.draw.polygon(surf, (*color, 44), poly)
                pygame.draw.polygon(surf, (*color, 150), poly, 2)
            self.source_surfaces.append((z, surf, color, ox, oy, local))

    def draw(self, surface, ox, oy):
        w, h = surface.get_width(), surface.get_height()
        grid = 100
        grid_color = (26, 30, 36)

        start_gx = int(ox // grid) * grid
        for gx in range(start_gx, int(ox) + w + grid, grid):
            sx = int(gx - ox)
            pygame.draw.line(surface, grid_color, (sx, 0), (sx, h))
        start_gy = int(oy // grid) * grid
        for gy in range(start_gy, int(oy) + h + grid, grid):
            sy = int(gy - oy)
            pygame.draw.line(surface, grid_color, (0, sy), (w, sy))

        # Tilemap 渲染（M8）
        if self.collision_layer is not None:
            self._draw_shell(surface, ox, oy)
            self._draw_tilemap(surface, ox, oy)

        pygame.draw.rect(
            surface, (80, 110, 140),
            pygame.Rect(int(-ox), int(-oy), self.world_width, self.world_height), 3,
        )

        # 辐射区（不规则多边形）光晕：显形系数由 Q 扫描控制
        from src.systems.radiation import zone_center
        reveal = getattr(self, "zone_reveal", 1.0)
        glow_alpha = int(255 * reveal)
        for z, surf, color, zx, zy, local in self.source_surfaces:
            surf.set_alpha(glow_alpha)
            surface.blit(surf, (int(zx - ox), int(zy - oy)))
            if local is None:
                # 旧圆形源的标记
                sx, sy = int(z.get("x", 0) - ox), int(z.get("y", 0) - oy)
                pygame.draw.circle(surface, (*color, 255), (sx, sy), 6)
                pygame.draw.circle(surface, (10, 10, 10), (sx, sy), 6, 2)
                continue
            # 区名标签（取质心）；显形度太低时不画
            if reveal < 0.22:
                continue
            cx, cy = zone_center(z)
            sx, sy = int(cx - ox), int(cy - oy)
            name = z.get("name", "")
            if name:
                txt = self.font_small.render(name, True, (*color, 255))
                txt.set_alpha(glow_alpha)
                r = txt.get_rect(center=(sx, sy))
                bg = pygame.Surface((r.width + 10, r.height + 4), pygame.SRCALPHA)
                bg.fill((8, 10, 14, int(170 * reveal)))
                surface.blit(bg, (r.x - 5, r.y - 2))
                surface.blit(txt, r)

        # 净化点
        for p in self.purifiers:
            px, py = int(p["x"] - ox), int(p["y"] - oy)
            r = p.get("radius", 80)
            ring = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
            pygame.draw.circle(ring, (80, 170, 255, 40), (r, r), r)
            pygame.draw.circle(ring, (100, 190, 255, 220), (r, r), r, 3)
            surface.blit(ring, ring.get_rect(center=(px, py)))
            txt = self.font_small.render("净化点", True, (120, 200, 255))
            surface.blit(txt, txt.get_rect(center=(px, py - 14)))

        # 出生点
        sx, sy = int(self.player_spawn[0] - ox), int(self.player_spawn[1] - oy)
        pygame.draw.circle(surface, (120, 200, 140), (sx, sy), 8, 2)

        # 机关（由 GameManager 注入 puzzles）
        from src.ui import props
        for p in getattr(self, "puzzles", []):
            px, py = int(p.x - ox), int(p.y - oy)
            color = (90, 200, 120) if p.solved else (255, 190, 70)
            sp = props.puzzle_sprite(getattr(p, "type", "valve"))
            # 底座阴影
            shadow = pygame.Surface((34, 12), pygame.SRCALPHA)
            pygame.draw.ellipse(shadow, (0, 0, 0, 95), (0, 0, 34, 12))
            surface.blit(shadow, (px - 17, py + 8))
            if sp is not None:
                surface.blit(sp, sp.get_rect(center=(px, py)))
                if p.solved:
                    # 已解开：绿色对勾角标
                    pygame.draw.circle(surface, (52, 150, 92), (px + 12, py + 12), 8)
                    pygame.draw.lines(surface, (236, 255, 244), False,
                                      [(px + 8, py + 12), (px + 11, py + 15), (px + 16, py + 9)], 2)
            else:
                pygame.draw.rect(surface, color, (px - 14, py - 14, 28, 28), 2)
                pygame.draw.circle(surface, color, (px, py), 5)
            label = p.name[:6]
            t = self.font_small.render(label, True, color)
            rect = t.get_rect(center=(px, py - 26))
            bg = pygame.Surface((rect.width + 8, rect.height + 2), pygame.SRCALPHA)
            bg.fill((8, 10, 14, 165))
            surface.blit(bg, (rect.x - 4, rect.y - 1))
            surface.blit(t, rect)

    def _draw_shell(self, surface, ox, oy):
        """地图以外的区域 → 「设施外壳」，而不是空白。

        摄像机为了让玩家永远在中央，允许在小地图上越界（见 `Camera._limit`）。
        越界后画面边缘会露出地图外的部分，直接空着就是刺眼的白/黑边；
        这里画成更暗的金属底板 + 与地图网格对齐的暗格 + 边界结构梁，
        看起来就是「这间厂房外面的壳体」，玩家不会觉得画面漏了。

        画在 tilemap **之前**，所以网格线可以放心地铺满全屏 —— 地图内部
        随后会被瓦片盖掉，只有地图外那部分看得见。
        """
        sw, sh = surface.get_width(), surface.get_height()
        mx0 = int(-ox)
        my0 = int(-oy)
        mx1 = mx0 + int(self.world_width)
        my1 = my0 + int(self.world_height)
        if mx0 <= 0 and my0 <= 0 and mx1 >= sw and my1 >= sh:
            return                      # 地图铺满屏幕，不用画

        base = (9, 10, 13)
        grid = (30, 34, 42)
        beam = (46, 53, 64)
        # 屏幕内地块以外的四条带（左右用地图纵向范围，避免与上下带重复填充）
        bands = (
            (0, 0, sw, my0),                                    # 上
            (0, my1, sw, sh - my1),                             # 下
            (0, my0, mx0, my1 - my0),                           # 左
            (mx1, my0, sw - mx1, my1 - my0),                    # 右
        )
        for bx, by, bw, bh in bands:
            if bw <= 0 or bh <= 0:
                continue
            pygame.draw.rect(surface, base, (bx, by, bw, bh))

        # 与地图瓦片对齐的暗格（32px）。整屏画，地图内部会被瓦片覆盖
        gs = max(16, int(self.tile_size))
        k = -(mx0 // gs) - 1
        while True:
            sx = mx0 + k * gs
            if sx >= sw:
                break
            if sx >= 0:
                pygame.draw.line(surface, grid, (sx, 0), (sx, sh - 1), 1)
            k += 1
        k = -(my0 // gs) - 1
        while True:
            sy = my0 + k * gs
            if sy >= sh:
                break
            if sy >= 0:
                pygame.draw.line(surface, grid, (0, sy), (sw - 1, sy), 1)
            k += 1

        # 结构梁：贴在地图外边界的实心钢带，让地图像「嵌」在外壳里
        pad = 8
        for rect in ((mx0 - pad, my0 - pad, int(self.world_width) + pad * 2, pad),
                     (mx0 - pad, my1, int(self.world_width) + pad * 2, pad),
                     (mx0 - pad, my0 - pad, pad, int(self.world_height) + pad * 2),
                     (mx1, my0 - pad, pad, int(self.world_height) + pad * 2)):
            pygame.draw.rect(surface, beam, rect)

    def _draw_tilemap(self, surface, ox, oy):
        """分层渲染：Ground（地板/墙）→ Decals（污渍/藤蔓）→ Objects（桶/终端）。

        贴图来自 AssetManager；缺图时回退纯色块，保证不崩。
        """
        ts = self.tile_size
        w, h = surface.get_width(), surface.get_height()
        theme = getattr(self, "theme", [50, 60, 70])
        floor_col = tuple(max(0, c - 20) for c in theme)
        wall_col = tuple(min(255, c + 30) for c in theme)
        c0 = max(0, int(ox // ts))
        c1 = min(self.cols, int((ox + w) // ts) + 1)
        r0 = max(0, int(oy // ts))
        r1 = min(self.rows, int((oy + h) // ts) + 1)

        am = self.assets
        ground = self.ground_layer
        decal = self.decal_layer
        obj = self.object_layer

        # ---- Ground ----
        for ry in range(r0, r1):
            for cx in range(c0, c1):
                sx = int(cx * ts - ox)
                sy = int(ry * ts - oy)
                tile = am.tile_by_id(ground[ry][cx]) if (am and ground) else None
                if tile is not None:
                    if tile.get_width() != ts:
                        tile = pygame.transform.scale(tile, (ts, ts))
                    surface.blit(tile, (sx, sy))
                else:
                    col = wall_col if self.collision_layer[ry][cx] else floor_col
                    pygame.draw.rect(surface, col, (sx, sy, ts, ts))

        # ---- Decals ----
        if am and decal:
            for ry in range(r0, r1):
                for cx in range(c0, c1):
                    tid = decal[ry][cx]
                    if tid:
                        s = am.tile_by_id(tid)
                        if s is not None:
                            surface.blit(s, (int(cx * ts - ox), int(ry * ts - oy)))

        # ---- Objects ----
        if am and obj:
            for ry in range(r0, r1):
                for cx in range(c0, c1):
                    tid = obj[ry][cx]
                    if tid:
                        s = am.tile_by_id(tid)
                        if s is not None:
                            surface.blit(s, (int(cx * ts - ox), int(ry * ts - oy)))

        # ---- Emissive（发光 / 闪烁：辐射桶绿光、终端闪屏、应急灯）----
        self._draw_emissive(surface, ox, oy, r0, r1, c0, c1)

    def _build_emissive_index(self):
        """预计算自发光图块坐标（辐射桶/终端/应急灯），避免每帧全图扫描。"""
        self.emissive_tiles = []
        am = self.assets
        if am is None:
            return
        for layer in (self.ground_layer, self.object_layer):
            if not layer:
                continue
            for y, row in enumerate(layer):
                for x, tid in enumerate(row):
                    if tid and am.emissive_of(tid):
                        self.emissive_tiles.append((x, y, tid))

    def _draw_emissive(self, surface, ox, oy, r0, r1, c0, c1):
        """为带 emissive 元数据的图块叠加脉动/闪烁光晕（数据驱动，代码零硬编码）。"""
        am = self.assets
        if am is None or not self.emissive_tiles or not self.emissive_enabled:
            return
        t = getattr(self, "anim_time", 0.0)
        ts = self.tile_size
        for (cx, cy, tid) in self.emissive_tiles:
            if not (c0 <= cx < c1 and r0 <= cy < r1):
                continue
            e = am.emissive_of(tid)
            glow = am.emissive_surface(tid)
            if glow is None:
                continue
            glow.set_alpha(self._emissive_alpha(e, t))
            cxp = int(cx * ts - ox) + ts // 2
            cyp = int(cy * ts - oy) + ts // 2
            surface.blit(glow, glow.get_rect(center=(cxp, cyp)))

    @staticmethod
    def _emissive_alpha(e, t):
        hz = e.get("pulse_hz", 1.2)
        base = e.get("alpha", 90)
        if e.get("mode") == "flicker":
            # 双频叠加 → 无规律闪烁；低于阈值时几乎熄灭（应急灯接触不良感）
            k = (math.sin(t * hz * 2 * math.pi * 0.37)
                 + math.sin(t * hz * 2 * math.pi * 1.13)) * 0.25 + 0.5
            if k < 0.32:
                k = 0.05
            f = k
        else:
            f = 0.5 + 0.5 * math.sin(t * hz * 2 * math.pi)
        return int(max(0, min(255, base * (0.25 + 0.75 * f))))

    def _draw_decor(self, surface, did, sx, sy):
        ts = self.tile_size
        if did == 1:  # 管道
            pygame.draw.line(surface, (70, 90, 100), (sx + 4, sy + ts // 2),
                             (sx + ts - 4, sy + ts // 2), 3)
        elif did == 2:  # 格栅
            pygame.draw.rect(surface, (48, 54, 62), (sx + 6, sy + 6, ts - 12, ts - 12), 1)
        elif did == 3:  # 污渍
            pygame.draw.circle(surface, (44, 52, 56), (sx + ts // 2, sy + ts // 2), 4)
        elif did == 4:  # 电缆
            pygame.draw.line(surface, (80, 70, 50), (sx + 2, sy + 8), (sx + ts - 2, sy + ts - 8), 2)

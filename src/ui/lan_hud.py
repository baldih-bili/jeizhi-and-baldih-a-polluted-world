"""联机专用 HUD（第四阶段）：顶部全员状态面板 + 屏幕边缘队友追踪箭头。

两条铁律：
1. **每帧只读，不改世界**。这里不碰玩家/敌人，只根据 `lan.team_rows()` 画。
2. **不缓存 surface 以外的状态**。文字每帧 render 一次在 4 人规模下完全可接受
   （比维护一堆「脏标记」更不容易出 bug），只有整块底板做了复用。
"""

import math

import pygame

from src.ui.fonts import get_font

_CARD_W = 206
_CARD_H = 46
_CARD_GAP = 8
_PANEL_TOP = 8


class LanHUD:
    def __init__(self, config, screen_size):
        self.config = config
        self.sw, self.sh = screen_size
        sync = (config.get("net.json") or {}).get("sync", {})
        self.margin = int(sync.get("edge_margin", 58))
        self.font = get_font(13)
        self.font_small = get_font(11)
        self.font_tiny = get_font(10)
        self.font_big = get_font(22)
        self.font_mid = get_font(15)
        self._panel = None
        self._panel_size = (0, 0)

    # ============================================================ 顶部状态面板
    def draw(self, surface, game):
        rows = game.lan.team_rows(game)
        self._draw_phase(surface, game)
        if getattr(game, "lan_downed", False):
            self._draw_downed(surface, game)
        if len(rows) <= 1:
            return                      # 单人房主不必占屏幕
        self._draw_panel(surface, rows)
        self._draw_edge_arrows(surface, game, rows)

    # ------------------------------------------------------------ 阵亡等待
    def _draw_downed(self, surface, game):
        """正式阶段阵亡：一行大标题 + 回归方式，明确「你还在这场对局里」。

        不做全屏黑屏 —— 那不是结算，队友还在跑，屏幕必须能看见他们。
        """
        lan = game.lan
        if lan.death_policy == "next_region":
            sub = "等待队友进入下一张地图 · 届时在新的出生点归队"
        else:
            sub = f"{max(0.0, game.downed_timer):.1f} 秒后在本图出生点复活"
        title = self.font_big.render("你已阵亡", True, (238, 132, 116))
        line = self.font_mid.render(sub, True, (216, 196, 184))
        cx, cy = self.sw // 2, int(self.sh * 0.34)
        box = pygame.Rect(0, 0, max(title.get_width(), line.get_width()) + 64, 74)
        box.center = (cx, cy)
        layer = pygame.Surface(box.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (14, 8, 8, 176), layer.get_rect(), border_radius=8)
        pygame.draw.rect(layer, (168, 64, 56, 150), layer.get_rect(), 1, border_radius=8)
        surface.blit(layer, box.topleft)
        surface.blit(title, title.get_rect(center=(cx, cy - 12)))
        surface.blit(line, line.get_rect(center=(cx, cy + 18)))

    # ------------------------------------------------------------ 阶段提示条
    def _draw_phase(self, surface, game):
        """集结区 / 旁观等待 / 难度：贴在顶部面板下方的一条提示。

        这几个状态是「现在该干什么」的唯一指引，玩家不看日志也得知道
        房主按 Enter 才开始、等队友时要站着别动。
        """
        lan = game.lan
        if not lan.in_game:
            return
        # 联机里覆盖式界面（背包/机关/PDA…）也不暂停世界，所以这些界面照样提示
        name = getattr(game.machine.current_name, "name", "")
        overlay = name in ("INVENTORY", "JOURNAL", "MAP", "PDA", "PUZZLE",
                           "DIALOG", "SETTINGS")
        if name != "PLAYING" and not overlay:
            return
        text = ""
        color = (176, 200, 216)
        if lan.spectating:
            need = lan.need_count()
            text = f"等待队友抵达出口（{len(lan.arrived)}/{need}）· 你已进入旁观"
            color = (250, 214, 130)
        elif getattr(game, "lan_downed", False):
            if lan.death_policy == "next_region":
                need = lan.need_count()
                text = (f"阵亡 · 等待队友进入下一张地图"
                        f"（已抵达 {len(lan.arrived)}/{need}）")
            else:
                text = f"阵亡 · {max(0.0, game.downed_timer):.1f} 秒后在本图出生点复活"
            color = (240, 150, 130)
        elif lan.same_zone() is False:
            # 分图探索：队友在更远的图里，这里给出唯一还能做的事
            tz = lan.team_latest_zone
            text = (f"队伍在前方 · {game.region_mgr.region_name(tz)}"
                    f"　按 [Enter] 返回队友身边")
            color = (250, 214, 130)
        elif lan.is_warmup():
            who = "房主按 Enter 开始对局" if lan.host is not None else "等待房主开始对局"
            text = f"集结区 · 可互相试枪  |  {who}  |  难度：{lan.difficulty_label()}"
            color = (150, 212, 244)
        elif overlay:
            # 覆盖式界面在联机中不暂停：队友与怪物都还在跑，这条必须说清
            text = "联机中 · 界面不暂停世界，怪物与队友不会等你"
            color = (150, 178, 200)
        else:
            return
        img = self.font.render(text, True, color)
        # 放屏幕下方居中：顶部已经被队友卡片 + 反应堆状态条占满，
        # 底部中间是空的（生命条在左、弹药在右、操作提示在最底一行）
        y = self.sh - (96 if overlay else 118)
        rect = img.get_rect(center=(self.sw // 2, y))
        bg = rect.inflate(24, 10)
        layer = pygame.Surface(bg.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (10, 14, 19, 190), layer.get_rect(), border_radius=6)
        pygame.draw.rect(layer, (*color, 90), layer.get_rect(), 1, border_radius=6)
        surface.blit(layer, bg.topleft)
        surface.blit(img, rect)

    def _draw_panel(self, surface, rows):
        n = max(1, len(rows))
        # 最多 8 人：人多了卡片就按可用宽度等比缩，绝不溢出屏幕
        avail = self.sw - 40
        cw = min(_CARD_W, (avail - (n - 1) * _CARD_GAP) // n)
        total_w = n * cw + (n - 1) * _CARD_GAP
        x0 = (self.sw - total_w) // 2
        y = _PANEL_TOP

        bg = pygame.Rect(x0 - 10, y - 6, total_w + 20, _CARD_H + 12)
        layer = pygame.Surface(bg.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (8, 12, 16, 168), layer.get_rect(), border_radius=8)
        pygame.draw.rect(layer, (58, 74, 88, 170), layer.get_rect(), 1, border_radius=8)
        surface.blit(layer, bg.topleft)

        for i, p in enumerate(rows):
            rect = pygame.Rect(x0 + i * (cw + _CARD_GAP), y, cw, _CARD_H)
            self._draw_card(surface, rect, p)

    def _draw_card(self, surface, rect, p):
        dead = not p["alive"]
        tint = (96, 104, 112) if dead else p["color"]
        pygame.draw.rect(surface, (18, 24, 30), rect, border_radius=5)
        pygame.draw.rect(surface, tint if p["is_self"] else (44, 56, 66),
                         rect, 2 if p["is_self"] else 1, border_radius=5)

        # 颜色方块 + 编号
        chip = pygame.Rect(rect.x + 8, rect.y + 8, 16, 16)
        pygame.draw.rect(surface, tint, chip, border_radius=3)
        if dead:
            pygame.draw.line(surface, (40, 44, 48), chip.topleft, chip.bottomright, 2)
            pygame.draw.line(surface, (40, 44, 48), chip.topright, chip.bottomleft, 2)

        tag = self.font_small.render(f"P{p['slot']}", True, (150, 162, 174))
        surface.blit(tag, (rect.x + 28, rect.y + 9))

        # 昵称（截断，防止长昵称把 HP 挤出卡片；人多了卡片变窄，按宽度算）
        name = p["name"]
        max_chars = max(3, min(8, (rect.width - 78) // 13))
        if len(name) > max_chars:
            name = name[:max_chars - 1] + "…"
        col = (128, 134, 142) if dead else (226, 236, 244)
        nm = self.font.render(name, True, col)
        surface.blit(nm, (rect.x + 28 + tag.get_width() + 6, rect.y + 7))

        if dead:
            d = self.font.render("已阵亡", True, (214, 108, 96))
            surface.blit(d, (rect.right - d.get_width() - 10, rect.y + 7))
            pygame.draw.line(surface, (72, 78, 84),
                             (rect.x + 8, rect.y + 30), (rect.right - 8, rect.y + 30), 1)
            return

        # 分图探索：队友在另一张图，血量/弹药依然有效，但画个标记
        # 表明「看不到人」是因为不在同一张地图，而不是渲染丢了
        if not p.get("here", True):
            tag = self.font_tiny.render("在另一区域", True, (156, 168, 182))
            surface.blit(tag, (rect.x + 9, rect.y + 29))
            return

        # 第二行：HP / RAD / AMMO —— 按实际字宽顺序排，装不下就逐级缩短，
        # 绝不让文字溢出卡片（138 宽的卡放不下 "HP 100000/100000" 这种极端值）
        hp_col = (208, 72, 64)
        ratio = max(0.0, min(1.0, p["hp"] / max(1.0, p["max_hp"])))
        if ratio > 0.35:
            hp_col = (104, 200, 128)
        rad_col = (140, 210, 150) if p["rad"] < 800 else (232, 150, 90)
        segs = [(f"HP {int(min(p['hp'], 9999))}/{int(p['max_hp'])}", hp_col),
                (f"RAD {int(p['rad'])}", rad_col),
                (f"AMMO {int(p['ammo'])}/{int(p['reserve'])}", (176, 196, 216))]
        texts = self._fit(segs, rect.w - 18)
        x = rect.x + 9
        for text, (_, color) in zip(texts, segs):
            t = self.font_tiny.render(text, True, color)
            surface.blit(t, (x, rect.y + 29))
            x += t.get_width() + 8

    def _fit(self, segs, avail):
        """三段文字太宽时，按「去分母 → 去前缀」的顺序逐级收缩。"""
        texts = [s for s, _ in segs]
        for step in range(4):
            total = sum(self.font_tiny.size(t)[0] for t in texts) + 8 * (len(texts) - 1)
            if total <= avail:
                break
            if step == 0:
                texts[0] = texts[0].split("/")[0]
            elif step == 1:
                texts[2] = texts[2].replace("AMMO ", "")
            elif step == 2:
                texts[1] = texts[1].replace("RAD ", "R")
        return texts

    # ============================================================ 屏幕边缘追踪
    def _draw_edge_arrows(self, surface, game, rows):
        cam = game.camera
        cx, cy = self.sw / 2.0, self.sh / 2.0
        ix = self.sw / 2.0 - self.margin
        iy = self.sh / 2.0 - self.margin

        for p in rows:
            if p["is_self"]:
                continue
            if not p.get("here", True):
                # 在另一张图里：坐标属于那张地图，画箭头会指到空气上
                continue
            sx, sy = cam.world_to_screen(p["x"], p["y"])   # 世界 → 窗口（含缩放）
            if 0 <= sx <= self.sw and 0 <= sy <= self.sh:
                continue                     # 在视野内：头顶昵称已经够了
            dx, dy = sx - cx, sy - cy
            if abs(dx) < 1e-3 and abs(dy) < 1e-3:
                continue
            t = min(ix / max(abs(dx), 1e-3), iy / max(abs(dy), 1e-3))
            px = max(self.margin, min(self.sw - self.margin, cx + dx * t))
            py = max(self.margin + 60, min(self.sh - self.margin, cy + dy * t))
            # 右上角是小地图：箭头掉进去会被压住，往下让一让
            if px > self.sw - 268 and py < 236:
                py = 246
            self._arrow(surface, px, py, math.atan2(dy, dx), p)

    def _arrow(self, surface, px, py, ang, p):
        col = p["color"] if p["alive"] else (120, 128, 136)
        size = 15
        # 指向队友的三角形（尖头朝 ang 方向）
        tip = (px + math.cos(ang) * size, py + math.sin(ang) * size)
        left = (px + math.cos(ang + 2.5) * size, py + math.sin(ang + 2.5) * size)
        right = (px + math.cos(ang - 2.5) * size, py + math.sin(ang - 2.5) * size)
        pygame.draw.polygon(surface, (10, 14, 18), [(int(tip[0]) + 1, int(tip[1]) + 1),
                                                   (int(left[0]) + 1, int(left[1]) + 1),
                                                   (int(right[0]) + 1, int(right[1]) + 1)])
        pygame.draw.polygon(surface, col, [tip, left, right])
        pygame.draw.polygon(surface, (12, 16, 20), [tip, left, right], 1)

        label = f"P{p['slot']}"
        t = self.font.render(label, True, col)
        lx = px - math.cos(ang) * 22
        ly = py - math.sin(ang) * 22
        box = t.get_rect(center=(int(lx), int(ly)))
        bg = box.inflate(10, 4)
        layer = pygame.Surface(bg.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (8, 12, 16, 190), layer.get_rect(), border_radius=3)
        pygame.draw.rect(layer, (*col, 190), layer.get_rect(), 1, border_radius=3)
        surface.blit(layer, bg.topleft)
        surface.blit(t, box)

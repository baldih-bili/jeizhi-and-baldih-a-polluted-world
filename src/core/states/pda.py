"""PDA 工作台界面（M10 · 鼠标化版）：查看武器属性、装/卸改装件、数值优化、商店。

模式：
  weapons  —— 武器列表（点选 / ↑↓ / 滚轮；再点一次或 Enter 进入改装台）
  mods     —— 按槽位分类的改装件列表（点分类标签 / A·D 切换；点条目安装，已装则卸下）
  optimize —— 数值优化浮层（点条目或右侧按钮，花废料换永久成长）
  shop     —— 商店（B 进入 / 点顶部按钮）

鼠标：左键点击任意条目与按钮，滚轮滚动列表；键盘操作全部保留。
所有列表都做了**滚动窗口 + 裁剪**：条数超出可视区时只画窗口内的行，
不会再像旧版那样一路往下画、压在分类标签和武器列表上。
"""

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font

SLOT_LABEL = {
    "barrel": "枪管", "core": "能量核心", "sight": "瞄具",
    "grip": "握把/弹匣", "special": "特殊",
}
SLOT_ORDER = ["barrel", "core", "sight", "grip", "special"]

# 属性中文名与显示格式（用于工作台属性对比）
STAT_LABEL = {
    "damage": ("伤害", "{:.0f}"),
    "bullet_speed": ("弹速", "{:.0f}"),
    "spread_degrees": ("散布", "{:.1f}°"),
    "recoil": ("后坐力", "{:.1f}"),
    "fire_rate": ("射击间隔", "{:.2f}s"),
    "reload_time": ("换弹", "{:.2f}s"),
    "magazine_size": ("弹匣", "{:.0f}"),
    "reserve_bonus": ("备弹加成", "{:.0f}"),
    "range": ("射程", "{:.0f}"),
    "noise_radius": ("噪音半径", "{:.0f}"),
    "pellets": ("弹丸数", "{:.0f}"),
    "heat_gain": ("过热系数", "{:.2f}"),
}
EFFECT_LABEL = {
    "lifesteal": "击杀回血 {:.0f}",
    "cleanse": "击杀净化 {:.0f}",
    "rad_to_damage": "辐射转伤害 +{0:.0%}/点",
    "thermal_highlight": "辐射区敌人高亮",
    "reveal_sources": "透视辐射源 {:d}px",
}

W_ROW_H = 32           # 武器行高（单行：名称 + 关键数值）
MOD_ROW_H = 24         # 改装件行高
OPT_ROW_H = 56         # 数值优化行高
LIST_TOP = 104         # 上半区（武器 / 槽位）起始 y


class PDAState(State):
    update_world = False
    update_world_in_lan = True     # 联机里开工作台不暂停世界

    def __init__(self, game):
        super().__init__(game)
        self.font = get_font(16)
        self.font_small = get_font(13)
        self.font_title = get_font(26)
        self.mode = "weapons"     # weapons / mods / optimize / shop
        self.w_index = 0
        self.slot_index = 0
        self.mod_index = 0
        self.opt_index = 0
        self.shop_index = 0
        # 绘制帧建立的可点击区与滚动区（绘制即布局，鼠标命中用这两张表）
        self._hot = []            # [(rect, kind, value)]
        self._zones = []          # [(rect, zone_name)]
        self._hover = None        # (kind, value)

    def on_enter(self, prev_state=None):
        self.mode = "weapons"
        self.w_index = self.game.weapon.current
        self.slot_index = 0
        self.mod_index = 0
        self._hot = []
        self._zones = []
        self._hover = None
        self.game.audio.play("ui_confirm")

    # ---------------------------------------------------------- 查询
    def _owned_mods(self):
        """背包里持有的改装件 id（含已装在武器上的，避免读档后看不到）。"""
        g = self.game
        owned, seen = [], set()
        for s in g.inventory.slots:
            if s is not None and s.item.category == "mod":
                mid = s.item.id
                if mid not in seen:
                    seen.add(mid)
                    owned.append(mid)
        for ws in g.weapon.weapon_states:
            for slot, mid in ws.mods.items():
                if slot in ("bonus", "effects") or not isinstance(mid, str):
                    continue
                if mid not in seen:
                    seen.add(mid)
                    owned.append(mid)
        return owned

    def _current_slot(self):
        return SLOT_ORDER[self.slot_index % len(SLOT_ORDER)]

    def _mods_for_slot(self):
        """当前分类下、玩家已持有的改装件（按 tier 排序）。"""
        slot = self._current_slot()
        g = self.game
        out = [m for m in self._owned_mods()
               if (g.mods.get_mod(m) or {}).get("slot") == slot]
        out.sort(key=lambda m: (g.mods.get_mod(m).get("tier", 9),
                                g.mods.get_mod(m).get("name", "")))
        return out

    # ---------------------------------------------------------- 布局辅助
    def _sep_y(self):
        """上半区 / 配件库的分界线（720p 下 = 417，与旧版 418 基本一致）。"""
        return max(300, int(self.game.sh * 0.58))

    def _half(self):
        return self.game.sw // 2

    @staticmethod
    def _scrollbar(surface, x, top, height, start, visible, total):
        """右侧细滚动条：条数没超出可视区就不画。"""
        if total <= visible or height <= 8:
            return
        pygame.draw.rect(surface, (40, 46, 54), (x, top, 4, height), border_radius=2)
        h = max(18, int(height * visible / float(total)))
        pos = int((height - h) * start / float(max(1, total - visible)))
        pygame.draw.rect(surface, (150, 170, 190), (x, top + pos, 4, h), border_radius=2)

    @staticmethod
    def _window(count, index, rows):
        """把选中项附近的窗口算出来：返回 (start, visible_count)。"""
        if count <= rows:
            return 0, count
        start = max(0, min(index - rows // 2, count - rows))
        return start, rows

    def _is_hover(self, kind, value):
        return self._hover is not None and self._hover == (kind, value)

    # ---------------------------------------------------------- 输入
    def handle_event(self, event):
        g = self.game
        k = g.keys

        if event.type == pygame.MOUSEWHEEL:
            return self._on_wheel(event)
        if event.type == pygame.MOUSEMOTION:
            self._update_hover(event.pos)
            return True                     # 面板是模态，别把移动透给世界
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            return self._on_click(event.pos)

        if event.type != pygame.KEYDOWN:
            return False
        if k.match(event, "pda") or (k.match(event, "cancel") and self.mode == "weapons"):
            g.machine.change(GameState.PLAYING)
            return True
        if k.match(event, "cancel"):
            # 数值优化是从改装台里打开的浮层：Esc 先退回改装台，再退才回武器列表
            self.mode = "mods" if self.mode == "optimize" else "weapons"
            g.audio.play("ui_cancel")
            return True

        weapons = g.weapon.weapon_states

        # 数值优化面板（U 开关）：改装界面里随时可开
        if k.match(event, "optimize") and self.mode in ("weapons", "mods", "optimize"):
            if self.mode == "optimize":
                self.mode = "mods"
            else:
                self.mode = "optimize"
                self.opt_index = 0
            g.audio.play("ui_confirm")
            return True

        if k.match(event, "shop") and self.mode != "shop":
            self.mode = "shop"
            self.shop_index = 0
            g.audio.play("ui_confirm")
            return True

        if self.mode == "weapons":
            if not weapons:
                return True
            if k.match(event, "menu_up"):
                self.w_index = (self.w_index - 1) % len(weapons)
                g.audio.play("ui_move")
            elif k.match(event, "menu_down"):
                self.w_index = (self.w_index + 1) % len(weapons)
                g.audio.play("ui_move")
            elif k.match(event, "confirm") or k.match(event, "menu_right"):
                self.mode = "mods"
                self.mod_index = 0
                g.audio.play("ui_confirm")

        elif self.mode == "mods":
            mods = self._mods_for_slot()
            if mods:
                if k.match(event, "menu_up"):
                    self.mod_index = (self.mod_index - 1) % len(mods)
                    g.audio.play("ui_move")
                elif k.match(event, "menu_down"):
                    self.mod_index = (self.mod_index + 1) % len(mods)
                    g.audio.play("ui_move")
                elif k.match(event, "confirm"):
                    self._install(mods[self.mod_index])
                elif k.match(event, "delete_save"):
                    self._uninstall_slot()
            # ←→ 切换分类标签
            if k.match(event, "menu_left"):
                self.slot_index = (self.slot_index - 1) % len(SLOT_ORDER)
                self.mod_index = 0
                g.audio.play("ui_move")
            elif k.match(event, "menu_right"):
                self.slot_index = (self.slot_index + 1) % len(SLOT_ORDER)
                self.mod_index = 0
                g.audio.play("ui_move")

        elif self.mode == "optimize":
            opts = g.upgrades.options
            if k.match(event, "upgrade_all"):
                self._optimize_all()
                return True
            if opts:
                if k.match(event, "menu_up"):
                    self.opt_index = (self.opt_index - 1) % len(opts)
                    g.audio.play("ui_move")
                elif k.match(event, "menu_down"):
                    self.opt_index = (self.opt_index + 1) % len(opts)
                    g.audio.play("ui_move")
                elif k.match(event, "confirm"):
                    self._optimize(opts[self.opt_index]["key"])

        elif self.mode == "shop":
            goods = g.shop.available()
            if goods:
                if k.match(event, "menu_up"):
                    self.shop_index = (self.shop_index - 1) % len(goods)
                    g.audio.play("ui_move")
                elif k.match(event, "menu_down"):
                    self.shop_index = (self.shop_index + 1) % len(goods)
                    g.audio.play("ui_move")
                elif k.match(event, "confirm"):
                    self._buy(goods[self.shop_index])
        return True

    # ---------------------------------------------------------- 鼠标
    def _update_hover(self, pos):
        self._hover = None
        for rect, kind, value in reversed(self._hot):
            if rect.collidepoint(pos):
                self._hover = (kind, value)
                return

    def _on_click(self, pos):
        for rect, kind, value in reversed(self._hot):
            if rect.collidepoint(pos):
                return self._activate(kind, value)
        return True                      # 模态：点空白也吞掉

    def _on_wheel(self, event):
        g = self.game
        # pygame 的 MOUSEWHEEL 事件不带坐标；测试里可以塞一个 pos 进去指定滚动位置
        pos = getattr(event, "pos", None) or pygame.mouse.get_pos()
        mx, my = pos
        zone = self.mode if self.mode in ("weapons", "mods", "optimize", "shop") else "weapons"
        for rect, name in reversed(self._zones):
            if rect.collidepoint(mx, my):
                zone = name
                break
        step = -1 if event.y > 0 else 1
        if zone == "weapons":
            n = len(g.weapon.weapon_states)
            if n:
                new = max(0, min(n - 1, self.w_index + step))
                if new != self.w_index:
                    self.w_index = new
                    g.audio.play("ui_move")
        elif zone == "mods":
            n = len(self._mods_for_slot())
            if n:
                new = max(0, min(n - 1, self.mod_index + step))
                if new != self.mod_index:
                    self.mod_index = new
                    g.audio.play("ui_move")
        elif zone == "optimize":
            n = len(g.upgrades.options)
            if n:
                new = max(0, min(n - 1, self.opt_index + step))
                if new != self.opt_index:
                    self.opt_index = new
                    g.audio.play("ui_move")
        elif zone == "shop":
            n = len(g.shop.available())
            if n:
                new = max(0, min(n - 1, self.shop_index + step))
                if new != self.shop_index:
                    self.shop_index = new
                    g.audio.play("ui_move")
        return True

    def _activate(self, kind, value):
        g = self.game
        if kind == "close":
            g.machine.change(GameState.PLAYING)
        elif kind == "mode":
            if value == "optimize":
                if self.mode == "optimize":
                    self.mode = "mods"
                else:
                    self.mode = "optimize"
                    self.opt_index = 0
                g.audio.play("ui_confirm")
            elif value == "shop":
                self.mode = "shop"
                self.shop_index = 0
                g.audio.play("ui_confirm")
            else:
                self.mode = value
                g.audio.play("ui_confirm")
        elif kind == "weapon":
            if self.w_index == value and self.mode == "mods":
                self.mode = "weapons"
            elif self.w_index == value:
                self.mode = "mods"
                self.mod_index = 0
            else:
                self.w_index = value
                self.mod_index = 0
            g.audio.play("ui_move")
        elif kind == "slot":
            if self.slot_index != value:
                self.slot_index = value
                self.mod_index = 0
                g.audio.play("ui_move")
        elif kind == "mod":
            mods = self._mods_for_slot()
            idx = int(value)
            if 0 <= idx < len(mods):
                self.mod_index = idx
                mid = mods[idx]
                ws = g.weapon.weapon_states[self.w_index]
                if ws.mods.get((g.mods.get_mod(mid) or {}).get("slot")) == mid:
                    self._uninstall_slot()      # 再点一次已装的 = 卸下
                else:
                    self._install(mid)
        elif kind == "opt":
            opts = g.upgrades.options
            idx = int(value)
            if 0 <= idx < len(opts):
                self.opt_index = idx
                self._optimize(opts[idx]["key"])
        elif kind == "opt_all":
            self._optimize_all()
        elif kind == "shop":
            goods = g.shop.available()
            idx = int(value)
            if 0 <= idx < len(goods):
                self.shop_index = idx
                self._buy(goods[idx])
        return True

    # ---------------------------------------------------------- 操作
    def _install(self, mod_id):
        g = self.game
        ws = g.weapon.weapon_states[self.w_index]
        ok, msg = g.mods.install(ws, mod_id)
        if ok:
            # 改装即时生效：弹匣/备弹按新属性回收，避免出现 ammo > 容量
            ws.ammo = min(ws.ammo, ws.magazine)
            ws.reserve = min(ws.reserve, ws.reserve_cap)
        g.toast(msg)
        g.audio.play("ui_confirm" if ok else "ui_cancel")

    def _uninstall_slot(self):
        g = self.game
        slot = self._current_slot()
        ws = g.weapon.weapon_states[self.w_index]
        if g.mods.uninstall(ws, slot):
            ws.ammo = min(ws.ammo, ws.magazine)
            g.toast(f"已卸下 {SLOT_LABEL.get(slot, slot)} 改装件")
            g.audio.play("ui_cancel")
        else:
            g.toast(f"{SLOT_LABEL.get(slot, slot)} 槽位为空")
            g.audio.play("ui_cancel")

    def _optimize(self, key):
        """花废料优化一项数值：成功即时生效并回显，失败给出具体原因。"""
        g = self.game
        ws = g.weapon.weapon_states[self.w_index]
        ok, msg = g.upgrades.upgrade(g, ws, key)
        g.toast(msg)
        g.audio.play("buy" if ok else "ui_cancel")
        return ok

    def _optimize_all(self):
        """一键升级：按轮转把背包里的废料花到「再也升不动」为止。

        为什么不是「只升当前选中项」：需求是「根据背包废料自动升级到废料足够的
        最高等级」，那就该把能升的都升了 —— 轮转顺序保证每项都吃到一点，最后
        富余的废料落在无上限的弹容量 / 伤害上。
        """
        g = self.game
        ws = g.weapon.weapon_states[self.w_index]
        n, spent, last = g.upgrades.upgrade_all(g, ws)
        if n:
            g.toast(f"一键升级完成：{n} 次 · 消耗 {spent} {g.upgrades.currency_name}")
            g.audio.play("buy")
        else:
            owned = g.inventory.count(g.upgrades.currency)
            g.toast(f"{g.upgrades.currency_name}不足或已全部触底"
                    f"（每次需 {g.upgrades.cost}，现有 {owned}）")
            g.audio.play("ui_cancel")
        return n

    def _buy(self, good):
        g = self.game
        ok, msg = g.shop.buy(g, good)
        g.toast(msg)
        g.audio.play("buy" if ok else "ui_cancel")

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        self._hot = []
        self._zones = []

        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, g.overlay_alpha(238)))
        surface.blit(overlay, (0, 0))

        title = self.font_title.render("PDA · 改装工作台", True, (220, 235, 240))
        surface.blit(title, (60, 22))
        self._draw_toolbar(surface)

        if self.mode == "shop":
            self._draw_shop(surface)
            self._draw_hint(surface, "点击商品 / ↑↓ / 滚轮 选择 · Enter 或点击购买 · ← / Esc 关闭")
            return

        self._draw_weapon_list(surface)
        self._draw_slots(surface)
        if self.mode == "optimize":
            # 优化是浮层：底下的武器/槽位仍然画出来当背景参考
            self._draw_optimize(surface)
            self._draw_hint(surface, "点击条目或「优化」按钮 · ↑↓ / 滚轮 选择 · U / Esc 返回改装台")
        else:
            self._draw_mod_list(surface)
            self._draw_hint(surface, "点击选择 · 滚轮滚动 · Enter 安装 · Backspace 卸下 · "
                                     "A/D 切分类 · U 优化 · B 商店 · Esc 返回")

    def _draw_hint(self, surface, text):
        g = self.game
        surface.blit(self.font_small.render(text, True, (130, 140, 150)), (60, g.sh - 28))

    def _draw_toolbar(self, surface):
        """右上角工具条：货币 + 三个可点按钮（数值优化 / 商店 / 关闭）。"""
        g = self.game
        cur = g.shop.currency_name
        tabs = [("数值优化 U", "optimize"), ("商店 B", "shop"), ("关闭 N", "close")]
        x = g.sw - 56
        for label, kind in reversed(tabs):
            tw = self.font_small.size(label)[0] + 22
            x -= tw
            rect = pygame.Rect(x, 20, tw, 26)
            active = ((kind == "optimize" and self.mode == "optimize")
                      or (kind == "shop" and self.mode == "shop"))
            hovered = self._is_hover("mode", kind) or (kind == "close" and self._is_hover("close", kind))
            bg = (52, 62, 46) if active else ((36, 42, 50) if hovered else (26, 30, 36))
            line = (255, 225, 130) if active else ((160, 180, 200) if hovered else (72, 82, 94))
            txt = (255, 238, 160) if active else ((210, 220, 232) if hovered else (160, 170, 182))
            pygame.draw.rect(surface, bg, rect, border_radius=4)
            pygame.draw.rect(surface, line, rect, 1, border_radius=4)
            surface.blit(self.font_small.render(label, True, txt), (rect.x + 11, rect.y + 5))
            if kind == "close":
                self._hot.append((rect, "close", kind))
            else:
                self._hot.append((rect, "mode", kind))
            x -= 8

        money = self.font_small.render(f"{cur} {g.inventory.count(g.shop.currency)}",
                                       True, (255, 220, 140))
        surface.blit(money, (x - 14 - money.get_width(), 27))

    def _draw_weapon_list(self, surface):
        """左侧武器列表：单行 + 关键数值，超出可视区滚动（选中项始终可见）。"""
        g = self.game
        weapons = g.weapon.weapon_states
        surface.blit(self.font.render("武器", True, (200, 212, 224)), (60, 74))
        if not weapons:
            return

        right = self._half() - 34
        top = LIST_TOP
        bottom = self._sep_y() - 18
        rows = max(1, (bottom - top) // W_ROW_H)
        total = len(weapons)
        self.w_index %= total
        start, vis = self._window(total, self.w_index, rows)

        clip = pygame.Rect(54, top - 2, right - 54, vis * W_ROW_H + 4)
        surface.set_clip(clip)
        for i in range(vis):
            idx = start + i
            w = weapons[idx]
            y = top + i * W_ROW_H
            sel = idx == self.w_index
            hov = self._is_hover("weapon", idx)
            rect = pygame.Rect(56, y - 2, right - 56, W_ROW_H)
            if sel:
                pygame.draw.rect(surface, (44, 52, 40), rect)
                pygame.draw.rect(surface, (120, 150, 90), rect, 1)
            elif hov:
                pygame.draw.rect(surface, (32, 38, 44), rect)
                pygame.draw.rect(surface, (70, 84, 96), rect, 1)
            color = (255, 235, 150) if sel else (160, 170, 180)
            mark = "◆" if sel else " "
            label = f"{mark} {w.name}"
            surface.blit(self.font.render(label, True, color), (64, y + 6))
            # 数值列默认 290，但武器名太长时右移，别让两列撞在一起
            ax = max(290, min(right - 210, 64 + self.font.size(label)[0] + 18))
            surface.blit(self.font_small.render(
                f"伤害 {w.stat('damage'):.0f}  散布 {w.stat('spread_degrees'):.1f}°  "
                f"弹匣 {w.stat('magazine_size'):.0f}", True,
                (186, 196, 176) if sel else (135, 145, 155)), (ax, y + 9))
            self._hot.append((rect, "weapon", idx))
        surface.set_clip(None)

        if total > rows:
            self._scrollbar(surface, right + 10, top, rows * W_ROW_H, start, rows, total)
        # 滚动区域的命中范围：整块列表（含滚动条）
        self._zones.append((pygame.Rect(54, top - 2, right - 40, rows * W_ROW_H + 6), "weapons"))

    def _draw_slots(self, surface):
        """右侧：改装槽位 + 当前数值（含改装后）+ 特殊效果汇总。"""
        g = self.game
        ws = g.weapon.weapon_states[self.w_index]
        rx = self._half() + 10
        rw = g.sw - 60 - rx
        surface.blit(self.font.render("改装槽位", True, (200, 212, 224)), (rx, 74))
        y = LIST_TOP
        hlt_mode = self.mode in ("mods", "optimize")
        for slot in SLOT_ORDER:
            mid = ws.mods.get(slot)
            mod = g.mods.get_mod(mid) if isinstance(mid, str) else None
            label = SLOT_LABEL.get(slot, slot)
            name = mod["name"] if mod else "空"
            color = tuple(mod["color"]) if mod else (110, 120, 130)
            hlt = slot == self._current_slot() and hlt_mode
            pygame.draw.rect(surface, (30, 36, 42) if not hlt else (44, 52, 40), (rx, y, rw, 28))
            pygame.draw.rect(surface, (255, 235, 150) if hlt else color, (rx, y, rw, 28), 1)
            surface.blit(self.font_small.render(f"{label}：{name}", True, color), (rx + 10, y + 6))
            y += 34

        # 当前数值（压成两行，给下面的特殊效果腾地方）
        y += 4
        surface.blit(self.font_small.render("当前数值", True, (150, 160, 172)), (rx, y))
        y += 20
        surface.blit(self.font_small.render(
            f"射速 {ws.stat('fire_rate'):.2f}s   换弹 {ws.stat('reload_time'):.2f}s   "
            f"射程 {ws.stat('range'):.0f}", True, (130, 142, 154)), (rx, y))
        y += 18
        surface.blit(self.font_small.render(
            f"噪音 {ws.stat('noise_radius'):.0f}   弹丸 {ws.stat('pellets'):.0f}   "
            f"过热 ×{ws.stat('heat_gain'):.2f}", True, (130, 142, 154)), (rx, y))
        y += 26

        # 特殊效果汇总（来自已安装的改装件）—— 超出上半区就裁掉，不压下面的配件库
        eff = ws.effects()
        if eff:
            surface.blit(self.font_small.render("特殊效果", True, (150, 160, 172)), (rx, y))
            y += 20
            surface.set_clip(pygame.Rect(rx, y, rw, max(0, self._sep_y() - 14 - y)))
            i = 0
            for key, val in eff.items():
                fmt = EFFECT_LABEL.get(key)
                if not fmt:
                    continue
                try:
                    txt = fmt.format(val)
                except (ValueError, TypeError):
                    txt = f"{key}: {val}"
                surface.blit(self.font_small.render(f"· {txt}", True, (170, 230, 200)),
                             (rx + 6, y + i * 18))
                i += 1
            surface.set_clip(None)

    def _draw_mod_list(self, surface):
        g = self.game
        mods = self._mods_for_slot()
        # 纵向分区：分隔线 → 「配件库」+分类标签同一行 → 列表（可滚动）→ 详情 → 底部提示
        line_y = self._sep_y()
        pygame.draw.line(surface, (52, 60, 70), (60, line_y), (g.sw - 60, line_y), 1)
        surface.blit(self.font.render("配件库", True, (200, 212, 224)), (60, line_y + 10))
        tab_y = line_y + 4
        top = line_y + 44
        hint_y = g.sh - 34
        list_bottom = hint_y - 46
        rows = max(1, (list_bottom - top) // MOD_ROW_H)

        # 分类标签（可点）
        tab_x = 156
        for i, slot in enumerate(SLOT_ORDER):
            sel = i == self.slot_index
            label = SLOT_LABEL.get(slot, slot)
            tw = self.font_small.size(label)[0] + 22
            rect = pygame.Rect(tab_x, tab_y, tw, 26)
            hov = self._is_hover("slot", i)
            bg = (52, 62, 46) if sel else ((36, 42, 50) if hov else (28, 32, 38))
            ln = (255, 225, 130) if sel else ((150, 168, 186) if hov else (72, 82, 94))
            pygame.draw.rect(surface, bg, rect, border_radius=4)
            pygame.draw.rect(surface, ln, rect, 1, border_radius=4)
            surface.blit(self.font_small.render(label, True,
                                                (255, 238, 160) if sel else (160, 170, 182)),
                         (rect.x + 11, rect.y + 5))
            self._hot.append((rect, "slot", i))
            tab_x += tw + 8
        surface.blit(self.font_small.render(
            f"（{len(mods)} 件）", True, (140, 150, 162)), (tab_x + 8, tab_y + 6))

        if not mods:
            surface.blit(self.font.render("这一分类还没有可用的改装件 —— 去地图上找配件箱 / 击杀 Boss / 商店购买",
                                          True, (170, 180, 190)), (60, top + 24))
            return

        total = len(mods)
        self.mod_index %= total
        start, vis = self._window(total, self.mod_index, rows)
        visible = mods[start:start + vis]

        ws = g.weapon.weapon_states[self.w_index]
        clip = pygame.Rect(56, top - 2, g.sw - 112, vis * MOD_ROW_H + 4)
        surface.set_clip(clip)
        for i, mid in enumerate(visible):
            idx = start + i
            mod = g.mods.get_mod(mid) or {}
            sel = idx == self.mod_index and self.mode == "mods"
            hov = self._is_hover("mod", idx)
            y = top + i * MOD_ROW_H
            rect = pygame.Rect(56, y - 2, g.sw - 112, MOD_ROW_H)
            if sel:
                pygame.draw.rect(surface, (44, 52, 40), rect)
                pygame.draw.rect(surface, (120, 150, 90), rect, 1)
            elif hov:
                pygame.draw.rect(surface, (32, 38, 44), rect)
                pygame.draw.rect(surface, (70, 84, 96), rect, 1)
            color = tuple(mod.get("color", (200, 210, 220)))
            if not sel:
                color = tuple(int(c * 0.82) for c in color)
            installed = ws.mods.get(mod.get("slot")) == mid
            mark = "◆" if sel else ("●" if installed else " ")
            name = mod.get("name", mid)
            surface.blit(self.font_small.render(f"{mark} {name}", True, color), (64, y + 2))
            # 属性摘要
            parts = []
            for k, v in (mod.get("stats") or {}).items():
                label = STAT_LABEL.get(k, (k, "{}"))[0]
                parts.append(f"{label} {v:+g}")
            for k, v in (mod.get("effects") or {}).items():
                fmt = EFFECT_LABEL.get(k)
                try:
                    parts.append(fmt.format(v) if fmt else k)
                except (ValueError, TypeError):
                    parts.append(k)
            surface.blit(self.font_small.render("  ".join(parts), True, (145, 155, 166)),
                         (300, y + 2))
            if installed:
                surface.blit(self.font_small.render("已装（点击卸下）", True, (140, 230, 160)),
                             (g.sw - 170, y + 2))
            self._hot.append((rect, "mod", idx))
        surface.set_clip(None)

        # 滚动条 + 滚动区域
        if total > rows:
            self._scrollbar(surface, g.sw - 54, top, rows * MOD_ROW_H, start, rows, total)
        self._zones.append((pygame.Rect(54, top - 2, g.sw - 100, rows * MOD_ROW_H + 6), "mods"))

        # 选中项详情 + 属性预览（装上去会变成什么样）
        sel_mod = mods[self.mod_index] if mods else None
        detail = g.mods.get_mod(sel_mod) if sel_mod else None
        dy = hint_y - 40
        if detail:
            surface.set_clip(pygame.Rect(56, dy, g.sw - 112, 44))
            surface.blit(self.font_small.render(detail.get("desc", ""), True, (190, 200, 210)),
                         (60, dy))
            prev = self._preview(ws, detail)
            if prev:
                surface.blit(self.font_small.render(prev, True, (255, 220, 130)), (60, dy + 20))
            surface.set_clip(None)

    def _preview(self, ws, mod):
        """把配件装到当前武器后的关键属性变化预览。"""
        cur_bonus = ws.mods.get("bonus", {})
        stats = mod.get("stats") or {}
        if not stats:
            fx = mod.get("effects") or {}
            return "特殊效果：" + " / ".join(
                (EFFECT_LABEL.get(k, k).format(v) if isinstance(v, (int, float)) else EFFECT_LABEL.get(k, k))
                for k, v in fx.items())
        bits = []
        for k, delta in stats.items():
            label, fmt = STAT_LABEL.get(k, (k, "{}"))
            old = ws.stat(k)
            # 模拟：先扣掉旧件（同槽）再加新件
            slot = mod.get("slot")
            old_slot_mod = ws.mods.get(slot)
            old_slot_bonus = 0
            if isinstance(old_slot_mod, str):
                om = self.game.mods.get_mod(old_slot_mod) or {}
                old_slot_bonus = (om.get("stats") or {}).get(k, 0)
            base = getattr(ws, k, 0)
            new = base + cur_bonus.get(k, 0) - old_slot_bonus + delta
            lo = ws.CLAMPS.get(k)
            if lo is not None:
                new = max(lo, new)
            try:
                bits.append(f"{label} {fmt.format(old)} → {fmt.format(new)}")
            except (ValueError, TypeError):
                bits.append(f"{label} {old} → {new}")
        return "安装后：" + "   ".join(bits)

    # ---------------------------------------------------------- 数值优化面板
    def _draw_optimize(self, surface):
        """浮层：高度随条目数自适应，条目多时内部滚动（不再溢出面板）。"""
        g = self.game
        up = g.upgrades
        ws = g.weapon.weapon_states[self.w_index]
        opts = up.options

        pw = min(880, g.sw - 120)
        ph = 220 if not opts else min(g.sh - 70, 96 + len(opts) * OPT_ROW_H + 34)
        px = (g.sw - pw) // 2
        py = (g.sh - ph) // 2
        panel = pygame.Surface((pw, ph), pygame.SRCALPHA)
        panel.fill((12, 16, 20, 248))
        surface.blit(panel, (px, py))
        pygame.draw.rect(surface, (96, 116, 78), (px, py, pw, ph), 2)

        surface.blit(self.font_title.render("数值优化", True, (236, 242, 228)),
                     (px + 24, py + 14))
        head = f"{ws.name}   ·   每次消耗 {up.cost} {up.currency_name}"
        surface.blit(self.font_small.render(head, True, (186, 198, 176)),
                     (px + 24, py + 48))
        owned = g.inventory.count(up.currency)
        own_color = (255, 226, 140) if owned >= up.cost else (238, 150, 132)
        surface.blit(self.font_small.render(
            f"持有 {up.currency_name}：{owned}", True, own_color),
            (px + pw - 340, py + 48))

        # 一键升级：把背包废料花到「再也升不动」
        able = owned >= up.cost
        btn = pygame.Rect(px + pw - 176, py + 44, 152, 28)
        hov = self._is_hover("opt_all", None)
        if able:
            bg2 = (54, 78, 50) if hov else (38, 52, 40)
            pygame.draw.rect(surface, bg2, btn, border_radius=5)
            pygame.draw.rect(surface, (150, 216, 140), btn, 1, border_radius=5)
            col = (206, 248, 190)
        else:
            pygame.draw.rect(surface, (34, 34, 34), btn, border_radius=5)
            pygame.draw.rect(surface, (96, 84, 78), btn, 1, border_radius=5)
            col = (176, 150, 140)
        label = "一键升级 · F"
        lw = self.font_small.size(label)[0]
        surface.blit(self.font_small.render(label, True, col),
                     (btn.x + max(6, (btn.width - lw) // 2), btn.y + 6))
        self._hot.append((btn, "opt_all", None))

        if not opts:
            surface.blit(self.font.render("没有可用的优化项（检查 data/upgrade.json）",
                                          True, (200, 160, 140)), (px + 24, py + 96))
            return

        self.opt_index %= len(opts)
        body_top = py + 78
        body_bottom = py + ph - 38
        rows = max(1, (body_bottom - body_top) // OPT_ROW_H)
        total = len(opts)
        start, vis = self._window(total, self.opt_index, rows)

        clip = pygame.Rect(px + 12, body_top - 6, pw - 24, vis * OPT_ROW_H + 6)
        surface.set_clip(clip)
        for i in range(vis):
            idx = start + i
            opt = opts[idx]
            sel = idx == self.opt_index
            hov = self._is_hover("opt", idx)
            y = body_top + i * OPT_ROW_H
            rect = pygame.Rect(px + 16, y - 4, pw - 32, OPT_ROW_H - 6)
            if sel:
                pygame.draw.rect(surface, (44, 52, 40), rect)
                pygame.draw.rect(surface, (150, 178, 106), rect, 1)
            elif hov:
                pygame.draw.rect(surface, (30, 36, 40), rect)
                pygame.draw.rect(surface, (84, 96, 84), rect, 1)

            key = opt["key"]
            cur = up.value(ws, key)
            nxt = cur + up.step(ws, opt)
            floor = up.floor_value(ws, opt)
            ok, reason = up.can_upgrade(g, ws, key)

            name_color = (255, 238, 160) if sel else (206, 216, 200)
            surface.blit(self.font.render(opt.get("name", key), True, name_color),
                         (px + 28, y + 2))

            arrow_color = (170, 214, 240) if ok else (150, 150, 150)
            cur_txt = up.format_value(opt, cur)
            nxt_txt = (f" → {up.format_value(opt, nxt)}" if ok else "")
            pygame.draw.rect(surface, (26, 32, 38), (px + 168, y + 2, 236, 24))
            surface.blit(self.font.render(f"{cur_txt}{nxt_txt}", True, arrow_color),
                         (px + 178, y + 4))

            meta = [opt.get("desc", "")]
            lv = up.level(ws, key)
            if lv:
                meta.append(f"已优化 {lv} 次")
            if floor is not None:
                meta.append(f"下限 {up.format_value(opt, floor)}")
            surface.blit(self.font_small.render("  ·  ".join(m for m in meta if m),
                                                True, (140, 152, 164)),
                         (px + 28, y + 26))

            # 右侧按钮：可直接点（不再是「按 Enter」这种纯键盘提示）
            btn_txt = f"优化 · {up.cost} {up.currency_name}" if ok else (reason or "无法优化")
            btn_w = min(pw // 2 - 40, self.font_small.size(btn_txt)[0] + 24)
            btn = pygame.Rect(px + pw - 34 - btn_w, y + 8, btn_w, 26)
            if ok:
                bg2 = (58, 84, 52) if (sel or hov) else (40, 54, 42)
                pygame.draw.rect(surface, bg2, btn, border_radius=4)
                pygame.draw.rect(surface, (150, 216, 140), btn, 1, border_radius=4)
                txt_col = (200, 246, 186)
            else:
                pygame.draw.rect(surface, (34, 34, 34), btn, border_radius=4)
                pygame.draw.rect(surface, (96, 84, 78), btn, 1, border_radius=4)
                txt_col = (198, 140, 126)
            label_w = self.font_small.size(btn_txt)[0]
            surface.blit(self.font_small.render(btn_txt, True, txt_col),
                         (btn.x + max(8, (btn.width - label_w) // 2), btn.y + 5))
            self._hot.append((rect, "opt", idx))
        surface.set_clip(None)

        if total > rows:
            self._scrollbar(surface, px + pw - 22, body_top, rows * OPT_ROW_H,
                            start, rows, total)
        self._zones.append((pygame.Rect(px + 8, body_top - 8, pw - 16,
                                        body_bottom - body_top + 8), "optimize"))

        surface.blit(self.font_small.render(
            "点击条目 / 右侧按钮优化 · 一键升级把废料花到升不动 · ↑↓ / 滚轮 选择 · U / Esc 返回",
            True, (140, 150, 162)),
            (px + 24, py + ph - 26))

    def _draw_shop(self, surface):
        g = self.game
        surface.blit(self.font.render(
            f"商店 · 用{g.shop.currency_name}购买", True, (220, 230, 240)), (60, 88))
        goods = g.shop.available()
        if not goods:
            surface.blit(self.font.render("商品已全部售罄", True, (150, 160, 170)), (60, 130))
            return
        self.shop_index %= len(goods)
        top = 120
        rows = max(1, (g.sh - 60 - top) // 30)
        start, vis = self._window(len(goods), self.shop_index, rows)
        clip = pygame.Rect(56, top - 4, g.sw - 112, vis * 30 + 6)
        surface.set_clip(clip)
        for i in range(vis):
            idx = start + i
            good = goods[idx]
            y = top + i * 30
            sel = idx == self.shop_index
            hov = self._is_hover("shop", idx)
            rect = pygame.Rect(56, y - 3, g.sw - 112, 28)
            if sel:
                pygame.draw.rect(surface, (44, 52, 40), rect)
                pygame.draw.rect(surface, (120, 150, 90), rect, 1)
            elif hov:
                pygame.draw.rect(surface, (32, 38, 44), rect)
                pygame.draw.rect(surface, (70, 84, 96), rect, 1)
            item = g.inventory.item_defs.get(good["item"])
            name = item.name if item else good["item"]
            remain = g.shop.remaining(good)
            afford = g.shop.can_afford(g, good)
            if sel:
                color = (255, 235, 150)
            else:
                color = (190, 200, 210) if afford else (120, 128, 138)
            mark = "◆" if sel else " "
            surface.blit(self.font.render(
                f"{mark} {name}   {good['price']}{g.shop.currency_name}   库存 {remain}",
                True, color), (64, y + 2))
            if item and item.desc:
                surface.blit(self.font_small.render(item.desc, True, (130, 142, 152)),
                             (340, y + 5))
            self._hot.append((rect, "shop", idx))
        surface.set_clip(None)
        if len(goods) > rows:
            self._scrollbar(surface, g.sw - 54, top, rows * 30, start, rows, len(goods))
        self._zones.append((pygame.Rect(54, top - 4, g.sw - 100, rows * 30 + 6), "shop"))

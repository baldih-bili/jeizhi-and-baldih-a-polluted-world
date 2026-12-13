"""背包界面：网格制，显示物品、堆叠、分类、使用消耗品、丢弃。"""

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font

CATEGORY_LABEL = {
    "weapon": "武器", "mod": "改装件", "consumable": "消耗品",
    "keycard": "钥匙卡", "story": "剧情", "material": "材料",
}

# 长按连续使用：按住 confirm 键 0.30 秒后开始连发，之后每 0.10 秒用一个。
# 单按仍然只用一个（KEYDOWN 那一下），松手立刻停。
HOLD_DELAY = 0.30
HOLD_INTERVAL = 0.10


class InventoryState(State):
    update_world = False
    update_world_in_lan = True     # 联机里翻背包不暂停世界

    def __init__(self, game):
        super().__init__(game)
        self.font = get_font(16)
        self.font_small = get_font(13)
        self.font_title = get_font(26)
        self.cursor = 0
        self.cols = 6
        self.rows = 5  # 6×5 = 30 格（v7.20 从 20 格扩上来）
        self._hold_key = None       # 正在长按的确认键；None = 没按
        self._hold_t = 0.0
        self._hold_next = 0.0
        self._zones = []            # 每帧重建的可点区域 [(rect, kind, value)]
        self._hover = None          # 鼠标悬停的区域（kind, value）

    def on_enter(self, prev_state=None):
        self.cursor = 0
        self._stop_hold()
        self.game.audio.play("ui_confirm")

    def on_exit(self, next_state=None):
        self._stop_hold()

    def _stop_hold(self):
        self._hold_key = None
        self._hold_t = 0.0
        self._hold_next = 0.0

    # ------------------------------------------------------------ 长按连用
    def update(self, dt):
        """长按连发：按住 confirm 超过 HOLD_DELAY 后按 HOLD_INTERVAL 反复使用。

        只在物品还能用的时候继续 —— 堆叠用完 / 生命满了 / 备弹满了就自动停，
        不会出现「按着不放把药全喂给满血角色」这种事。
        """
        if self._hold_key is None:
            return
        self._hold_t += dt
        if self._hold_t < self._hold_next:
            return
        self._hold_next = self._hold_t + HOLD_INTERVAL
        if not self._use_selected():
            self._stop_hold()

    # ------------------------------------------------------------ 输入
    def handle_event(self, event):
        g = self.game
        k = g.keys

        # ---- 鼠标：点格子选中 / 点按钮丢弃 ----
        if event.type == pygame.MOUSEMOTION:
            self._hover = None
            for rect, kind, value in self._zones:
                if rect.collidepoint(event.pos):
                    self._hover = (kind, value)
                    break
            return False
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for rect, kind, value in self._zones:
                if rect.collidepoint(event.pos):
                    self._stop_hold()
                    self._on_zone(kind, value)
                    return True
            return False
        if event.type == pygame.MOUSEWHEEL:
            self._stop_hold()
            step = self.cols * (-1 if event.y > 0 else 1)
            self.cursor = max(0, min(g.inventory.capacity - 1, self.cursor + step))
            g.audio.play("ui_move")
            return True

        if event.type == pygame.KEYUP:
            if self._hold_key is not None and event.key == self._hold_key:
                self._stop_hold()
            return False
        if event.type != pygame.KEYDOWN:
            return False
        if k.match(event, "inventory") or k.match(event, "cancel"):
            self._stop_hold()
            g.machine.change(GameState.PLAYING)
            return True
        if k.match(event, "menu_left"):
            self._stop_hold()          # 换格子就停掉连发，别把药喂到别的物品上
            self.cursor = max(0, self.cursor - 1)
            g.audio.play("ui_move")
        elif k.match(event, "menu_right"):
            self._stop_hold()
            self.cursor = min(g.inventory.capacity - 1, self.cursor + 1)
            g.audio.play("ui_move")
        elif k.match(event, "menu_up"):
            self._stop_hold()
            self.cursor = max(0, self.cursor - self.cols)
            g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            self._stop_hold()
            self.cursor = min(g.inventory.capacity - 1, self.cursor + self.cols)
            g.audio.play("ui_move")
        elif k.match(event, "drop_item"):
            # X 丢一个；Shift+X 丢整叠
            self._stop_hold()
            whole = bool(event.mod & pygame.KMOD_SHIFT)
            g.drop_inventory_slot(self.cursor, None if whole else 1)
        elif k.match(event, "use_all"):
            # 一键使用：把光标所在格整叠一次用完（回血/消污/装弹都行）
            self._stop_hold()
            self._use_all()
        elif k.match(event, "confirm"):
            if self._use_selected():
                # 用成功了才进入长按待发状态：空格子/无效物品不该被按住反复点
                self._hold_key = event.key
                self._hold_t = 0.0
                self._hold_next = HOLD_DELAY
            else:
                self._stop_hold()
        return True

    def _on_zone(self, kind, value):
        g = self.game
        if kind == "slot":
            if value != self.cursor:
                self.cursor = value
                g.audio.play("ui_move")
        elif kind == "drop1":
            g.drop_inventory_slot(self.cursor, 1)
        elif kind == "dropall":
            g.drop_inventory_slot(self.cursor, None)
        elif kind == "useall":
            self._use_all()

    # ------------------------------------------------------------ 一键使用
    def _use_all(self):
        """把光标所在格的整叠一次用完，直到用完 / 用不了为止。

        为什么不是「一键用掉背包里所有消耗品」：那会顺手把「留一瓶到关键时刻」的
        药也喝掉。这里只作用于**当前选中的那一格**，但把这一格用干净 —— 与
        「一键升级」是同一个交互语言：一次操作把一件事做到头。
        """
        g = self.game
        slot = g.inventory.slots[self.cursor]
        if slot is None:
            g.audio.play("ui_cancel")
            return 0
        item = slot.item
        if not item.effect:
            g.toast(f"{item.name} 无法直接使用")
            g.audio.play("ui_cancel")
            return 0
        used = 0
        # 上限就是这一格的数量：每次成功都会让 amount 减 1，用完自然停
        for _ in range(int(slot.amount)):
            if not self._use_selected():
                break
            used += 1
        if used:
            g.toast(f"一键使用 {item.name} x{used}", 1.6)
        return used

    # ------------------------------------------------------------ 使用
    def _use_selected(self):
        """使用光标所在格的物品。返回是否真的用掉了一个（长按连发靠它判断）。"""
        g = self.game
        slot = g.inventory.slots[self.cursor]
        if slot is None:
            g.audio.play("ui_cancel")
            return False
        item = slot.item
        if not item.effect:
            g.toast(f"{item.name}：{item.desc}")
            g.audio.play("ui_cancel")
            return False
        eff = item.effect
        if eff["type"] == "ammo":
            w = g.weapon.current_weapon()
            if w is not None and w.reserve >= w.reserve_cap:
                g.toast("备弹已满，不需要装填")
                g.audio.play("ui_cancel")
                return False
            if g.use_ammo_item():
                return True
            g.toast("当前没有武器可装填")
            g.audio.play("ui_cancel")
            return False
        elif eff["type"] == "reduce_contamination":
            before = g.player.contamination
            if before <= 0.0:
                g.toast("没有污染，不需要使用")
                g.audio.play("ui_cancel")
                return False
            g.player.contamination = max(0.0, before - eff["amount"])
            g.inventory.remove(item.id, 1)
            g.toast(f"使用 {item.name}：污染 -{before - g.player.contamination:.0f}")
            g.audio.play("pickup")
            return True
        elif eff["type"] == "heal":
            before = g.player.health
            if before >= g.player.max_health - 1e-6:
                g.toast("生命已满，不需要使用")
                g.audio.play("ui_cancel")
                return False
            g.player.health = min(g.player.max_health, before + eff["amount"])
            g.inventory.remove(item.id, 1)
            g.toast(f"使用 {item.name}：生命 +{g.player.health - before:.0f}")
            g.audio.play("pickup")
            return True
        return False

    # ------------------------------------------------------------ 绘制
    def draw(self, surface):
        g = self.game
        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, g.overlay_alpha(180)))
        surface.blit(overlay, (0, 0))

        title = self.font_title.render("背包", True, (230, 235, 240))
        surface.blit(title, (60, 30))

        self._zones = []
        cell = 74
        gap = 10
        origin_x, origin_y = 60, 90
        inv = g.inventory
        for i in range(inv.capacity):
            col = i % self.cols
            row = i // self.cols
            x = origin_x + col * (cell + gap)
            y = origin_y + row * (cell + gap)
            rect = pygame.Rect(x, y, cell, cell)
            selected = i == self.cursor
            hover = self._hover == ("slot", i)
            pygame.draw.rect(surface, (38, 46, 54) if hover else (30, 36, 42), rect)
            pygame.draw.rect(surface, (255, 220, 120) if selected else (70, 80, 90), rect, 2)
            slot = inv.slots[i]
            if slot is not None:
                icon = _item_icon(slot.item)
                if icon is not None:
                    surface.blit(icon, icon.get_rect(center=rect.center))
                else:
                    pygame.draw.circle(surface, slot.item.color, rect.center, 18)
                    pygame.draw.circle(surface, (20, 20, 25), rect.center, 18, 2)
                if slot.amount > 1:
                    a = self.font_small.render(str(slot.amount), True, (255, 255, 255))
                    surface.blit(a, (rect.right - 18, rect.bottom - 18))
            self._zones.append((rect, "slot", i))

        # 详情面板
        px = origin_x + self.cols * (cell + gap) + 30
        py = origin_y
        panel = pygame.Rect(px, py, g.sw - px - 60, 320)
        pygame.draw.rect(surface, (18, 22, 28), panel)
        pygame.draw.rect(surface, (60, 70, 80), panel, 1)
        slot = inv.slots[self.cursor]
        if slot is not None:
            item = slot.item
            surface.blit(self.font.render(item.name, True, item.color), (px + 16, py + 16))
            cat = CATEGORY_LABEL.get(item.category, item.category)
            surface.blit(self.font_small.render(f"分类：{cat}", True, (150, 160, 170)), (px + 16, py + 46))
            lines = _wrap(item.desc, 22)
            for i, line in enumerate(lines):
                surface.blit(self.font_small.render(line, True, (180, 190, 200)), (px + 16, py + 74 + i * 20))
            # 描述行数不定，后面的提示一律跟着描述走，别写死 y
            hy = py + 74 + len(lines) * 20 + 8
            if item.effect:
                surface.blit(self.font_small.render("Enter 使用 · 按住连续使用", True,
                                                    (255, 235, 150)), (px + 16, hy))
                self._draw_use_all_button(surface, px + 16, hy + 24, slot.amount)
                hy += 62
            if item.category in ("story", "keycard"):
                surface.blit(self.font_small.render("关键物品 · 无法丢弃", True, (120, 130, 140)),
                             (px + 16, hy))
            else:
                self._draw_drop_buttons(surface, px + 16, hy + 34, slot.amount)
                surface.blit(self.font_small.render(
                    f"X 丢弃 1 个 · Shift+X 丢弃整叠（{slot.amount}）",
                    True, (130, 140, 150)), (px + 16, hy + 78))
        else:
            surface.blit(self.font_small.render("空格子", True, (110, 120, 130)), (px + 16, py + 16))

        hint = (f"格数 {inv.used}/{inv.capacity} | 方向键/滚轮选择 | Enter 使用（长按连续使用）"
                f" | F 一键用完 | X 丢弃 | Esc/I 返回")
        surface.blit(self.font_small.render(hint, True, (130, 140, 150)), (60, g.sh - 40))

    def _draw_drop_buttons(self, surface, x, y, amount):
        """详情面板里的两个可点按钮（键盘 X / Shift+X 是同一套逻辑）。"""
        specs = [("drop1", f"丢弃 1 个", (196, 92, 78)),
                 ("dropall", f"丢整叠 ×{amount}", (150, 70, 62))]
        for idx, (kind, label, base) in enumerate(specs):
            rect = pygame.Rect(x + idx * 122, y, 112, 30)
            hover = self._hover == (kind, None)
            col = tuple(min(255, c + 34) for c in base) if hover else base
            pygame.draw.rect(surface, col, rect, border_radius=5)
            pygame.draw.rect(surface, (240, 200, 190) if hover else (80, 60, 58), rect, 1,
                             border_radius=5)
            t = self.font_small.render(label, True, (255, 245, 240))
            surface.blit(t, t.get_rect(center=rect.center))
            self._zones.append((rect, kind, None))

    def _draw_use_all_button(self, surface, x, y, amount):
        """一键使用按钮（F 键同效）：把这一格整叠一次用完。"""
        rect = pygame.Rect(x, y, 178, 30)
        hover = self._hover == ("useall", None)
        base = (58, 92, 68)
        col = tuple(min(255, c + 32) for c in base) if hover else base
        pygame.draw.rect(surface, col, rect, border_radius=5)
        pygame.draw.rect(surface, (180, 232, 168) if hover else (78, 104, 82),
                         rect, 1, border_radius=5)
        t = self.font_small.render(f"一键使用整叠 ×{amount}（F）", True, (236, 250, 228))
        surface.blit(t, t.get_rect(center=rect.center))
        self._zones.append((rect, "useall", None))


def _item_icon(item, size=46):
    """物品图标用**掉落物同款贴图**（assets/sprites/props），取不到再回退类别图。

    以前背包画的是按 `items.json.color` 生成的小圆点 —— 同色物品（比如一堆改装件）
    在格子里根本分不出谁是谁。掉落物在地上用的就是 props 贴图，两边一致才对得上。
    """
    from src.ui import props
    name = item.id if props.get(item.id) is not None else ("cat_" + item.category)
    return props.scaled(name, (size, size))


def _wrap(text, width):
    return [text[i:i + width] for i in range(0, max(1, len(text)), width)]

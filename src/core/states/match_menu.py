"""联机对局菜单（Esc）——**不暂停世界**。

单机按 Esc 会进 PAUSED，世界停摆；联机里那么做会让别的玩家看着你「定住」，
所以这里单独开一个状态：

- `update_world = True`：世界继续跑（队友在动、怪物在追、反应堆在升温）；
- `GameManager.match_menu_open` 只冻结**本地输入**（移动/射击），
  所以画面是活的、你是停的；
- 菜单里能做的事：继续、房间设置、解散 / 退出。

房间设置（房主可改，改完立刻广播给所有人）：
    难度
        简单 —— 任意一人抵达出口，全队一起进入下一张图
        普通 —— 至少一半的人抵达
        困难 —— 全员抵达
    阵亡处理
        本图出生点复活 —— 等几秒，在当前区域的出生点满血回来
        下一张地图复活 —— 不立刻回来，等全队换图时在新的出生点归队
"""

import pygame

from src.core.game_state import GameState, State
from src.ui.fonts import get_font

ITEM_CONTINUE = 0
ITEM_SETTINGS = 1
ITEM_LEAVE = 2

ROW_DIFF = 0
ROW_DEATH = 1

DIFF_DESC = {
    "easy": "任意一人抵达出口，全队一起前进",
    "normal": "至少一半的人抵达出口才继续",
    "hard": "全员抵达出口才能继续",
}

DEATH_DESC = {
    "respawn": "阵亡后等几秒，在本图出生点满血复活",
    "next_region": "阵亡后不再立刻复活，等队友进入下一张地图时归队",
}


class MatchMenuState(State):
    update_world = True          # 关键：不暂停

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(26)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.font_big = get_font(20)
        self.index = ITEM_CONTINUE
        self.sub = "main"        # main / settings
        self.set_row = ROW_DIFF
        self.message = ""
        self.message_col = (150, 220, 170)

    # ---------------------------------------------------------- 生命周期
    def on_enter(self, prev_state=None):
        self.index = ITEM_CONTINUE
        self.sub = "main"
        self.set_row = ROW_DIFF
        self.message = ""
        self.game.match_menu_open = True
        self.game.audio.play("ui_confirm")

    def on_exit(self, next_state=None):
        self.game.match_menu_open = False
        if next_state == GameState.MENU:
            self.game.lan.close_client()
            self.game.lan.close_room()

    # ---------------------------------------------------------- 数据
    def _items(self):
        g = self.game
        out = ["继续游戏", "房间设置",
               "解散房间" if g.lan.host is not None else "退出对局"]
        return out

    # ---------------------------------------------------------- 事件
    def handle_event(self, event):
        g = self.game
        k = g.keys
        if event.type != pygame.KEYDOWN:
            return True                  # 菜单期间吞掉鼠标，避免误触发射击
        if self.sub == "settings":
            if k.match(event, "cancel"):
                self.sub = "main"
                g.audio.play("ui_cancel")
                return True
            if k.match(event, "menu_up"):
                self.set_row = (self.set_row - 1) % 2
                g.audio.play("ui_move")
            elif k.match(event, "menu_down"):
                self.set_row = (self.set_row + 1) % 2
                g.audio.play("ui_move")
            elif k.match(event, "menu_left"):
                self._cycle_setting(-1)
            elif k.match(event, "menu_right"):
                self._cycle_setting(1)
            return True
        if k.match(event, "cancel") or k.match(event, "pause"):
            self._close()
            return True
        if k.match(event, "menu_up"):
            self.index = (self.index - 1) % len(self._items())
            g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            self.index = (self.index + 1) % len(self._items())
            g.audio.play("ui_move")
        elif k.match(event, "confirm"):
            self._activate()
        return True

    def _activate(self):
        g = self.game
        if self.index == ITEM_CONTINUE:
            self._close()
        elif self.index == ITEM_SETTINGS:
            self.sub = "settings"
            self.set_row = ROW_DIFF
            g.audio.play("ui_confirm")
        else:
            self._leave()

    def _cycle_setting(self, step):
        """←→ 改当前选中的那一行（只有房主能改，改完房主立刻广播）。"""
        g = self.game
        if g.lan.host is None:
            self.message = "只有房主能改房间设置"
            self.message_col = (235, 180, 130)
            g.audio.play("ui_cancel")
            return
        if self.set_row == ROW_DIFF:
            g.lan.cycle_difficulty(step)
            self.message = f"难度已设为：{g.lan.difficulty_label()}"
        else:
            g.lan.cycle_death_policy(step)
            self.message = f"阵亡处理：{g.lan.death_policy_label()}"
        self.message_col = (150, 220, 170)
        g.audio.play("ui_confirm")

    def _close(self):
        self.game.audio.play("ui_cancel")
        self.game.machine.change(GameState.PLAYING)

    def _leave(self):
        g = self.game
        g.lan.leave_match()
        g.lan.close_client()
        g.lan.close_room()
        g.audio.play("ui_cancel")
        g.machine.change(GameState.MENU)

    # ---------------------------------------------------------- 更新
    def update(self, dt):
        g = self.game
        # 房主解散 / 连接断开：菜单不该把人困住
        if g.lan.client is not None and not g.lan.in_game:
            g.machine.change(GameState.MENU)

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        # 只压暗一点点：让玩家看得见世界里队友还在跑（"不暂停"的直观证据）
        veil = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        veil.fill((6, 9, 13, 150))
        surface.blit(veil, (0, 0))

        cx = g.sw // 2
        title = self.font_title.render("对局菜单", True, (226, 238, 246))
        surface.blit(title, title.get_rect(center=(cx, 108)))
        sub = self.font_small.render("世界仍在运行 · 只是本地操作被冻结",
                                     True, (130, 152, 168))
        surface.blit(sub, sub.get_rect(center=(cx, 140)))

        if self.sub == "settings":
            self._draw_settings(surface, cx)
        else:
            self._draw_items(surface, cx)

        if self.message:
            t = self.font_small.render(self.message, True, self.message_col)
            surface.blit(t, t.get_rect(center=(cx, g.sh - 112)))

        hint = "上下键 选择 · Enter 确认 · Esc 返回游戏"
        surface.blit(self.font_small.render(hint, True, (110, 124, 136)),
                     (40, g.sh - 76))

    def _draw_items(self, surface, cx):
        g = self.game
        y = 208
        for i, label in enumerate(self._items()):
            sel = i == self.index
            rect = pygame.Rect(0, 0, 380, 52)
            rect.center = (cx, y)
            bg = (30, 44, 54) if sel else (18, 24, 30)
            edge = (120, 210, 250) if sel else (52, 64, 76)
            if i == ITEM_LEAVE and sel:
                bg, edge = (56, 30, 30), (230, 120, 110)
            pygame.draw.rect(surface, bg, rect, border_radius=8)
            pygame.draw.rect(surface, edge, rect, 2, border_radius=8)
            col = (232, 244, 252) if sel else (176, 190, 200)
            t = self.font_big.render(label, True, col)
            surface.blit(t, t.get_rect(center=rect.center))
            if i == ITEM_SETTINGS:
                v = self.font_small.render(g.lan.difficulty_label(), True,
                                           (150, 210, 240) if sel else (120, 140, 156))
                surface.blit(v, (rect.right - v.get_width() - 16,
                                 rect.centery - v.get_height() // 2))
            y += 66

    def _draw_settings(self, surface, cx):
        g = self.game
        box = pygame.Rect(0, 0, 560, 336)
        box.center = (cx, 340)
        pygame.draw.rect(surface, (16, 22, 28), box, border_radius=10)
        pygame.draw.rect(surface, (70, 150, 190), box, 2, border_radius=10)
        head = self.font.render("房间设置", True, (210, 236, 250))
        surface.blit(head, (box.x + 26, box.y + 18))
        sub = self.font_small.render("房主修改后立刻同步给所有人", True, (120, 146, 164))
        surface.blit(sub, (box.x + 140, box.y + 26))

        host = g.lan.host is not None
        rows = (
            (ROW_DIFF, "难度", g.lan.difficulty_label(),
             DIFF_DESC.get(g.lan.difficulty, "")),
            (ROW_DEATH, "阵亡处理", g.lan.death_policy_label(),
             DEATH_DESC.get(g.lan.death_policy, "")),
        )
        y = box.y + 66
        for row, label, value, desc in rows:
            sel = (row == self.set_row)
            line = pygame.Rect(box.x + 14, y - 6, box.w - 28, 74)
            if sel:
                pygame.draw.rect(surface, (24, 36, 46), line, border_radius=6)
                pygame.draw.rect(surface, (86, 150, 190), line, 1, border_radius=6)
                pygame.draw.rect(surface, (120, 210, 250),
                                 pygame.Rect(line.x + 4, line.y + 10, 3, line.h - 20),
                                 border_radius=2)
            name = self.font.render(label, True,
                                    (206, 224, 236) if sel else (168, 182, 194))
            surface.blit(name, (box.x + 30, y + 2))
            val = self.font_big.render(
                value, True,
                (255, 232, 150) if (host and sel) else
                ((190, 202, 212) if host else (132, 142, 152)))
            vx = box.x + 220
            surface.blit(val, (vx, y - 4))
            if host and sel:
                # 箭头用三角形画：字体里没有 ◀▶ 字形，直接渲染会变成方框
                ay = y + 8
                lx = vx - 22
                pygame.draw.polygon(surface, (255, 232, 150),
                                    [(lx, ay - 7), (lx, ay + 7), (lx + 10, ay)])
                rx = vx + val.get_width() + 12
                pygame.draw.polygon(surface, (255, 232, 150),
                                    [(rx + 10, ay - 7), (rx + 10, ay + 7), (rx, ay)])
            d = self.font_small.render(desc, True, (140, 165, 180))
            surface.blit(d, (box.x + 196, y + 30))
            y += 88

        tip = ("上下键 选行 · 左右键 改值（仅房主，立刻同步给所有人）"
               if host else "只有房主能修改房间设置")
        surface.blit(self.font_small.render(tip, True, (110, 130, 145)),
                     (box.x + 26, box.bottom - 52))
        surface.blit(self.font_small.render("Esc 返回", True, (100, 118, 132)),
                     (box.x + 26, box.bottom - 30))

"""暂停状态：冻结世界，处理 UI 输入；含手动存档列表（M7）。"""

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font


class PausedState(State):
    update_world = False

    MENU = "menu"
    SAVE = "save"
    LOAD = "load"

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(36)
        self.font = get_font(20)
        self.font_small = get_font(14)
        self.index = 0
        self.mode = self.MENU
        self.options = ["继续游戏", "保存到槽位…", "读取存档…", "设置", "返回主菜单", "退出游戏"]
        self.slot_index = 0
        self.message = ""

    def on_enter(self, prev_state=None):
        self.index = 0
        self.mode = self.MENU
        self.message = ""

    # ---------------------------------------------------------- 数据
    def _slots(self):
        """[(slot_id, info|None)]"""
        return self.game.save_system.list_saves()

    def _slot_label(self, slot, info):
        if slot == "auto":
            name = "自动存档"
        else:
            name = f"槽位 {int(slot) + 1}"
        if not info:
            return f"{name}   —— 空 ——"
        return (f"{name}   [{info['label']}]  {info['region']}  "
                f"{info['time_str']}  HP{int(info['health'])}")

    # ---------------------------------------------------------- 输入
    def _is(self, event, action):
        return self.game.keys.match(event, action)

    def handle_event(self, event):
        g = self.game
        if event.type != pygame.KEYDOWN:
            return False

        if self.mode == self.MENU:
            if self._is(event, "pause"):
                g.machine.change(GameState.PLAYING)
            elif self._is(event, "menu_up"):
                self.index = (self.index - 1) % len(self.options)
                g.audio.play("ui_move")
            elif self._is(event, "menu_down"):
                self.index = (self.index + 1) % len(self.options)
                g.audio.play("ui_move")
            elif self._is(event, "confirm"):
                self._select_menu()
            return True

        # 槽位模式
        slots = self._slots()
        if self._is(event, "cancel"):
            self.mode = self.MENU
            self.message = ""
            g.audio.play("ui_cancel")
            return True
        if self._is(event, "delete_save"):
            slot, info = slots[self.slot_index]
            if info and g.save_system.delete(slot):
                self.message = f"已删除 {slot}"
            else:
                self.message = "该槽位为空"
            return True
        if self._is(event, "menu_up"):
            self.slot_index = (self.slot_index - 1) % len(slots)
        elif self._is(event, "menu_down"):
            self.slot_index = (self.slot_index + 1) % len(slots)
        elif self._is(event, "confirm"):
            self._confirm_slot(slots[self.slot_index][0])
        return True

    def _select_menu(self):
        g = self.game
        g.audio.play("ui_confirm")
        choice = self.options[self.index]
        if choice == "继续游戏":
            g.machine.change(GameState.PLAYING)
        elif choice == "保存到槽位…":
            self.mode = self.SAVE
            self.slot_index = 0
            self.message = ""
        elif choice == "读取存档…":
            self.mode = self.LOAD
            self.slot_index = 0
            self.message = ""
        elif choice == "设置":
            g.open_settings()
        elif choice == "返回主菜单":
            g.machine.change(GameState.MENU)
        elif choice == "退出游戏":
            g.running = False

    def _confirm_slot(self, slot):
        g = self.game
        if self.mode == self.SAVE:
            if slot == "auto":
                self.message = "自动存档槽不可手动写入"
                return
            ok = g.save_system.save(g, slot, label="手动存档")
            self.message = "保存成功" if ok else "保存失败"
        else:
            if not g.save_system.info(slot):
                self.message = "该槽位为空"
                return
            if g.load_game(slot):
                self.message = ""
            else:
                self.message = "读取失败"

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 165))
        surface.blit(overlay, (0, 0))

        if self.mode == self.MENU:
            self._draw_menu(surface)
        else:
            self._draw_slots(surface)

    def _draw_menu(self, surface):
        g = self.game
        title = self.font_title.render("已暂停", True, (240, 240, 240))
        surface.blit(title, title.get_rect(center=(g.sw // 2, g.sh // 2 - 150)))

        for i, opt in enumerate(self.options):
            selected = i == self.index
            color = (255, 235, 150) if selected else (170, 180, 190)
            txt = self.font.render(("◆ " if selected else "   ") + opt, True, color)
            surface.blit(txt, txt.get_rect(center=(g.sw // 2, g.sh // 2 + i * 40 - 50)))

        hint = "Esc/P 继续 | ↑↓ 选择 | Enter 确认 | F9 快速存档 | F10 快速读档"
        h = self.font_small.render(hint, True, (130, 140, 150))
        surface.blit(h, h.get_rect(center=(g.sw // 2, g.sh - 40)))

    def _draw_slots(self, surface):
        g = self.game
        title_txt = "保存到槽位" if self.mode == self.SAVE else "读取存档"
        title = self.font_title.render(title_txt, True, (240, 240, 240))
        surface.blit(title, title.get_rect(center=(g.sw // 2, g.sh // 2 - 150)))

        slots = self._slots()
        for i, (slot, info) in enumerate(slots):
            selected = i == self.slot_index
            color = (255, 235, 150) if selected else (
                (170, 180, 190) if info else (105, 112, 122))
            txt = self.font.render(("◆ " if selected else "   ") + self._slot_label(slot, info),
                                   True, color)
            surface.blit(txt, txt.get_rect(center=(g.sw // 2, g.sh // 2 - 60 + i * 42)))

        if self.message:
            m = self.font.render(self.message, True, (140, 230, 170))
            surface.blit(m, m.get_rect(center=(g.sw // 2, g.sh // 2 + 130)))

        hint = "Esc 返回 | ↑↓ 选择 | Enter 确认 | Del 删除该存档"
        h = self.font_small.render(hint, True, (130, 140, 150))
        surface.blit(h, h.get_rect(center=(g.sw // 2, g.sh - 40)))

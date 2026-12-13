"""任务日志界面（M11）：展示主线/支线任务与目标完成状态。"""

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font

TYPE_LABEL = {"main": "主线", "side": "支线"}


class JournalState(State):
    update_world = False
    update_world_in_lan = True     # 联机里看日志不暂停世界

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(26)
        self.font = get_font(17)
        self.font_small = get_font(14)
        self.index = 0

    def on_enter(self, prev_state=None):
        self.index = 0
        self.game.audio.play("ui_confirm")

    def _quests(self):
        return self.game.quests.all_visible_quests()

    def handle_event(self, event):
        g = self.game
        k = g.keys
        if k.match(event, "journal") or k.match(event, "cancel") or k.match(event, "map"):
            g.machine.change(GameState.PLAYING)
            return True
        quests = self._quests()
        if not quests:
            return True
        if k.match(event, "menu_up"):
            self.index = (self.index - 1) % len(quests)
            g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            self.index = (self.index + 1) % len(quests)
            g.audio.play("ui_move")
        return True

    def draw(self, surface):
        g = self.game
        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, g.overlay_alpha(238)))
        surface.blit(overlay, (0, 0))

        done = g.quests.completed_count()
        total = g.quests.total_count()
        title = self.font_title.render(f"任务日志   （已完成 {done}/{total}）", True, (220, 235, 240))
        surface.blit(title, (60, 30))

        quests = self._quests()
        if not quests:
            surface.blit(self.font.render("暂无任务", True, (150, 160, 170)), (60, 90))
        lx, ly = 60, 84
        rx = g.sw // 2 + 30
        for i, q in enumerate(quests):
            y = ly + i * 40
            sel = i == self.index
            is_done = q["id"] in g.quests.done
            color = (140, 220, 160) if is_done else ((255, 235, 150) if sel else (180, 190, 200))
            mark = "●" if is_done else ("◆" if sel else " ")
            tag = TYPE_LABEL.get(q.get("type"), "")
            surface.blit(self.font.render(f"{mark} [{tag}] {q['name']}", True, color), (lx, y))

        # 右：选中任务详情
        if quests:
            q = quests[self.index]
            surface.blit(self.font.render(q["name"], True, (255, 240, 180)), (rx, 84))
            for j, line in enumerate(self._wrap(q.get("desc", ""), 30)):
                surface.blit(self.font_small.render(line, True, (160, 172, 184)),
                             (rx, 114 + j * 22))
            yy = 114 + len(self._wrap(q.get("desc", ""), 30)) * 22 + 14
            surf = g.quests.objective_state(q["id"])
            for obj in q.get("objectives", []):
                ok = surf.get(obj["id"], False)
                col = (140, 220, 160) if ok else (200, 205, 215)
                box = "●" if ok else "○"
                surface.blit(self.font_small.render(f"{box} {obj['text']}", True, col), (rx, yy))
                yy += 24

        hint = "J/Esc 关闭 | ↑↓ 选择任务"
        surface.blit(self.font_small.render(hint, True, (130, 140, 150)), (60, g.sh - 34))

    @staticmethod
    def _wrap(text, width):
        out = []
        for raw in str(text).split("\n"):
            if not raw:
                out.append("")
                continue
            for i in range(0, len(raw), width):
                out.append(raw[i:i + width])
        return out or [""]

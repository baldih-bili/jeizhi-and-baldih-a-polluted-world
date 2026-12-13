"""覆盖式界面状态：大地图 / NPC 对话 / 死亡 / 结局。

覆盖层统一以「暗底 + 标题 + 正文 + 底部提示」绘制（`_OverlayState`），
子类可重写 draw 提供更丰富的内容（如对话气泡、结局全文、死亡信息）。
"""

import math

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font


def _dim(g, alpha=190):
    s = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
    s.fill((0, 0, 0, alpha))
    return s


def _wrap(text, width):
    out = []
    for raw in str(text).split("\n"):
        if not raw:
            out.append("")
            continue
        for i in range(0, len(raw), width):
            out.append(raw[i:i + width])
    return out or [""]


class _OverlayState(State):
    """通用覆盖层基类：暗底 + 居中标题 + 可选正文 + 底部提示。

    子类可通过 `title` / `body` / `hint` 类属性定制，或重写 draw 提供丰富内容。
    """

    update_world = False
    title = "界面"
    hint = "Esc 返回"
    body = ""                     # 可选正文，按 46 字换行（子类可覆盖）

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(32)
        self.font = get_font(16)
        self.font_small = get_font(14)

    def on_enter(self, prev_state=None):
        pass

    def handle_event(self, event):
        if event.type == pygame.KEYDOWN and event.key in (
            pygame.K_ESCAPE, pygame.K_i, pygame.K_m, pygame.K_n
        ):
            self.game.machine.change(GameState.PLAYING)
            return True
        return False

    def draw(self, surface):
        g = self.game
        surface.blit(_dim(g, g.overlay_alpha(190)), (0, 0))
        t = self.font_title.render(self.title, True, (230, 235, 240))
        surface.blit(t, t.get_rect(center=(g.sw // 2, g.sh // 2 - 40)))
        if self.body:
            y = g.sh // 2 + 10
            for line in _wrap(self.body, 46):
                b = self.font.render(line, True, (170, 180, 190))
                surface.blit(b, b.get_rect(center=(g.sw // 2, y)))
                y += 26
        h = self.font_small.render(self.hint, True, (130, 140, 150))
        surface.blit(h, h.get_rect(center=(g.sw // 2, g.sh - 40)))


class MapState(State):
    """大地图（M13）：M 键打开，委托 WorldMap 渲染 13 区域全图与战争迷雾。"""

    update_world = False
    update_world_in_lan = True     # 联机里看地图不暂停世界

    def on_enter(self, prev_state=None):
        self.game.audio.play("ui_confirm")

    def handle_event(self, event):
        g = self.game
        if g.keys.match(event, "map") or g.keys.match(event, "cancel"):
            g.machine.change(GameState.PLAYING)
            return True
        return True

    def draw(self, surface):
        self.game.world_map.draw(surface)


class DialogState(State):
    """NPC 对话界面（M11）：逐节点显示文本，选项可触发 flags。"""

    update_world = False
    update_world_in_lan = True     # 联机里和 NPC 说话不暂停世界

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(24)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.npc = None
        self.index = 0

    def open(self, npc):
        self.npc = npc
        self.index = 0

    def handle_event(self, event):
        g = self.game
        k = g.keys
        if event.type != pygame.KEYDOWN:
            return False
        key = event.key
        if k.match(event, "cancel"):
            g.end_dialog()
            return True
        node = g.dialogs.current_node()
        if not node:
            g.end_dialog()
            return True
        options = node.get("options", [])
        if not options:
            # 结束节点：任意键结束
            if k.match(event, "confirm"):
                g.end_dialog()
            return True
        if k.match(event, "menu_up"):
            self.index = (self.index - 1) % len(options)
            g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            self.index = (self.index + 1) % len(options)
            g.audio.play("ui_move")
        elif k.match(event, "confirm") or pygame.K_1 <= key <= pygame.K_4:
            if pygame.K_1 <= key <= pygame.K_4:
                idx = key - pygame.K_1
            else:
                idx = self.index
            if idx < len(options):
                ended, nxt = g.dialogs.choose(idx)
                g.audio.play("ui_confirm")
                self.index = 0
                if ended:
                    # 停留显示结束语，再由玩家按下结束
                    pass
        return True

    def draw(self, surface):
        g = self.game
        surface.blit(_dim(g), (0, 0))
        if not self.npc:
            return
        node = g.dialogs.current_node()
        if not node:
            return

        # 选项：先取出来，用于把对话框整体上抬，避免选项被底部提示行压住
        options = node.get("options", [])

        bw, bh = int(g.sw * 0.8), 220
        bx = (g.sw - bw) // 2
        by = g.sh - bh - 60 - (len(options) * 26 if options else 0)
        box = pygame.Surface((bw, bh), pygame.SRCALPHA)
        box.fill((14, 18, 24, 235))
        pygame.draw.rect(box, tuple(self.npc.color), box.get_rect(), 2)
        surface.blit(box, (bx, by))

        # NPC 名字
        name = self.font_title.render(f"{self.npc.name} · {self.npc.role}", True,
                                      tuple(self.npc.color))
        surface.blit(name, (bx + 24, by + 16))

        # 文本
        for i, line in enumerate(_wrap(node.get("text", ""), 46)):
            t = self.font.render(line, True, (225, 232, 240))
            surface.blit(t, (bx + 24, by + 54 + i * 26))

        # 选项
        if options:
            oy = by + bh + 8
            for i, opt in enumerate(options):
                sel = i == self.index
                color = (255, 235, 150) if sel else (170, 180, 190)
                mark = "◆" if sel else " "
                label = opt.get("text", "")
                if opt.get("flag"):
                    label += "  [情报]"
                t = self.font_small.render(f"{mark} {i + 1}. {label}", True, color)
                surface.blit(t, (bx + 28, oy + i * 24))
        else:
            t = self.font_small.render("（对话结束）Enter/Esc 继续", True, (150, 160, 170))
            surface.blit(t, (bx + 24, by + bh - 34))

        hint = "↑↓/数字 选择 | Enter 确认 | Esc 结束对话"
        surface.blit(self.font_small.render(hint, True, (120, 130, 140)),
                     (bx + 24, g.sh - 28))


class DeadState(_OverlayState):
    """死亡界面：说明失败原因与损失（装备散落 / 消耗品减半），并给出复活选项。"""

    update_world = False
    title = "你倒下了"
    hint = "Esc 返回主菜单"

    def __init__(self, game):
        super().__init__(game)
        self.font_md = get_font(18)
        self.font_small2 = get_font(15)

    def handle_event(self, event):
        if event.type == pygame.KEYDOWN:
            if self.game.keys.match(event, "confirm"):
                self.game.respawn_from_checkpoint()
                return True
            if self.game.keys.match(event, "cancel"):
                self.game.machine.change(GameState.MENU)
                return True
        return False

    def _center(self, surface, font, text, color, cy):
        t = font.render(text, True, color)
        surface.blit(t, t.get_rect(center=(self.game.sw // 2, cy)))

    def draw(self, surface):
        g = self.game
        surface.blit(_dim(g, 208), (0, 0))
        cx = g.sw // 2

        # 标题（暗红）
        self._center(surface, self.font_title, "你倒下了", (235, 92, 92), g.sh // 2 - 120)
        self._center(surface, self.font_small, "生命体征归零 · 护目镜记录下最后一段数据",
                     (170, 120, 120), g.sh // 2 - 84)

        # 分隔线
        pygame.draw.line(surface, (70, 60, 60),
                         (cx - 260, g.sh // 2 - 62), (cx + 260, g.sh // 2 - 62), 1)

        # 失败概要
        region = (g.region_mgr.current or {}).get("name", "未知区域")
        rows = [
            f"倒下位置：{region}",
            f"体内污染：{g.player.contamination:.0f} / 2000",
            "",
            "剧情物品与钥匙卡已保留；",
            "消耗品减半，武器与材料散落到相邻区域，可前往搜寻。",
        ]
        y = g.sh // 2 - 36
        for i, line in enumerate(rows):
            col = (200, 208, 216) if i < 3 else (168, 178, 190)
            self._center(surface, self.font_md, line, col, y)
            y += 30

        # 复活提示
        pulse = 150 + int(60 * (0.5 + 0.5 * math.sin(g.time * 3.0)))
        self._center(surface, self.font_small2, "[ Enter ] 从检查点复活", (140, pulse, 160),
                     g.sh - 96)
        self._center(surface, self.font_small, self.hint, (128, 138, 150), g.sh - 60)


class EndingState(_OverlayState):
    update_world = False
    title = "结局"
    hint = "进入任意结局画面 | Esc 主菜单"

    def __init__(self, game):
        super().__init__(game)
        self.ending = None

    def open(self, ending):
        self.ending = ending or {}

    def on_enter(self, prev_state=None):
        pass

    def handle_event(self, event):
        if event.type == pygame.KEYDOWN and (
                self.game.keys.match(event, "cancel") or self.game.keys.match(event, "confirm")):
            self.game.machine.change(GameState.MENU)
            return True
        return False

    def draw(self, surface):
        g = self.game
        surface.fill((6, 8, 12))
        if self.ending:
            name = self.ending.get("name", "结局")
            color = tuple(self.ending.get("color", [200, 220, 240]))
            t = self.font_title.render(name, True, color)
            surface.blit(t, t.get_rect(center=(g.sw // 2, g.sh // 2 - 60)))
            desc = self.ending.get("text", "")
            lines = _wrap(desc, 40)
            for i, line in enumerate(lines):
                d = self.font.render(line, True, (180, 190, 200))
                surface.blit(d, d.get_rect(center=(g.sw // 2, g.sh // 2 + i * 28)))
        h = self.font_small.render("Esc / Enter 返回主菜单", True, (130, 140, 150))
        surface.blit(h, h.get_rect(center=(g.sw // 2, g.sh - 40)))

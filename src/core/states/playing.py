"""Playing 状态：世界推进、实体更新、HUD、交互。世界渲染委托给 GameManager。"""

import pygame

from src.core.game_state import State, GameState


class PlayingState(State):
    update_world = True

    def on_enter(self, prev_state=None):
        self.game.mouse_held = False

    def on_exit(self, next_state=None):
        # 退出对局回主菜单：把联机会话整体收掉，别让 socket 在后台空转
        if next_state == GameState.MENU and self.game.lan.in_game:
            self.game.lan.shutdown()

    # ---------------------------------------------------------- 输入（按键全部来自 data/keys.json）
    def handle_event(self, event):
        g = self.game
        k = g.keys
        if event.type == pygame.MOUSEWHEEL:
            # 前方有多个可交互目标（机关与 NPC 重合等）时，滚轮用于切换目标，不切枪
            direction = -1 if event.y > 0 else (1 if event.y < 0 else 0)
            if direction and g.cycle_interact(direction):
                return True
            if event.y > 0:
                g.weapon.prev_weapon()
            elif event.y < 0:
                g.weapon.next_weapon()
            return True
        if event.type != pygame.KEYDOWN:
            return False

        # 多个可交互目标重合时，↑↓ 也能切换（此前只有滚轮能切，键盘按↓没反应）
        if event.key in (pygame.K_DOWN, pygame.K_UP):
            direction = 1 if event.key == pygame.K_DOWN else -1
            if g.cycle_interact(direction):
                return True

        if k.match(event, "pause"):
            if g.lan.in_game:
                # 联机里不能暂停（会让队友看着你定住）：开一个不暂停世界的对局菜单
                g.machine.change(GameState.MATCH_MENU)
            else:
                g.machine.change(GameState.PAUSED)
            return True
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and g.lan.is_warmup():
            # 集结区：房主按 Enter 结束准备阶段，全队进入实战首关
            if g.lan.host is not None:
                g.lan.begin_real_match()
            else:
                g.toast("等待房主开始对局（房主按 Enter）", 1.8)
            return True
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and g.lan.is_run():
            # 正式推进阶段：一键归队（同图时只提示，不会瞬移）
            g.lan.regroup()
            return True
        if k.match(event, "inventory"):
            g.machine.change(GameState.INVENTORY)
            return True
        if k.match(event, "map"):
            g.machine.change(GameState.MAP)
            return True
        if k.match(event, "journal"):
            g.machine.change(GameState.JOURNAL)
            return True
        if k.match(event, "pda"):
            g.machine.change(GameState.PDA)
            return True
        if k.match(event, "weapon_1"):
            g.weapon.set_index(0)
            return True
        if k.match(event, "weapon_2"):
            g.weapon.set_index(1)
            return True
        if k.match(event, "weapon_3"):
            g.weapon.set_index(2)
            return True
        if k.match(event, "weapon_4"):
            g.weapon.set_index(3)
            return True
        if k.match(event, "weapon_5"):
            g.weapon.set_index(4)
            return True
        if k.match(event, "weapon_6"):
            g.weapon.set_index(5)
            return True
        # 第 7~10 把（v7.20 补齐：之前只有 1~6 有键，7~9 只能靠滚轮）
        if k.match(event, "weapon_7"):
            g.weapon.set_index(6)
            return True
        if k.match(event, "weapon_8"):
            g.weapon.set_index(7)
            return True
        if k.match(event, "weapon_9"):
            g.weapon.set_index(8)
            return True
        if k.match(event, "weapon_0"):
            g.weapon.set_index(9)
            return True
        if k.match(event, "scan"):
            g.do_scan()
            return True
        if k.match(event, "reactor_status"):
            # K 键：随时查看反应堆状态（在反应堆核心区可操作控制台，其余区域只读）
            g.open_reactor_panel()
            return True
        if k.match(event, "interact"):
            g.interact()
            return True
        if k.match(event, "reload"):
            # 换弹表演（枪身下沉/转动 + 弹匣掉落 + 音效）由 GameManager.on_reload_started 统一处理；
            # 备弹耗尽时自动消耗背包中的能量弹匣补充备弹后再换弹。
            g.reload_weapon()
            return True
        if k.match(event, "simulate_hit"):
            g.simulate_enemy_hit("humanoid", 1, 8.0)
            return True
        # debug / hot_reload / quicksave / quickload / minimap_zoom 交由 GameManager 全局处理
        return False

    def update(self, dt):
        # 世界更新由 GameManager.update_world 统一驱动（HUD/音效等横切逻辑集中管理）
        pass

    def draw(self, surface):
        # 世界与 HUD 由 GameManager.draw_world 统一绘制
        pass

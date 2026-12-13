"""房间准备界面（第二阶段）。

房主与客户端共用同一套渲染：数据统一从 `g.lan.room_view()` 取。
- 所有人都有「准备」按钮（R 键 / 鼠标点击自己那一行）
- 只有房主能看到「开始游戏」，且**全员准备**才高亮可用
"""

import math

import pygame

from src.core.game_state import GameState, State
from src.net import client as C
from src.ui.fonts import get_font


class RoomState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(28)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.font_big = get_font(20)
        self.message = ""
        self.message_color = (140, 230, 170)
        self.time = 0.0
        self._want_join = False      # 点过「进入对局」、正在等房主下发中途加入信息
        self._join_wait = 0.0

    # ---------------------------------------------------------- 进入 / 离开
    def on_enter(self, prev_state=None):
        self.message = ""
        self.time = 0.0
        self._want_join = False
        self._join_wait = 0.0
        # 从加载场景退回来（倒计时被取消）：把原因带进房间界面，别让玩家一头雾水
        mv = self.game.lan.match_view()
        if mv.get("phase") == "cancelled" and mv.get("reason"):
            self._say(mv["reason"], (235, 180, 130))

    def on_exit(self, next_state=None):
        if next_state == GameState.MENU:
            g = self.game
            g.lan.close_client()
            g.lan.close_room()

    # ---------------------------------------------------------- 数据
    def view(self):
        return self.game.lan.room_view()

    def _me(self, view):
        pid = view.get("my_pid")
        for p in view.get("players", []):
            if p.get("pid") == pid:
                return p
        return None

    # ---------------------------------------------------------- 事件
    def handle_event(self, event):
        g = self.game
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self._handle_click(event.pos):
                return True
        if event.type != pygame.KEYDOWN:
            return False
        k = g.keys

        if k.match(event, "reload"):                 # R：切换准备
            self._toggle_ready()
            return True
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.view().get("phase") == "playing":
                self._enter_live()
            else:
                self._start_game()
            return True
        if k.match(event, "cancel"):
            g.audio.play("ui_cancel")
            self._leave()
            return True
        return False

    def _toggle_ready(self):
        g = self.game
        view = self.view()
        me = self._me(view)
        if me is None:
            return
        want = not me.get("ready", False)
        if view.get("is_host"):
            g.lan.host.set_self_ready(want)
        else:
            g.lan.client.set_ready(want)
        g.audio.play("ui_confirm")
        self._say("已准备" if want else "已取消准备")

    def _start_game(self):
        g = self.game
        view = self.view()
        if not view.get("is_host"):
            self._say("只有房主能开始游戏", (230, 200, 130))
            return
        if not view.get("can_start"):
            self._say("还有玩家没准备", (230, 200, 130))
            return
        if not g.lan.start_match():
            self._say("开局失败：房间连接已断开", (240, 140, 120))
            return
        g.audio.play("ui_confirm")
        g.machine.change(GameState.LOADING)

    # ---------------------------------------------------------- 对局进行中
    def _enter_live(self):
        """房间已开局：把玩家放回正在进行的对局。

        客户端走「中途加入」：先请房主下发当前区域/落点/阶段（MJR → MJ），
        拿到后由 `update` 切进加载场景；房主本人直接回对局。
        """
        g = self.game
        view = self.view()
        if view.get("is_host"):
            g.machine.change(GameState.PLAYING)
            return
        cli = g.lan.client
        if cli is None:
            self._say("与房主的连接已断开", (240, 140, 120))
            return
        if cli.mid_join:
            self._going_live()
            return
        if not g.lan.request_midjoin():
            self._say("请求失败：连接已断开", (240, 140, 120))
            return
        self._want_join = True
        self._join_wait = 0.0
        self._say("正在进入对局…", (150, 210, 240))

    def _going_live(self):
        self._want_join = False
        self.game.audio.play("ui_confirm")
        self.game.machine.change(GameState.LOADING)

    def _leave(self):
        g = self.game
        view = self.view()
        g.lan.close_client()
        g.lan.close_room()
        g.machine.change(GameState.LAN)
        if view.get("is_host"):
            self._say("房间已解散")

    # ---------------------------------------------------------- 鼠标
    def _row_rect(self, i):
        g = self.game
        return pygame.Rect(g.sw // 2 - 300, 200 + i * 58, 600, 50)

    def _ready_rect(self):
        g = self.game
        return pygame.Rect(g.sw // 2 - 110, g.sh - 176, 220, 44)

    def _join_rect(self):
        """「进入对局」：房间已开局时出现在准备按钮正上方。"""
        g = self.game
        return pygame.Rect(g.sw // 2 - 110, g.sh - 232, 220, 44)

    def _start_rect(self):
        g = self.game
        return pygame.Rect(g.sw // 2 - 110, g.sh - 120, 220, 44)

    def _handle_click(self, pos):
        view = self.view()
        me = self._me(view)
        players = view.get("players", [])
        my_index = players.index(me) if me in players else -1
        if my_index >= 0 and self._row_rect(my_index).collidepoint(pos):
            self._toggle_ready()
            return True
        if self._ready_rect().collidepoint(pos):
            self._toggle_ready()
            return True
        if (view.get("is_host") and view.get("phase") != "playing"
                and self._start_rect().collidepoint(pos)):
            self._start_game()
            return True
        if view.get("phase") == "playing" and self._join_rect().collidepoint(pos):
            self._enter_live()
            return True
        return False

    # ---------------------------------------------------------- 更新
    def update(self, dt):
        self.time += dt
        g = self.game
        # 房主：有人离开时提示
        host = g.lan.host
        if host is not None:
            drop = getattr(host, "last_drop", None)
            if drop:
                host.last_drop = None
                self._say(f"{drop['name']} 已离开房间", (235, 180, 130))
        # 点过「进入对局」：等房主把中途加入信息（MJ）推下来
        if self._want_join:
            cli = g.lan.client
            if cli is not None and cli.mid_join:
                self._going_live()
                return
            self._join_wait += dt
            if self._join_wait > 6.0:
                self._want_join = False
                self._say("房主没有响应，对局可能已经结束", (235, 180, 130))

        # 开局信号到达（房主自己 / 收到 START / 收到 COUNTDOWN）→ 进加载场景
        mv = g.lan.match_view()
        if mv.get("phase") in ("loading", "countdown"):
            g.machine.change(GameState.LOADING)
            return

        # 客户端：连接断了就退回大厅
        cli = g.lan.client
        if cli is not None and cli.status in (C.STATUS_CLOSED, C.STATUS_REJECTED,
                                              C.STATUS_FAILED):
            self._say(cli.message or "与房主的连接已断开", (240, 140, 120))
            g.lan.close_client()
            g.machine.change(GameState.LAN)

    def _say(self, text, color=(140, 230, 170)):
        self.message = text
        self.message_color = color

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        view = self.view()
        surface.fill((10, 14, 18))

        room = view.get("room") or "房间"
        lock = "[有密码] " if view.get("locked") else ""
        surface.blit(self.font_title.render(f"{lock}{room}", True, (150, 230, 120)), (56, 30))
        players = view.get("players", [])
        surface.blit(self.font_small.render(
            f"{len(players)}/{view.get('max', 4)} 人 · {'你是房主' if view.get('is_host') else '等待房主开局'}",
            True, (150, 165, 178)), (56, 74))
        playing = view.get("phase") == "playing"
        tip = ("对局已经开始，点「进入对局」回到场上" if playing
               else "先一起进集结区热身，房主在集结区按 Enter 正式开始")
        surface.blit(self.font_small.render(tip, True,
                                           (170, 220, 160) if playing else (110, 136, 152)),
                     (56, 96))

        for i in range(view.get("max", 4)):
            rect = self._row_rect(i)
            if i < len(players):
                self._draw_player(surface, rect, players[i], view)
            else:
                self._draw_empty(surface, rect, i + 1)

        # 按钮
        if playing:
            self._draw_join_button(surface, view)
        self._draw_ready_button(surface, view)
        if view.get("is_host") and not playing:
            self._draw_start_button(surface, view)

        if playing:
            hint = "Enter / 点击「进入对局」回到场上 · Esc 离开房间"
        elif view.get("is_host"):
            hint = "R 准备 / 取消准备 · Enter 进入集结区 · Esc 解散并返回"
        else:
            hint = "R 准备 / 取消准备 · Esc 离开房间"
        surface.blit(self.font_small.render(hint, True, (120, 132, 145)),
                     (56, g.sh - 40))

        # 提示放在按钮上方居中：贴底边容易被裁掉，玩家会以为「按了没反应」
        if self.message:
            txt = self.font.render(self.message, True, self.message_color)
            box = txt.get_rect(center=(g.sw // 2, g.sh - 214))
            bg = box.inflate(28, 14)
            layer = pygame.Surface(bg.size, pygame.SRCALPHA)
            pygame.draw.rect(layer, (14, 20, 26, 225), layer.get_rect(), border_radius=6)
            pygame.draw.rect(layer, (*self.message_color[:3], 110), layer.get_rect(), 1,
                             border_radius=6)
            surface.blit(layer, bg.topleft)
            surface.blit(txt, box)

    def _draw_player(self, surface, rect, player, view):
        color = self.game.lan.player_color(player.get("slot", 1))
        me = player.get("pid") == view.get("my_pid")
        pygame.draw.rect(surface, (20, 26, 32), rect, border_radius=6)
        pygame.draw.rect(surface, (46, 58, 68) if not me else (96, 140, 110),
                         rect, 1, border_radius=6)
        # 颜色方块
        chip = pygame.Rect(rect.x + 14, rect.y + 13, 24, 24)
        pygame.draw.rect(surface, color, chip, border_radius=4)
        surface.blit(self.font_small.render(f"P{player.get('slot', 1)}", True, (16, 20, 24)),
                     (chip.x + 4, chip.y + 4))
        # 昵称
        name = player.get("name", "玩家")
        if player.get("host"):
            name += "（房主）"
        surface.blit(self.font.render(name, True, (226, 236, 244)),
                     (rect.x + 52, rect.y + 14))
        if me:
            surface.blit(self.font_small.render("你", True, (120, 200, 150)),
                         (rect.x + 52 + self.font.size(name)[0] + 8, rect.y + 18))
        # 准备状态
        ready = player.get("ready", False)
        text = "已准备" if ready else "未准备"
        col = (120, 220, 150) if ready else (170, 150, 130)
        t = self.font.render(text, True, col)
        surface.blit(t, (rect.right - t.get_width() - 20, rect.y + 14))

    def _draw_empty(self, surface, rect, slot):
        color = self.game.lan.player_color(slot)
        pygame.draw.rect(surface, (16, 20, 25), rect, border_radius=6)
        pygame.draw.rect(surface, (38, 46, 54), rect, 1, border_radius=6)
        chip = pygame.Rect(rect.x + 14, rect.y + 13, 24, 24)
        pygame.draw.rect(surface, (40, 46, 54), chip, border_radius=4)
        surface.blit(self.font_small.render(f"P{slot}", True, (70, 80, 90)),
                     (chip.x + 4, chip.y + 4))
        surface.blit(self.font_small.render("空位 · 等待玩家加入", True, (90, 100, 110)),
                     (rect.x + 52, rect.y + 17))
        dim = tuple(int(c * 0.35) for c in color)
        pygame.draw.line(surface, dim, (rect.right - 60, rect.y + 25),
                         (rect.right - 20, rect.y + 25), 2)

    def _draw_ready_button(self, surface, view):
        g = self.game
        rect = self._ready_rect()
        me = self._me(view)
        ready = bool(me and me.get("ready"))
        bg = (52, 96, 68) if ready else (34, 44, 52)
        edge = (120, 220, 150) if ready else (70, 84, 96)
        pygame.draw.rect(surface, bg, rect, border_radius=6)
        pygame.draw.rect(surface, edge, rect, 2, border_radius=6)
        label = "已准备（R 取消）" if ready else "准备（R）"
        t = self.font_big.render(label, True, (226, 244, 232) if ready else (180, 195, 205))
        surface.blit(t, t.get_rect(center=rect.center))

    def _draw_join_button(self, surface, view):
        """对局进行中：准备按钮上方的绿色「进入对局」。"""
        rect = self._join_rect()
        busy = self._want_join
        pulse = 0.5 + 0.5 * math.sin(self.time * 4.0)
        if busy:
            bg, edge = (30, 46, 38), (90, 130, 104)
        else:
            bg = (44, 108, 72)
            edge = (int(120 + 60 * pulse), int(230 - 40 * pulse), 150)
            bg = (int(38 + 12 * pulse), int(96 + 18 * pulse), 64)
        pygame.draw.rect(surface, bg, rect, border_radius=6)
        pygame.draw.rect(surface, edge, rect, 2, border_radius=6)
        label = "正在进入…" if busy else "进入对局（Enter）"
        t = self.font_big.render(label, True,
                                 (200, 220, 210) if busy else (232, 255, 240))
        surface.blit(t, t.get_rect(center=rect.center))

    def _draw_start_button(self, surface, view):
        rect = self._start_rect()
        ok = view.get("can_start")
        bg = (46, 92, 120) if ok else (28, 34, 40)
        edge = (120, 210, 250) if ok else (60, 70, 80)
        pygame.draw.rect(surface, bg, rect, border_radius=6)
        pygame.draw.rect(surface, edge, rect, 2, border_radius=6)
        t = self.font_big.render("进入集结区（Enter）", True,
                                 (226, 240, 252) if ok else (110, 124, 136))
        surface.blit(t, t.get_rect(center=rect.center))

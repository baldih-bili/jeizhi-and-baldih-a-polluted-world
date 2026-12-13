"""局域网联机大厅（第一阶段 + 第二阶段）。

一屏两栏：
- 左：创建房间（房间名 + 可选密码）
- 右：同一局域网里的房间列表（房间名 / 人数 / 延迟 / 是否有密码）

键盘优先（与项目其余界面一致），同时支持鼠标点击。
没昵称时先弹一个输入层，填完写进 data/player_profile.json。
"""

import pygame

from src.core.game_state import GameState, State
from src.net import client as C
from src.ui.fonts import get_font
from src.ui.text_input import TextInput


class LanState(State):
    update_world = False

    F_NAME, F_PWD, F_CREATE, F_LIST, F_JOIN_PWD = range(5)

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(30)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.font_input = get_font(16)

        self.name_input = TextInput(16, placeholder="例如：渡鸦的房间")
        self.pwd_input = TextInput(12, mask=True, placeholder="留空则不设密码")
        self.join_pwd = TextInput(12, mask=True, placeholder="输入房间密码")
        self.nick_input = TextInput(12, placeholder="输入昵称")

        self.focus = self.F_NAME
        self.list_index = 0
        self.nick_modal = False
        self.pending_room = None
        self.auto_join = None       # 从主菜单点房间带过来的「待加入」
        self.message = ""
        self.message_color = (140, 230, 170)
        self.time = 0.0

    # ---------------------------------------------------------- 进入 / 离开
    def on_enter(self, prev_state=None):
        g = self.game
        self.message = ""
        self.pending_room = None
        self.list_index = 0
        # 主菜单点房间带过来的请求（可能是「已开始游玩」的房间）
        self.auto_join = getattr(g, "pending_lan_room", None)
        g.pending_lan_room = None
        g.lan.open_lobby()
        # 联机过场素材（约 141MB）：只在进联机大厅时补，单人玩家不该白下
        try:
            g.video_assets.ensure_async()
        except Exception:
            pass
        if not g.lan.has_nickname():
            self.nick_modal = True
            self.nick_input.clear()
            self.nick_input.activate()
        else:
            self._focus_to(self.F_NAME)
            if self.auto_join is not None:
                self._join_pending()

    def on_exit(self, next_state=None):
        for inp in (self.name_input, self.pwd_input, self.join_pwd, self.nick_input):
            inp.deactivate()
        if next_state == GameState.MENU:
            self.game.lan.close_lobby()

    # ---------------------------------------------------------- 焦点
    def _focus_to(self, idx):
        for inp in (self.name_input, self.pwd_input, self.join_pwd):
            inp.deactivate()
        self.focus = idx
        if idx == self.F_NAME:
            self.name_input.activate()
        elif idx == self.F_PWD:
            self.pwd_input.activate()
        elif idx == self.F_JOIN_PWD:
            self.join_pwd.activate()

    def _focus_ring(self):
        ring = [self.F_NAME, self.F_PWD, self.F_CREATE, self.F_LIST]
        if self.pending_room is not None:
            ring.insert(3, self.F_JOIN_PWD)
        return ring

    def _move_focus(self, step):
        ring = self._focus_ring()
        i = ring.index(self.focus) if self.focus in ring else 0
        self._focus_to(ring[(i + step) % len(ring)])
        self.game.audio.play("ui_move")

    # ---------------------------------------------------------- 事件
    def handle_event(self, event):
        g = self.game
        if self.nick_modal:
            return self._handle_nick(event)

        # 鼠标
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self._handle_click(event.pos):
                return True

        consumed, enter = self._route_text(event)
        if consumed:
            if enter:
                self._on_enter_key()
            return True

        if event.type != pygame.KEYDOWN:
            return False
        k = g.keys
        if k.match(event, "menu_up"):
            if self.focus == self.F_LIST:
                self._move_list(-1)
            else:
                self._move_focus(-1)
            return True
        if k.match(event, "menu_down"):
            if self.focus == self.F_LIST:
                self._move_list(1)
            else:
                self._move_focus(1)
            return True
        if event.key == pygame.K_TAB:
            self._move_focus(-1 if event.mod & pygame.KMOD_SHIFT else 1)
            return True
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._on_enter_key()
            return True
        if k.match(event, "reload"):          # R 键：刷新列表
            g.lan.refresh_rooms()
            self._say("已刷新房间列表")
            return True
        if k.match(event, "cancel"):
            g.audio.play("ui_cancel")
            g.machine.change(GameState.MENU)
            return True
        return False

    def _route_text(self, event):
        """把输入事件交给当前聚焦的输入框。"""
        target = {
            self.F_NAME: self.name_input,
            self.F_PWD: self.pwd_input,
            self.F_JOIN_PWD: self.join_pwd,
        }.get(self.focus)
        if target is None:
            return False, False
        return target.handle_event(event)

    def _on_enter_key(self):
        g = self.game
        if self.focus == self.F_NAME:
            self._focus_to(self.F_PWD)
        elif self.focus == self.F_PWD:
            self._create_room()
        elif self.focus == self.F_CREATE:
            self._create_room()
        elif self.focus == self.F_JOIN_PWD:
            self._confirm_join()
        elif self.focus == self.F_LIST:
            self._select_room()

    # ---------------------------------------------------------- 昵称
    def _handle_nick(self, event):
        consumed, enter = self.nick_input.handle_event(event)
        if consumed and enter:
            self._commit_nick()
            return True
        if consumed:
            return True
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.nick_modal = False
            self.nick_input.deactivate()
            self.game.machine.change(GameState.MENU)
            return True
        return True

    def _commit_nick(self):
        name = self.nick_input.value
        if not name:
            self._say("昵称不能为空", (240, 150, 120))
            return
        saved = self.game.lan.set_nickname(name)
        self.nick_modal = False
        self.nick_input.deactivate()
        self._say(f"昵称已保存：{saved}")
        self._focus_to(self.F_NAME)
        if self.auto_join is not None:
            self._join_pending()

    def _join_pending(self):
        """把主菜单带过来的房间直接连上（有密码就先要密码）。"""
        room = self.auto_join
        if room is None:
            return
        if room.get("locked"):
            self.pending_room = room
            self.join_pwd.clear()
            self._focus_to(self.F_JOIN_PWD)
            self._say("该房间需要密码", (230, 200, 130))
            return
        self.auto_join = None
        self._start_join(room, "")

    # ---------------------------------------------------------- 操作
    def _say(self, text, color=(140, 230, 170)):
        self.message = text
        self.message_color = color

    def _create_room(self):
        g = self.game
        if not g.lan.has_nickname():
            self.nick_modal = True
            self.nick_input.activate()
            return
        ok, err = g.lan.create_room(self.name_input.value, self.pwd_input.value)
        if not ok:
            self._say(f"开房失败：{err}", (240, 140, 120))
            g.audio.play("ui_cancel")
            return
        g.audio.play("ui_confirm")
        g.machine.change(GameState.ROOM)

    def _move_list(self, step):
        rooms = self.game.lan.rooms()
        if not rooms:
            return
        self.list_index = (self.list_index + step) % len(rooms)
        self.game.audio.play("ui_move")

    def _select_room(self):
        rooms = self.game.lan.rooms()
        if not rooms:
            self._say("还没有发现房间，确认房主已开房且在同一局域网", (230, 200, 130))
            return
        room = rooms[min(self.list_index, len(rooms) - 1)]
        if room.get("locked"):
            self.pending_room = room
            self.join_pwd.clear()
            self._focus_to(self.F_JOIN_PWD)
            self._say("该房间需要密码", (230, 200, 130))
            return
        self._start_join(room, "")

    def _confirm_join(self):
        if self.pending_room is None:
            return
        self._start_join(self.pending_room, self.join_pwd.value)

    def _start_join(self, room, password):
        g = self.game
        if not g.lan.has_nickname():
            self.nick_modal = True
            self.nick_input.activate()
            return
        g.lan.join_room(room, password)
        self.message = f"正在加入「{room.get('name', '')}」…"
        self.message_color = (150, 200, 240)

    # ---------------------------------------------------------- 鼠标
    def _rects(self):
        g = self.game
        left = pygame.Rect(56, 0, 520, 0)
        name_r = pygame.Rect(left.x, 204, 300, 34)
        pwd_r = pygame.Rect(left.x, 262, 300, 34)
        create_r = pygame.Rect(left.x, 318, 220, 40)
        list_x = 640
        rows = [pygame.Rect(list_x, 196 + i * 46, 560, 40) for i in range(5)]
        pwd_join = pygame.Rect(list_x, g.sh - 128, 260, 34)
        return name_r, pwd_r, create_r, rows, pwd_join

    def _handle_click(self, pos):
        name_r, pwd_r, create_r, rows, pwd_join = self._rects()
        if name_r.collidepoint(pos):
            self._focus_to(self.F_NAME)
            return True
        if pwd_r.collidepoint(pos):
            self._focus_to(self.F_PWD)
            return True
        if create_r.collidepoint(pos):
            self._focus_to(self.F_CREATE)
            self._create_room()
            return True
        if self.pending_room is not None and pwd_join.collidepoint(pos):
            self._focus_to(self.F_JOIN_PWD)
            return True
        rooms = self.game.lan.rooms()
        for i, r in enumerate(rows):
            if i < len(rooms) and r.collidepoint(pos):
                self.list_index = i
                self._focus_to(self.F_LIST)
                self._select_room()
                return True
        return False

    # ---------------------------------------------------------- 更新
    def update(self, dt):
        self.time += dt
        cli = self.game.lan.client
        if cli is None:
            return
        if cli.status == C.STATUS_JOINED:
            # 房里已经开打了（房主下发了 MJ）：跳过房间页，直接加载那张地图
            self.game.machine.change(
                GameState.LOADING if cli.mid_join else GameState.ROOM)
        elif cli.status in (C.STATUS_REJECTED, C.STATUS_FAILED, C.STATUS_CLOSED):
            self._say(cli.message or "连接失败", (240, 140, 120))
            self.game.audio.play("ui_cancel")
            self.game.lan.close_client()
            self.pending_room = None
            self._focus_to(self.F_LIST)

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        surface.fill((10, 14, 18))
        surface.blit(self.font_title.render("局域网联机", True, (150, 230, 120)), (56, 30))
        nick = g.lan.nickname
        line = f"昵称：{nick}" if nick else "昵称：（未设置）"
        surface.blit(self.font.render(line, True, (188, 200, 210)), (56, 76))
        surface.blit(self.font_small.render("Tab / 上下键 切换焦点 · Enter 确认 · R 刷新 · Esc 返回",
                                            True, (120, 132, 145)), (56, 108))
        surface.blit(self.font_small.render(
            "标记「进行中」的房间=对局已开打，加入会直接落到房主当前所在的地图",
            True, (196, 168, 112)), (640, g.sh - 44))

        name_r, pwd_r, create_r, rows, pwd_join = self._rects()
        self._draw_left(surface, name_r, pwd_r, create_r)
        self._draw_right(surface, rows, pwd_join)

        if self.message:
            surface.blit(self.font_small.render(self.message, True, self.message_color),
                         (56, g.sh - 42))
        if self.nick_modal:
            self._draw_nick_modal(surface)

    def _panel(self, surface, rect, title):
        bg = pygame.Surface(rect.size, pygame.SRCALPHA)
        bg.fill((18, 24, 30, 210))
        surface.blit(bg, rect.topleft)
        pygame.draw.rect(surface, (46, 56, 66), rect, 1, border_radius=6)
        surface.blit(self.font.render(title, True, (205, 218, 228)),
                     (rect.x + 16, rect.y + 12))

    def _draw_left(self, surface, name_r, pwd_r, create_r):
        panel = pygame.Rect(56, 140, 520, 234)
        self._panel(surface, panel, "创建房间")

        surface.blit(self.font_small.render("房间名", True, (150, 165, 178)), (name_r.x, name_r.y - 20))
        self.name_input.draw(surface, name_r, self.font_input, self.focus == self.F_NAME)
        self.name_input.draw_caret(surface, name_r, self.font_input, self.time)

        surface.blit(self.font_small.render("密码（可留空）", True, (150, 165, 178)), (pwd_r.x, pwd_r.y - 20))
        self.pwd_input.draw(surface, pwd_r, self.font_input, self.focus == self.F_PWD)
        self.pwd_input.draw_caret(surface, pwd_r, self.font_input, self.time)

        sel = self.focus == self.F_CREATE
        pygame.draw.rect(surface, (46, 96, 66) if sel else (30, 44, 38), create_r, border_radius=5)
        pygame.draw.rect(surface, (120, 220, 150) if sel else (62, 84, 70), create_r, 2, border_radius=5)
        txt = self.font.render("创建房间并进入", True, (226, 244, 230) if sel else (160, 190, 168))
        surface.blit(txt, txt.get_rect(center=create_r.center))

    def _draw_right(self, surface, rows, pwd_join):
        g = self.game
        rooms = g.lan.rooms()
        panel_h = max(234, min(g.sh - 300, 96 + len(rooms) * 46))
        panel = pygame.Rect(640, 140, 584, panel_h)
        self._panel(surface, panel, "局域网房间")
        if not rooms:
            surface.blit(self.font_small.render("正在搜索局域网内的房间…",
                                                True, (130, 145, 158)),
                         (panel.x + 16, panel.y + 52))
            surface.blit(self.font_small.render("（房主需先创建房间；两端要在同一局域网）",
                                                True, (100, 112, 124)),
                         (panel.x + 16, panel.y + 76))
        for i, room in enumerate(rooms[:5]):
            rect = rows[i]
            sel = self.focus == self.F_LIST and i == self.list_index
            if sel:
                pygame.draw.rect(surface, (34, 46, 40), rect, border_radius=4)
                pygame.draw.rect(surface, (120, 220, 150), rect, 1, border_radius=4)
            playing = bool(room.get("playing"))
            label = str(room["name"])
            if playing and len(label) > 7:
                label = label[:6] + "…"        # 给「进行中」标签腾位置
            name = f"◆ {label}" if sel else f"   {label}"
            surface.blit(self.font.render(name, True,
                                         (255, 235, 150) if sel else (200, 212, 222)),
                         (rect.x + 10, rect.y + 9))
            info = f"{room['players']}/{room['max']}"
            surface.blit(self.font_small.render(info, True, (170, 210, 230)),
                         (rect.x + 300, rect.y + 12))
            if playing:
                # 对局进行中：点进去就是「中途加入」，直接落到房主当前所在的地图
                tag = self.font_small.render("● 进行中", True, (250, 206, 130))
                surface.blit(tag, (rect.x + 150, rect.y + 13))
            ping = room.get("ping")
            ping_txt = f"{ping} ms" if isinstance(ping, int) else "— ms"
            pcol = (140, 220, 160) if isinstance(ping, int) and ping < 60 else (220, 200, 130)
            surface.blit(self.font_small.render(ping_txt, True, pcol),
                         (rect.x + 370, rect.y + 12))
            if room.get("locked"):
                surface.blit(self.font_small.render("有密码", True, (230, 190, 120)),
                             (rect.x + 468, rect.y + 12))
            host = room.get("ip", "")
            surface.blit(self.font_small.render(host, True, (110, 122, 134)),
                         (rect.x + 520, rect.y + 12))

        if self.pending_room is not None:
            label = f"「{self.pending_room['name']}」需要密码"
            surface.blit(self.font_small.render(label, True, (230, 200, 130)),
                         (pwd_join.x, pwd_join.y - 20))
            self.join_pwd.draw(surface, pwd_join, self.font_input,
                               self.focus == self.F_JOIN_PWD)
            self.join_pwd.draw_caret(surface, pwd_join, self.font_input, self.time)
            surface.blit(self.font_small.render("Enter 加入", True, (150, 200, 170)),
                         (pwd_join.right + 12, pwd_join.y + 9))

    def _draw_nick_modal(self, surface):
        g = self.game
        mask = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        mask.fill((0, 0, 0, 210))
        surface.blit(mask, (0, 0))
        box = pygame.Rect(0, 0, 460, 200)
        box.center = (g.sw // 2, g.sh // 2)
        pygame.draw.rect(surface, (22, 30, 36), box, border_radius=8)
        pygame.draw.rect(surface, (120, 220, 150), box, 2, border_radius=8)
        surface.blit(self.font.render("先起个昵称吧", True, (225, 240, 230)),
                     (box.x + 24, box.y + 20))
        surface.blit(self.font_small.render("联机时队友会看到这个名字", True, (140, 158, 170)),
                     (box.x + 24, box.y + 52))
        inp = pygame.Rect(box.x + 24, box.y + 86, 300, 36)
        self.nick_input.draw(surface, inp, self.font_input, True)
        self.nick_input.draw_caret(surface, inp, self.font_input, self.time)
        surface.blit(self.font_small.render("Enter 确认 · Esc 返回主菜单", True, (130, 145, 158)),
                     (box.x + 24, box.y + 142))

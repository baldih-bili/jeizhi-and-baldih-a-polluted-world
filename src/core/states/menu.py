"""主菜单状态。

除了菜单选项，主菜单还会常驻扫描局域网房间（`lan.watch_rooms()`）：
屏幕下方列出**房间名 / 人数 / 是否已开始游玩**，点一下就能进。
已经开打的房间点进去就是「中途加入」——会直接落到房主当前所在的区域。
"""

import pygame

from src.core.game_state import State, GameState
from src.core.version import VERSION
from src.net import client as C
from src.ui.fonts import get_font

# 房间列表在屏幕下方，最多显示这么多行
MAX_ROWS = 4


class MenuState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(48)
        self.font = get_font(22)
        self.font_small = get_font(15)
        self.font_room = get_font(16)
        self.index = 0
        self.options = ["开始游戏", "继续（读档）", "联机（局域网）", "设置", "退出"]
        self.time = 0.0
        self.rooms = []
        self.room_index = -1        # -1 = 焦点在菜单选项上，>=0 = 在房间列表里
        self.scroll = 0
        # 启动检查更新：查到新版本就在主菜单弹窗询问（每次启动只自动弹一次）
        self.update_modal = False
        self.update_index = 0       # 0 = 主按钮，1 = 稍后
        self.update_shown = False   # 本次启动是否已经自动弹过
        self.update_msg = ""
        self.update_exit = 0.0      # >0 表示正在倒计时退出（安装完成后）

    # ---------------------------------------------------------- 生命周期
    def on_enter(self, prev_state=None):
        self.time = 0.0
        self.room_index = -1
        self.scroll = 0
        # 从对局 / 熔毁演出 / 结局回到主菜单：先把红屏闪光、受击红框、
        # 循环警报与熔毁主题曲收干净（这些只在世界推进时才会自然衰减）
        if prev_state is not None:
            try:
                self.game.leave_to_menu()
            except Exception:
                pass
        # 主菜单不放区域 BGM
        self.game.audio.stop_music(600)
        self.game.audio.set_ambient([])
        # 常驻扫描局域网房间（不阻塞：UDP 在后台收包）
        try:
            self.game.lan.watch_rooms()
        except Exception:
            pass

    def on_exit(self, next_state=None):
        if next_state != GameState.LAN:
            try:
                self.game.lan.stop_watching()
            except Exception:
                pass

    # ---------------------------------------------------------- 事件
    def handle_event(self, event):
        g = self.game
        if self.update_modal:
            return self._handle_update_event(event)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self._handle_click(event.pos):
                return True
            return False
        if event.type != pygame.KEYDOWN:
            return False
        k = g.keys
        if k.match(event, "update_prompt"):
            # U：手动再打开更新窗口（点了「稍后」也能回来）
            self._open_update_modal()
            return True
        if k.match(event, "menu_up"):
            if self.room_index > 0:
                self.room_index -= 1
                self._clamp_scroll()
                g.audio.play("ui_move")
            elif self.room_index == 0:
                self.room_index = -1
                self.index = len(self.options) - 1
                g.audio.play("ui_move")
            else:
                self.index = (self.index - 1) % len(self.options)
                g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            if self.room_index >= 0:
                if self.room_index < len(self.rooms) - 1:
                    self.room_index += 1
                    self._clamp_scroll()
                    g.audio.play("ui_move")
            elif self.index == len(self.options) - 1 and self.rooms:
                # 从「退出」再往下 = 进入房间列表
                self.room_index = 0
                g.audio.play("ui_move")
            else:
                self.index = (self.index + 1) % len(self.options)
                g.audio.play("ui_move")
        elif k.match(event, "confirm"):
            if self.room_index >= 0 and self.room_index < len(self.rooms):
                self._join(self.rooms[self.room_index])
            else:
                self._select()
        elif k.match(event, "cancel"):
            g.running = False
        return True

    def _clamp_scroll(self):
        if self.room_index < self.scroll:
            self.scroll = self.room_index
        elif self.room_index >= self.scroll + MAX_ROWS:
            self.scroll = self.room_index - MAX_ROWS + 1

    def _select(self):
        g = self.game
        g.audio.play("ui_confirm")
        choice = self.options[self.index]
        if choice == "开始游戏":
            # 先让玩家选择：进入引导关卡 / 跳过引导直接正式关卡
            # （此前直接进教学，老玩家无法跳过；教学 BOSS 缺失还会卡死）
            g.machine.change(GameState.TUTORIAL_CHOICE)
        elif choice == "继续（读档）":
            if g.save_system.has_any_save():
                if not g.load_game():
                    g.toast("读档失败")
            else:
                g.toast("没有可用的存档")
        elif choice == "联机（局域网）":
            g.machine.change(GameState.LAN)
        elif choice == "设置":
            g.open_settings()
        elif choice == "退出":
            g.running = False

    # ---------------------------------------------------------- 加入房间
    def _join(self, room):
        """点房间 = 直接进。已开打的房间走「中途加入」，落到房主当前地图。"""
        g = self.game
        if not g.lan.has_nickname():
            # 昵称在联机大厅里统一填，把选中的房间带过去
            g.pending_lan_room = dict(room)
            g.toast("先起个昵称再进房间", 2.5)
            g.machine.change(GameState.LAN)
            return
        if room.get("locked"):
            g.pending_lan_room = dict(room)
            g.machine.change(GameState.LAN)
            return
        playing = bool(room.get("playing"))
        full = (int(room.get("players", 1)) >= int(room.get("max", 8)))
        if full and not playing:
            g.toast(f"「{room.get('name', '')}」已满", 2.0)
            g.audio.play("ui_cancel")
            return
        g.audio.play("ui_confirm")
        name = room.get("name", "")
        if playing:
            g.toast(f"中途加入「{name}」· 正在同步当前地图进度…", 3.0)
        else:
            g.toast(f"正在加入「{name}」…", 2.0)
        self.game.lan.join_room(room, room.get("_pwd", ""))

    # ---------------------------------------------------------- 鼠标
    def _room_rects(self):
        """房间行的点击热区（与 draw 用同一套几何）。"""
        g = self.game
        rows = min(MAX_ROWS, max(0, len(self.rooms) - self.scroll))
        x = g.sw // 2 - 300
        y0 = self._list_top() + 34
        return [pygame.Rect(x, y0 + i * 34, 600, 30) for i in range(rows)]

    def _list_top(self):
        return self.game.sh - 250

    def _option_rects(self):
        """主菜单选项点击热区（与 draw 的坐标一致，文字居中宽约 260）。"""
        g = self.game
        return [pygame.Rect(g.sw // 2 - 130, g.sh // 2 - 110 + i * 42 - 12, 260, 34)
                for i in range(len(self.options))]

    def _handle_click(self, pos):
        # 主菜单选项：鼠标可直接点「开始/继续/联机/设置/退出」
        for i, rect in enumerate(self._option_rects()):
            if rect.collidepoint(pos):
                self.index = i
                self.room_index = -1
                self._select()
                return True
        for i, rect in enumerate(self._room_rects()):
            if rect.collidepoint(pos):
                idx = self.scroll + i
                if idx < len(self.rooms):
                    self.room_index = idx
                    self._join(self.rooms[idx])
                    return True
        return False

    # ---------------------------------------------------------- 更新弹窗
    def _updater(self):
        up = getattr(self.game, "updater", None)
        if up is None or not getattr(up, "enabled", False):
            return None
        return up

    def _open_update_modal(self):
        up = self._updater()
        if up is None:
            return
        self.update_modal = True
        self.update_index = 0
        self.update_msg = ""
        self.game.audio.play("ui_move")

    def _update_labels(self):
        """两个按钮的文案：左边随状态变，右边永远是「稍后/关闭」。"""
        up = self._updater()
        st = getattr(up, "state", "") if up is not None else ""
        if st == "available":
            return "立即更新", "稍后"
        if st == "downloading":
            return "后台下载", "关闭"
        if st == "ready":
            return "立即安装（退出游戏）", "稍后"
        if st == "error":
            return "重试", "关闭"
        if st == "checking":
            return "检查中…", "稍后"
        if st == "latest":
            return "已是最新", "关闭"
        return "检查更新", "关闭"

    def _update_buttons(self):
        g = self.game
        w, h = 560, 236
        rect = pygame.Rect((g.sw - w) // 2, (g.sh - h) // 2, w, h)
        bw, bh = 196, 42
        y = rect.bottom - 58
        b0 = pygame.Rect(rect.centerx - bw - 10, y, bw, bh)
        b1 = pygame.Rect(rect.centerx + 10, y, bw, bh)
        return rect, b0, b1

    def _update_confirm(self):
        """点主按钮：按当前状态决定做什么（检查 / 下载 / 安装 / 重试）。"""
        g = self.game
        up = self._updater()
        if up is None:
            self.update_modal = False
            return
        st = up.state
        if st == "available":
            up.download_async()
            self.update_msg = f"开始下载 v{up.info.version if up.info else ''}…"
            g.audio.play("ui_confirm")
            return
        if st == "downloading":
            self.update_modal = False
            g.toast("更新包在后台继续下载…", 2.5)
            g.audio.play("ui_confirm")
            return
        if st == "ready":
            # 关键：restart=False —— 替换完直接退出，不拉起新进程
            ok, msg = up.apply_update(restart=False)
            self.update_msg = msg
            g.audio.play("ui_confirm" if ok else "ui_cancel")
            if ok:
                self.update_exit = 1.3      # 让提示露一下脸再退出
            return
        if st == "error":
            if up.info is not None:
                up.download_async()
            else:
                up.check_async()
            self.update_msg = "正在重试…"
            g.audio.play("ui_move")
            return
        if st == "latest":
            self.update_modal = False
            return
        up.check_async()
        self.update_msg = "正在检查更新…"
        g.audio.play("ui_move")

    def _handle_update_event(self, event):
        if self.update_exit > 0:
            return True                     # 已经在退出倒计时，别接输入
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            _, b0, b1 = self._update_buttons()
            if b1.collidepoint(event.pos):
                self.update_modal = False
                self.game.audio.play("ui_cancel")
                return True
            if b0.collidepoint(event.pos):
                self._update_confirm()
                return True
            return True
        if event.type == pygame.MOUSEMOTION:
            return True
        if event.type != pygame.KEYDOWN:
            return True
        k = self.game.keys
        if k.match(event, "cancel"):
            self.update_modal = False
            self.game.audio.play("ui_cancel")
            return True
        if k.match(event, "menu_left") or k.match(event, "menu_right"):
            self.update_index = 1 - self.update_index
            self.game.audio.play("ui_move")
            return True
        if k.match(event, "confirm"):
            if self.update_index == 0:
                self._update_confirm()
            else:
                self.update_modal = False
                self.game.audio.play("ui_cancel")
            return True
        return True

    # ---------------------------------------------------------- 更新
    def update(self, dt):
        self.time += dt
        g = self.game
        try:
            self.rooms = g.lan.rooms()
        except Exception:
            self.rooms = []
        if self.room_index >= len(self.rooms):
            self.room_index = -1 if not self.rooms else len(self.rooms) - 1

        # 启动检查的结果：查到新版本就自动弹窗（每次启动一次）
        up = self._updater()
        if (up is not None and up.available and not self.update_shown
                and not self.update_modal and self.update_exit <= 0):
            self.update_shown = True
            self.update_modal = True
            self.update_index = 0
            self.update_msg = ""
            g.audio.play("ui_confirm")

        # 安装完成后的体面退出（不重启，玩家自己再打开）
        if self.update_exit > 0:
            self.update_exit -= dt
            if self.update_exit <= 0:
                g.running = False
                return

        # 从主菜单直接连房：连上后按「是否已开打」分流
        cli = g.lan.client
        if cli is None:
            return
        if cli.status == C.STATUS_JOINED:
            g.machine.change(GameState.LOADING if cli.mid_join else GameState.ROOM)
        elif cli.status in (C.STATUS_REJECTED, C.STATUS_FAILED, C.STATUS_CLOSED):
            g.toast(cli.message or "连接失败", 3.0)
            g.audio.play("ui_cancel")
            g.lan.close_client()

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        surface.fill((10, 14, 18))
        # 标题
        title = self.font_title.render("RBMK显示屏", True, (150, 230, 120))
        surface.blit(title, title.get_rect(center=(g.sw // 2, g.sh // 2 - 200)))
        sub = self.font_small.render("RBMK-4 · 2180 · 2D 原型", True, (120, 150, 130))
        surface.blit(sub, sub.get_rect(center=(g.sw // 2, g.sh // 2 - 160)))

        for i, opt in enumerate(self.options):
            selected = i == self.index and self.room_index < 0
            color = (255, 235, 150) if selected else (170, 180, 190)
            txt = self.font.render(("◆ " if selected else "   ") + opt, True, color)
            surface.blit(txt, txt.get_rect(center=(g.sw // 2, g.sh // 2 - 110 + i * 42)))

        self._draw_rooms(surface)

        self._draw_video_progress(surface, g)

        # 署名（协议要求：衍生版必须在玩家可见处标注原作者与来源）
        credit = get_font(12).render(
            "基于《被污染的世界》修改 · 原作者：树上的节枝jiezhi · gitee.com/jiezhi-bililbli/a-polluted-world",
            True, (110, 128, 140))
        surface.blit(credit, credit.get_rect(bottomleft=(18, g.sh - 14)))

        # 版本号：右下角常驻（截图报 Bug 时能直接看出是哪个包）
        ver = self.font_small.render(f"v{VERSION} RBMK", True, (92, 110, 100))
        surface.blit(ver, ver.get_rect(bottomright=(g.sw - 18, g.sh - 14)))

        # 有新版本时在底部提示一句（真正的下载/替换在弹窗里）
        up = getattr(g, "updater", None)
        if up is not None and up.available:
            name = up.info.version if up.info else ""
            tip = (f"发现新版本 v{name} · 按 U 查看更新" if name
                   else "发现新版本 · 按 U 查看更新")
            msg = self.font_small.render(tip, True, (250, 220, 130))
            surface.blit(msg, msg.get_rect(center=(g.sw // 2, g.sh - 72)))

        hint = "上下键 选择 | Enter 确认 | F2 设置 | Esc 退出"
        font_h = self.font_small
        if self.rooms:
            hint = "上下键 选择（下到底进入房间列表）| Enter 进入 / 加入 | F2 设置 | Esc 退出"
            font_h = get_font(14)
        h = font_h.render(hint, True, (110, 120, 130))
        surface.blit(h, h.get_rect(center=(g.sw // 2, g.sh - 40)))

        if self.update_modal or self.update_exit > 0:
            self._draw_update_modal(surface)

    def _draw_video_progress(self, surface, g):
        """素材下载进度：只在下的时候出现，一条细条 + 一句人话。"""
        va = getattr(g, "video_assets", None)
        if va is None:
            return
        from src.core.video_assets import STATE_CHECK, STATE_DOWNLOAD
        if va.state not in (STATE_CHECK, STATE_DOWNLOAD):
            return
        w = 300
        x = g.sw - w - 24
        y = g.sh - 56
        p = va.progress if va.state == STATE_DOWNLOAD else 0.0
        pygame.draw.rect(surface, (24, 30, 36), pygame.Rect(x, y, w, 6), border_radius=3)
        if p > 0:
            pygame.draw.rect(surface, (110, 200, 240),
                             pygame.Rect(x, y, max(3, int(w * p)), 6), border_radius=3)
        mb = va.total / 1048576.0
        txt = ("正在补齐视频素材…" if va.state == STATE_CHECK
               else f"视频素材 {va.progress * 100:.0f}%（共 {mb:.0f}MB）")
        img = self.font_small.render(txt, True, (130, 160, 180))
        surface.blit(img, img.get_rect(bottomright=(x + w, y - 4)))

    def _draw_rooms(self, surface):
        """屏幕下方的「附近房间」：房间名 / 人数 / 是否已开打。"""
        g = self.game
        top = self._list_top()
        x = g.sw // 2 - 300
        w = 600
        panel = pygame.Rect(x - 14, top, w + 28, 34 + min(MAX_ROWS, max(2, len(self.rooms))) * 34 + 10)
        layer = pygame.Surface(panel.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (14, 20, 26, 205), layer.get_rect(), border_radius=8)
        pygame.draw.rect(layer, (54, 70, 82, 200), layer.get_rect(), 1, border_radius=8)
        surface.blit(layer, panel.topleft)

        title = "局域网房间" if self.rooms else "正在搜索局域网房间…"
        surface.blit(self.font_small.render(title, True, (150, 200, 176)),
                     (x, top + 9))
        if self.rooms:
            cnt = f"{len(self.rooms)} 个"
            cimg = self.font_small.render(cnt, True, (130, 150, 162))
            surface.blit(cimg, (x + w - cimg.get_width(), top + 9))
        else:
            surface.blit(self.font_small.render("（房主开房后会自动出现在这里）",
                                                True, (96, 110, 122)),
                         (x + 120, top + 9))

        rects = self._room_rects()
        for i, rect in enumerate(rects):
            idx = self.scroll + i
            if idx >= len(self.rooms):
                break
            room = self.rooms[idx]
            sel = idx == self.room_index
            if sel:
                pygame.draw.rect(surface, (30, 44, 38), rect, border_radius=5)
                pygame.draw.rect(surface, (120, 220, 150), rect, 1, border_radius=5)
            name = str(room.get("name", ""))[:14]
            playing = bool(room.get("playing"))
            full = int(room.get("players", 1)) >= int(room.get("max", 8))
            # 左：房间名（选中打点）
            surface.blit(self.font_room.render(("◆ " if sel else "   ") + name, True,
                                               (255, 235, 150) if sel else (206, 218, 228)),
                         (rect.x + 4, rect.y + 6))
            # 中：状态
            if playing:
                st_txt, st_col = "● 已开始游玩", (250, 206, 130)
            elif full:
                st_txt, st_col = "○ 已满", (206, 140, 126)
            else:
                st_txt, st_col = "○ 等待中", (150, 220, 176)
            surface.blit(self.font_small.render(st_txt, True, st_col),
                         (rect.x + 250, rect.y + 7))
            # 右：人数 / 密码
            people = f"{int(room.get('players', 1))}/{int(room.get('max', 8))} 人"
            surface.blit(self.font_small.render(people, True, (176, 206, 226)),
                         (rect.x + 380, rect.y + 7))
            if room.get("locked"):
                surface.blit(self.font_small.render("有密码", True, (226, 190, 120)),
                             (rect.x + 480, rect.y + 7))

        if self.rooms and self.room_index >= 0:
            tip = "Enter 加入 · 已开始游玩的房间会直接落到房主当前地图"
            surface.blit(self.font_small.render(tip, True, (140, 170, 150)),
                         (x, panel.bottom - 2))

    @staticmethod
    def _wrap(text, font, width, max_lines):
        """按像素宽度断行（中文没有空格，只能逐字量）。"""
        out, cur = [], ""
        for ch in str(text or "").replace("\r", ""):
            if ch == "\n":
                out.append(cur)
                cur = ""
                if len(out) >= max_lines:
                    break
                continue
            if font.size(cur + ch)[0] > width:
                out.append(cur)
                cur = ch
                if len(out) >= max_lines:
                    break
            else:
                cur += ch
        if len(out) < max_lines and cur:
            out.append(cur)
        return out[:max_lines]

    def _draw_update_modal(self, surface):
        """更新询问弹窗：发现新版本 → 立即更新 / 稍后。"""
        g = self.game
        up = self._updater()
        rect, b0, b1 = self._update_buttons()

        shade = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        shade.fill((4, 6, 10, 178))
        surface.blit(shade, (0, 0))

        panel = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(panel, (17, 23, 29, 252), panel.get_rect(), border_radius=12)
        pygame.draw.rect(panel, (74, 138, 104, 235), panel.get_rect(), 1, border_radius=12)
        surface.blit(panel, rect.topleft)

        st = getattr(up, "state", "") if up is not None else ""
        info = getattr(up, "info", None) if up is not None else None

        head = "已是最新版本" if st == "latest" else "发现新版本"
        head_col = (150, 235, 150) if st in ("available", "downloading", "ready") else (200, 216, 224)
        surface.blit(self.font.render(head, True, head_col), (rect.x + 24, rect.y + 18))

        if info is not None:
            sub = f"当前 v{VERSION}　→　新版本 v{info.version}"
        else:
            sub = f"当前 v{VERSION}"
        surface.blit(self.font_small.render(sub, True, (214, 228, 236)), (rect.x + 24, rect.y + 54))

        y = rect.y + 80
        if info is not None and info.size:
            mb = info.size / (1024 * 1024)
            surface.blit(self.font_small.render(f"安装包 {mb:.1f} MB", True, (146, 170, 184)),
                         (rect.x + 24, y))
            y += 22
        notes = (getattr(info, "notes", "") if info is not None else "") or ""
        for line in self._wrap(notes, self.font_small, rect.w - 48, 3):
            surface.blit(self.font_small.render(line, True, (166, 186, 196)), (rect.x + 24, y))
            y += 20

        bar_y = rect.bottom - 96
        if st == "downloading":
            prog = max(0.0, min(1.0, float(getattr(up, "progress", 0.0))))
            bar = pygame.Rect(rect.x + 24, bar_y, rect.w - 48, 8)
            pygame.draw.rect(surface, (30, 40, 48), bar, border_radius=4)
            if prog > 0:
                fill = bar.copy()
                fill.w = max(2, int(bar.w * prog))
                pygame.draw.rect(surface, (108, 216, 150), fill, border_radius=4)
            surface.blit(self.font_small.render(f"下载中 {int(prog * 100)}%", True, (150, 220, 176)),
                         (rect.x + 24, bar_y - 20))
        elif self.update_msg:
            surface.blit(self.font_small.render(self.update_msg, True, (250, 214, 130)),
                         (rect.x + 24, bar_y - 20))
        elif st == "ready":
            surface.blit(self.font_small.render("安装完成后游戏会关闭，请自行重新打开",
                                                True, (168, 186, 196)),
                         (rect.x + 24, bar_y - 20))

        labels = self._update_labels()
        mouse = pygame.mouse.get_pos()
        for i, (btn, label) in enumerate(((b0, labels[0]), (b1, labels[1]))):
            chosen = (self.update_index == i) or btn.collidepoint(mouse)
            if i == 0:
                base = (30, 62, 46) if chosen else (24, 40, 34)
                edge = (120, 226, 156) if chosen else (62, 104, 82)
                fg = (208, 255, 218) if chosen else (150, 206, 170)
            else:
                base = (34, 40, 46) if chosen else (26, 31, 36)
                edge = (128, 150, 166) if chosen else (58, 68, 78)
                fg = (222, 232, 240) if chosen else (150, 160, 170)
            pygame.draw.rect(surface, base, btn, border_radius=7)
            pygame.draw.rect(surface, edge, btn, 1, border_radius=7)
            img = get_font(18).render(label, True, fg)
            surface.blit(img, img.get_rect(center=btn.center))

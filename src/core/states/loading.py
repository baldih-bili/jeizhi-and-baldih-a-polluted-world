"""联机开局加载场景（第三阶段）。

流程：
    ROOM --房主按开始 / 收到 START--> LOADING（本端加载地图）
        --> 上报 Ready_To_Play --> 房主收齐下发 COUNTDOWN
        --> 8 秒倒计时 --> PLAYING

注意：这里**不阻塞**主循环。加载动作只在 `_do_load()` 里同步做一次
（几十毫秒，前面已经有 0.5 秒的进场动画垫着），倒计时由各端本地 dt 推进，
房主与客户端走完全相同的渲染路径，只是文案不同。
"""

import math

import pygame

from src.core.game_state import GameState, State
from src.ui.fonts import get_font

STAGE_WAIT = "wait"          # 进场动画（假进度走到 70%）
STAGE_LOADING = "loading"    # 真正加载地图
STAGE_READY = "ready"        # 已上报，等房主倒计时
STAGE_CANCELLED = "cancelled"
STAGE_ENTER = "enter"        # 倒计时结束，切进游戏


class LoadingState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(30)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.font_huge = get_font(96)

        self.stage = STAGE_WAIT
        self.wait_t = 0.0
        self.progress = 0.0
        self.fade = 0.0
        self.cancel_t = 0.0
        self.enter_t = 0.0
        self.mid_join = False
        self.mid_info = {}

    # ---------------------------------------------------------- 生命周期
    def on_enter(self, prev_state=None):
        self.stage = STAGE_WAIT
        self.wait_t = 0.0
        self.progress = 0.0
        self.fade = 0.0
        self.cancel_t = 0.0
        self.enter_t = 0.0
        # 中途加入：不加载集结区、不等倒计时，直接进房主当前所在的地图
        cli = self.game.lan.client
        self.mid_join = bool(cli is not None and cli.mid_join)
        self.mid_info = dict(cli.mid_join) if self.mid_join else {}

    def on_exit(self, next_state=None):
        pass

    # ---------------------------------------------------------- 更新
    def update(self, dt):
        g = self.game
        self.fade = min(1.0, self.fade + dt * 3.2)

        if self.stage == STAGE_WAIT:
            self.wait_t += dt
            self.progress = min(0.7, self.wait_t / 0.55 * 0.7)
            if self.wait_t >= 0.55:
                self._do_load()
            return

        if self.stage == STAGE_LOADING:
            return

        if self.stage == STAGE_READY:
            if self.mid_join:
                # 中途加入没有倒计时：加载完就进图
                self.stage = STAGE_ENTER
                self.enter_t = 0.25
                return
            mv = g.lan.match_view()
            phase = mv.get("phase")
            if phase == "started":
                self.stage = STAGE_ENTER
                self.enter_t = 0.0
            elif phase == "cancelled":
                self.stage = STAGE_CANCELLED
                self.cancel_t = 0.0
            elif phase not in ("loading", "countdown"):
                # 连接断了 / 房主解散：退回房间，不留在加载页
                self.stage = STAGE_CANCELLED
                self.cancel_t = 0.0
                g.lan.last_error = g.lan.last_error or "与房主的连接已断开"
            return

        if self.stage == STAGE_ENTER:
            self.enter_t += dt
            if self.enter_t >= 0.35:
                # 进图的同时切换到「对局同步」阶段：分编号、建远端玩家、开始收快照
                g.lan.enter_match(mid=self.mid_join)
                # 常规开局先播开场演出；中途加入直接落地（没理由让新人再看一遍）
                if g.lan.intro_pending and not self.mid_join:
                    # 按房主的开演时刻对齐：加载慢的一端跳到中段，太晚就跳过
                    vid = g.lan.video_intro_planned()
                    if vid:
                        # 视频从第 0 秒起播（音轨与画面对齐优先，几帧差可接受），
                        # 房主按 Enter 会统一把所有人拉进对局
                        g.start_video_intro(vid)
                    else:
                        g.start_intro(start_at=g.lan.intro_age())
                else:
                    g.machine.change(GameState.PLAYING)
                pending = getattr(g, "_pending_toast", None)
                if pending:
                    g.toast(*pending)
                    g._pending_toast = None
            return

        if self.stage == STAGE_CANCELLED:
            self.cancel_t += dt
            if self.cancel_t >= 2.6:
                if g.machine.states.get(GameState.ROOM) is not None:
                    g.machine.change(GameState.ROOM)
                else:
                    g.machine.change(GameState.MENU)
            return

    def _do_load(self):
        """同步加载地图：常规开局是**集结区**，中途加入则是房主当前所在区域。"""
        g = self.game
        self.stage = STAGE_LOADING
        self.progress = 0.88
        try:
            if self.mid_join:
                info = self.mid_info or {}
                g.join_match_in_progress(
                    str(info.get("reg") or "pipe_entrance"),
                    info.get("x"), info.get("y"),
                    phase=str(info.get("phase") or "run"))
            else:
                g.start_new_game(tutorial=False, switch_state=False,
                                 warmup_region=g.lan.warmup_region)
        except Exception as e:                     # 加载失败不能把玩家卡死在这
            print(f"[LAN] 加载地图失败: {e}")
            self.stage = STAGE_CANCELLED
            self.cancel_t = 0.0
            g.lan.last_error = f"加载地图失败：{e}"
            return
        self.progress = 1.0
        if not self.mid_join:
            g.lan.report_loaded()
        self.stage = STAGE_READY

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        surface.fill((7, 10, 14))
        self._draw_scanlines(surface)

        cx = g.sw // 2
        base_y = int(g.sh * 0.26)

        title = self.font_title.render("正在进入  RBMK-4号机组", True, (198, 222, 236))
        surface.blit(title, title.get_rect(center=(cx, base_y)))

        sub_txt = ("中途加入 · 正在进入房主所在的区域" if self.mid_join
                   else "集结区 · 联机对局")
        sub = self.font_small.render(sub_txt, True, (108, 126, 140))
        surface.blit(sub, sub.get_rect(center=(cx, base_y + 36)))

        if self.stage == STAGE_CANCELLED:
            self._draw_cancelled(surface, cx, base_y)
            return

        if self.stage in (STAGE_READY, STAGE_ENTER) and g.lan.match_view().get("phase") == "countdown":
            self._draw_countdown(surface, cx, base_y, g.lan.match_view())
            return

        self._draw_progress(surface, cx, base_y)

    def _draw_progress(self, surface, cx, base_y):
        g = self.game
        bar = pygame.Rect(0, 0, min(560, int(g.sw * 0.5)), 10)
        bar.center = (cx, int(g.sh * 0.52))
        pygame.draw.rect(surface, (26, 32, 40), bar, border_radius=5)
        fill = bar.copy()
        fill.width = max(2, int(bar.width * self.progress))
        pygame.draw.rect(surface, (108, 206, 236), fill, border_radius=5)
        # 进度条上的一道流光
        if 0.05 < self.progress < 0.99:
            sx = bar.x + fill.width - 18
            pygame.draw.rect(surface, (196, 240, 255),
                             pygame.Rect(sx, bar.y, 18, bar.height), border_radius=5)

        # 进度条上方的阶段文字（让人知道在等什么，而不是干看一根条）
        stage_txt = {
            STAGE_WAIT: "正在接入设施…",
            STAGE_LOADING: "生成地图与敌人…",
            STAGE_READY: "等待同步开局状态…",
        }.get(self.stage, "")
        if stage_txt:
            line = self.font.render(stage_txt, True, (150, 176, 196))
            surface.blit(line, line.get_rect(center=(cx, bar.y - 28)))

        pct = self.font_small.render(f"{int(self.progress * 100)}%", True, (146, 166, 182))
        surface.blit(pct, pct.get_rect(center=(cx, bar.bottom + 20)))

        room = g.lan.room_view().get("room") or "房间"
        n = len(g.lan.room_view().get("players", []))
        info = self.font_small.render(f"房间：{room}  ·  {n} 人", True, (96, 112, 126))
        surface.blit(info, info.get_rect(center=(cx, bar.bottom + 46)))

        mv = g.lan.match_view()
        if self.stage == STAGE_READY:
            if mv.get("phase") == "loading":
                if g.lan.host is not None:
                    txt = (f"已加载 {mv.get('loaded', 0)} / {mv.get('need', 1)} 人"
                           "  ·  等待全员就绪…")
                else:
                    txt = "已加载完成 · 等待其他玩家…"
            else:
                txt = "正在同步开局…"
            line = self.font.render(txt, True, (150, 200, 168))
            surface.blit(line, line.get_rect(center=(cx, bar.bottom + 78)))

        tip = self.font_small.render("地图与敌人由本机程序化生成，两端种子一致", True, (76, 90, 102))
        surface.blit(tip, tip.get_rect(center=(cx, g.sh - 34)))

    def _draw_countdown(self, surface, cx, base_y, mv):
        g = self.game
        secs = float(mv.get("seconds", 0.0))
        n = max(1, int(math.ceil(secs)))
        frac = secs - math.floor(secs)          # 1 → 0 的脉冲

        # 外圈进度环
        radius = 98
        ring = pygame.Rect(0, 0, radius * 2, radius * 2)
        ring.center = (cx, int(g.sh * 0.56))
        pygame.draw.circle(surface, (24, 30, 38), ring.center, radius, 6)
        total = max(0.001, float(mv.get("total", 8.0)))
        sweep = min(1.0, secs / total)
        if sweep > 0:
            steps = max(3, int(96 * sweep))
            pts = []
            for i in range(steps + 1):
                a = -math.pi / 2 + math.tau * sweep * (i / steps)
                pts.append((ring.centerx + math.cos(a) * radius,
                            ring.centery + math.sin(a) * radius))
            if len(pts) > 1:
                pygame.draw.lines(surface, (108, 206, 236), False, pts, 6)

        pop = 1.0 + 0.14 * max(0.0, frac - 0.72)
        num = self.font_huge.render(str(n), True, (236, 246, 252))
        if pop > 1.001:
            w = int(num.get_width() * pop)
            h = int(num.get_height() * pop)
            num = pygame.transform.smoothscale(num, (w, h))
        surface.blit(num, num.get_rect(center=ring.center))

        label = self.font.render("联机集结 · 准备阶段即将开始", True, (170, 196, 214))
        surface.blit(label, label.get_rect(center=(cx, ring.bottom + 34)))

        people = self.font_small.render(
            f"{mv.get('need', 1)} 名玩家已就绪", True, (126, 146, 162))
        surface.blit(people, people.get_rect(center=(cx, ring.bottom + 62)))

    def _draw_cancelled(self, surface, cx, base_y):
        g = self.game
        mv = g.lan.match_view()
        reason = mv.get("reason") or g.lan.last_error or "开局已取消"
        head = self.font.render("开局已取消", True, (238, 128, 108))
        surface.blit(head, head.get_rect(center=(cx, base_y + 96)))
        line = self.font_small.render(reason, True, (176, 176, 176))
        surface.blit(line, line.get_rect(center=(cx, base_y + 126)))
        left = max(0.0, 2.6 - self.cancel_t)
        tip = self.font_small.render(f"{left:.0f} 秒后返回房间", True, (110, 122, 134))
        surface.blit(tip, tip.get_rect(center=(cx, base_y + 156)))

    def _draw_scanlines(self, surface):
        w, h = surface.get_size()
        line = pygame.Surface((w, 1), pygame.SRCALPHA)
        line.fill((255, 255, 255, 7))
        for y in range(0, h, 3):
            surface.blit(line, (0, y))

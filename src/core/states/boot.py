"""启动自检 / 资源下载界面（v7.20）。

游戏启动**第一屏就是这里**，全屏铺满，玩家只有一个选择：等（或者跳过下载）：

1. `check` —— 检查程序更新 → 校验本地视频资源完整性（大小 + sha256）；
2. `download` —— 本地缺素材（或上次下到一半）时进入：全屏下载界面，
   进度条在下方，上方左百分比、右「速度 + 当前/总大小」，中间文件名；
   界面数据每 0.01 秒刷新一次，背景轮播游戏截图，不让人对着黑屏干等；
   只剩一个「跳过」按钮，点了要二次确认（并说清后果）。
3. `report` —— 检查完成 / 网络异常先给一句提示，再进主菜单。

约束（需求原文）：
- 全程**不可退出**（Esc / 关窗口 / Alt+F4 都被这里吃掉），也不接受其它操作；
- 跳过之后**不留坑**：`.part` 保留，下次启动的完整性校验自动断点续传；
- 时间轴全部走真实 `dt`，网络卡住不会冻住画面。

素材缺失时游戏本身仍可玩（演出自动回退），所以「跳过」是合法的淡出路径，
但必须让玩家知道后果 —— 这就是二次确认要写清楚的事。
"""

import math
import os

import pygame

from src.core.game_state import GameState, State
from src.ui.fonts import get_font

STAGE_CHECK = "check"
STAGE_DOWNLOAD = "download"
STAGE_REPORT = "report"

UI_REFRESH = 0.01          # 界面数据刷新间隔（需求：0.01 秒）
SLIDE_EVERY = 4.6          # 背景换图间隔
SLIDE_FADE = 0.9           # 交叉淡入时长
CHECK_TIMEOUT = 12.0       # 更新检查最长等待（网络挂死也要能进主菜单）
REPORT_HOLD = 2.4          # 提示停留时长（按任意键可提前）

_SLIDES = []               # 类级缓存：整局只解码一次
_SLIDES_KEY = None


def _load_slides(size):
    """载入 `assets/ui/screens/*.jpg` 并缩放到覆盖窗口尺寸。"""
    global _SLIDES, _SLIDES_KEY
    key = (size[0], size[1])
    if _SLIDES_KEY == key and _SLIDES:
        return _SLIDES
    from src.core.paths import assets_dir
    d = os.path.join(assets_dir(), "ui", "screens")
    out = []
    try:
        names = sorted(n for n in os.listdir(d) if n.lower().endswith(".jpg"))
    except OSError:
        names = []
    for name in names:
        try:
            img = pygame.image.load(os.path.join(d, name)).convert()
        except pygame.error:
            continue
        out.append(_cover(img, size))
    _SLIDES = out
    _SLIDES_KEY = key
    return out


def _cover(img, size):
    """等比缩放并裁切，铺满整个窗口（不留黑边）。"""
    sw, sh = size
    iw, ih = img.get_size()
    if iw <= 0 or ih <= 0:
        return img
    k = max(sw / iw, sh / ih)
    w, h = max(1, int(iw * k + 0.5)), max(1, int(ih * k + 0.5))
    scaled = pygame.transform.smoothscale(img, (w, h))
    out = pygame.Surface((sw, sh)).convert()
    out.blit(scaled, ((sw - w) // 2, (sh - h) // 2))
    return out


class BootState(State):
    update_world = False
    block_quit = True          # GameManager 看到这个标记会把 QUIT 吃掉

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(30)
        self.font = get_font(17)
        self.font_small = get_font(13)
        self.font_tiny = get_font(11)
        self.font_pct = get_font(26)

        self.stage = STAGE_CHECK
        self.steps = []              # [(名字, 状态)] 状态：wait / run / ok / warn / fail
        self.msg = ""                # 顶部一句话
        self.report_lines = []
        self.report_t = 0.0
        self.time = 0.0
        self._ui_t = 0.0
        self.ui = {}                 # 0.01 秒刷新一次的界面快照
        self._t0 = 0.0
        self._upd_started = False
        self._vid_started = False
        self._upd_result = ""
        self._vid_tried = False
        self._skip_rect = None
        self.confirm_skip = False
        self._btn_yes = None
        self._btn_no = None
        self.dl_prompt = False       # 「加速下载器已就绪，重启启用？」
        self._btn_restart = None
        self._btn_later = None
        self._dl_asked = False
        self._slide_i = 0
        self._slide_t = 0.0
        self._flip = None            # 交叉淡入用：上一张
        self._flip_a = 0.0
        self._hover = None

    # ------------------------------------------------------------ 生命周期
    def on_enter(self, prev_state=None):
        g = self.game
        self.stage = STAGE_CHECK
        self.time = 0.0
        self._ui_t = 0.0
        self.report_t = 0.0
        self.msg = "正在检查运行环境…"
        self.confirm_skip = False
        self.dl_prompt = False
        self._dl_asked = False
        # 上次「重启以启用 aria2」这次真的要生效：消费标记，把引擎交给下载器
        try:
            eng = g.downloader.take_marker()
            if eng is not None:
                g.video_assets.set_engine(eng)
                g.video_assets.downloader = "aria2"
                self.msg = "已启用加速下载器（aria2）"
        except Exception:                          # noqa: BLE001
            pass
        self.steps = [
            ["检查程序更新", "run"],
            ["校验本地资源完整性", "wait"],
        ]
        self._upd_started = False
        self._vid_started = False
        self._upd_result = ""
        self._vid_tried = False
        self._t0 = 0.0
        self._slides = _load_slides((g.sw, g.sh))
        self._slide_i = 0
        self._slide_t = 0.0
        self._flip = None
        self._flip_a = 0.0
        # 启动这一次就别再让主菜单重复查一遍
        try:
            g.updater._start_checked = True
        except Exception:
            pass

    # ------------------------------------------------------------ 更新
    def update(self, dt):
        g = self.game
        self.time += dt
        self._t0 += dt
        if self.stage == STAGE_CHECK:
            self._update_check(dt)
        elif self.stage == STAGE_DOWNLOAD:
            self._update_download(dt)
        elif self.stage == STAGE_REPORT:
            self.report_t += dt
            if self.report_t >= REPORT_HOLD and not self.confirm_skip:
                self._to_menu()

        # 背景轮播（与数据刷新无关，按真实时间推进）
        self._slide_t += dt
        if self._slide_t >= SLIDE_EVERY:
            self._slide_t = 0.0
            if len(self._slides) > 1:
                self._flip = self._slides[self._slide_i]
                self._slide_i = (self._slide_i + 1) % len(self._slides)
                self._flip_a = 1.0
        if self._flip_a > 0:
            self._flip_a = max(0.0, self._flip_a - dt / SLIDE_FADE)

        # 数据 0.01 秒刷一次（攒够再取，避免每帧都读线程变量）
        self._ui_t += dt
        if self._ui_t >= UI_REFRESH:
            self._ui_t = 0.0
            self._snapshot()

    def _snapshot(self):
        va = self.game.video_assets
        self.ui = {
            "progress": va.progress,
            "done": va.done,
            "total": va.total,
            "current": va.current or "",
            "speed": va.speed_text(),
            "size": va.size_text(),
            "file_progress": va.file_progress,
            "file_size": va.file_size_text(),
            "files_left": va.files_left,
            "state": va.state,
            "detail": va.detail or "",
            "file_index": va.file_index,
            "file_count": va.file_count,
        }

    # ---- 检查阶段 -------------------------------------------------
    def _update_check(self, dt):
        g = self.game
        up = g.updater
        va = g.video_assets

        # 1) 程序更新
        if not self._upd_started:
            self._upd_started = True
            self.steps[0][1] = "run"
            self.msg = "检查程序更新…"
            self._upd_result = ""
            try:
                if not up.enabled or not up.manifest_url:
                    self.steps[0][1] = "ok"
                    self._upd_result = "自动更新未启用"
                else:
                    up.check_async()
            except Exception as e:                   # noqa: BLE001
                self.steps[0][1] = "warn"
                self._upd_result = f"检查失败：{type(e).__name__}"
        elif self.steps[0][1] == "run":
            if not up.busy:
                from src.core.updater import S_AVAILABLE, S_READY, S_LATEST
                if up.state in (S_AVAILABLE, S_READY):
                    ver = getattr(up.info, "version", "")
                    self.steps[0][1] = "ok"
                    self._upd_result = f"发现新版本 v{ver}（可在主菜单更新）"
                elif up.state == S_LATEST:
                    self.steps[0][1] = "ok"
                    self._upd_result = "已是最新版本"
                elif up.state == "error":
                    self.steps[0][1] = "warn"
                    self._upd_result = "检查失败（网络异常，稍后可在设置里重试）"
                else:
                    self.steps[0][1] = "ok"
                    self._upd_result = up.status_text()
            elif self._t0 > CHECK_TIMEOUT:
                self.steps[0][1] = "warn"
                self._upd_result = "检查超时（网络异常）"

        # 2) 资源完整性
        if self.steps[0][1] != "run" and not self._vid_started:
            self._vid_started = True
            self.steps[1][1] = "run"
            self.msg = "校验本地资源完整性…"
            try:
                if not va.enabled or not va.files or not va.base:
                    self.steps[1][1] = "ok"
                    self._vid_tried = True
                    self.msg = "无需下载资源"
                else:
                    va.start(verify=True)
                    # 要下载才值得先把 aria2 取回来（5.6MB，单连接 ~3 秒）
                    try:
                        if va.missing():
                            g.downloader.ensure_async()
                    except Exception:            # noqa: BLE001
                        pass
            except Exception:                    # noqa: BLE001
                self.steps[1][1] = "warn"
                self._vid_tried = True
        elif self._vid_started and not self._vid_tried:
            from src.core.video_assets import (STATE_DOWNLOAD, STATE_ERROR,
                                               STATE_READY, STATE_IDLE)
            if va.state == STATE_DOWNLOAD:
                # 校验完发现要补东西 → 直接进下载界面（同一个后台线程接着跑）
                self.stage = STAGE_DOWNLOAD
                self.msg = "正在下载缺失资源…"
                self.steps[1][1] = "warn"
                self._snapshot()
                return
            if va.state in (STATE_READY, STATE_IDLE, STATE_ERROR):
                self._vid_tried = True
                if va.state == STATE_READY:
                    self.steps[1][1] = "ok"
                elif va.state == STATE_ERROR:
                    self.steps[1][1] = "warn"
                    self.msg = "资源校验失败（网络异常，已跳过下载）"
                else:
                    self.steps[1][1] = "ok"

        # 3) 收尾：两步都定位了 → 提示 → 主菜单
        if self._vid_tried and self.steps[0][1] != "run":
            self._finish_check()

    def _finish_check(self):
        g = self.game
        va = g.video_assets
        lines = []
        for name, st in self.steps:
            kind = st if st in ("ok", "warn", "fail") else "note"
            lines.append((kind, name, self._step_note(name)))
        if va.state == "error" and va.error:
            lines.append(("warn", "资源下载", f"网络异常：{va.error[:42]}"))
        self.report_lines = lines
        self.msg = ("检查完成 · 即将进入主菜单" if not any(
            st in ("warn", "fail") for _, st in self.steps)
            else "检查完成（有项目未能完成）· 即将进入主菜单")
        self.stage = STAGE_REPORT
        self.report_t = 0.0

    def _step_note(self, name):
        if name == self.steps[0][0]:
            return self._upd_result
        va = self.game.video_assets
        if va.state == "ready":
            return "资源完整"
        if va.state == "error":
            return f"失败：{va.error[:40]}"
        return "已跳过"

    # ---- 下载阶段 -------------------------------------------------
    def _update_download(self, dt):
        g = self.game
        va = g.video_assets
        from src.core.video_assets import STATE_ERROR, STATE_READY
        if self.confirm_skip:
            return
        self._maybe_prompt_restart()
        if va.state == STATE_READY:
            self._finish_download(ok=True)
        elif va.state == STATE_ERROR:
            self.report_lines = [("warn", "资源下载", f"网络异常：{va.error[:46]}"),
                                 ("note", "断点续传", "下次启动会自动从断点继续")]
            self.msg = "下载中断（网络异常）· 即将进入主菜单"
            self.stage = STAGE_REPORT
            self.report_t = 0.0
        elif va.skipped:
            self._finish_download(ok=False)

    def _maybe_prompt_restart(self):
        """加速下载器就绪、素材却还在下 → 问一句要不要重启切换。

        只在「剩得还多」时才问：快下完了再重启纯属折腾玩家。
        """
        g = self.game
        va = g.video_assets
        if self._dl_asked or self.dl_prompt:
            return
        try:
            if not g.downloader.ready:
                return
        except Exception:                          # noqa: BLE001
            return
        from src.core.video_assets import STATE_DOWNLOAD
        if va.state != STATE_DOWNLOAD or va.progress >= 0.85:
            return
        self.dl_prompt = True
        self.msg = "加速下载器已就绪 · 重启后由它继续下载（更快）"

    def _finish_download(self, ok):
        va = self.game.video_assets
        if ok:
            self.report_lines = [("ok", "资源下载", "全部完成")]
            self.msg = "资源已就绪 · 即将进入主菜单"
        else:
            self.report_lines = [("warn", "资源下载", "已跳过（联机剧情可能缺失）"),
                                 ("note", "断点续传", "下次启动会从断点继续")]
            self.msg = "已跳过资源下载 · 即将进入主菜单"
        self.stage = STAGE_REPORT
        self.report_t = 0.0

    def _to_menu(self):
        self.game.machine.change(GameState.MENU)

    # ------------------------------------------------------------ 事件
    def handle_event(self, event):
        if event.type == pygame.QUIT:
            return True                 # 需求：检查期间不可退出
        if event.type == pygame.MOUSEMOTION:
            self._hover = None
            for rect, kind in ((self._skip_rect, "skip"), (self._btn_yes, "yes"),
                               (self._btn_no, "no"), (self._btn_restart, "restart"),
                               (self._btn_later, "later")):
                if rect is not None and rect.collidepoint(event.pos):
                    self._hover = kind
                    break
            return True
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            pos = event.pos
            if self.confirm_skip:
                if self._btn_yes is not None and self._btn_yes.collidepoint(pos):
                    self._do_skip()
                elif self._btn_no is not None and self._btn_no.collidepoint(pos):
                    self.confirm_skip = False
                return True
            if self.dl_prompt:
                if self._btn_restart is not None and self._btn_restart.collidepoint(pos):
                    self._do_relaunch()
                elif self._btn_later is not None and self._btn_later.collidepoint(pos):
                    self._defer_relaunch()
                return True
            if self.stage == STAGE_DOWNLOAD and self._skip_rect is not None \
                    and self._skip_rect.collidepoint(pos):
                self.confirm_skip = True
                try:
                    self.game.audio.play("ui_cancel")
                except Exception:
                    pass
            return True
        if event.type != pygame.KEYDOWN:
            return True
        if self.confirm_skip:
            if event.key == pygame.K_ESCAPE:
                self.confirm_skip = False
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self._do_skip()
            elif event.key == pygame.K_s and self.stage == STAGE_DOWNLOAD:
                self.confirm_skip = True
            return True
        if self.dl_prompt:
            if event.key == pygame.K_r:
                self._do_relaunch()
            elif event.key == pygame.K_ESCAPE:
                self._defer_relaunch()
            return True
        if self.stage == STAGE_DOWNLOAD and event.key == pygame.K_s:
            self.confirm_skip = True
            return True
        if self.stage == STAGE_REPORT and event.key in (
                pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE, pygame.K_ESCAPE):
            self._to_menu()
            return True
        return True                     # 其余按键一律吞掉（不允许其它操作）

    def _do_skip(self):
        self.confirm_skip = False
        self.game.video_assets.skip()
        self._finish_download(ok=False)

    def _do_relaunch(self):
        """确认重启：请求 → 记标记 → 清理 → 拉新进程 → 本进程退出。

        `relaunch()` 正常情况下不会返回（`os._exit`）；真失败了就当没点过，
        继续用内置下载器把活干完，玩家不会看到失败。
        """
        self.dl_prompt = False
        try:
            self.game.audio.play("ui_confirm")
        except Exception:                          # noqa: BLE001
            pass
        self.game.video_assets.skip()              # 停掉当前下载，把残片留给新进程
        if not self.game.downloader.relaunch("aria2"):
            self._dl_asked = True                  # 起不来：继续用内置的接着下
            va = self.game.video_assets
            va.skipped = False
            va.start(verify=False)

    def _defer_relaunch(self):
        self.dl_prompt = False
        self._dl_asked = True
        self.msg = "继续用内置下载器下载"

    # ------------------------------------------------------------ 绘制
    def draw(self, surface):
        g = self.game
        self._draw_backdrop(surface)
        self._skip_rect = None
        self._btn_yes = None
        self._btn_no = None
        self._btn_restart = None
        self._btn_later = None
        cx = g.sw // 2

        # 标题
        title = self.font_title.render(
            {"check": "资源检查", "download": "资源下载", "report": "准备就绪"}[self.stage],
            True, (226, 238, 246))
        surface.blit(title, (92, 62))
        sub = self.font_small.render(
            "RBMK-4号机组 · 设施接入协议 v" + _ver(), True, (140, 162, 178))
        surface.blit(sub, (94, 104))

        if self.stage == STAGE_CHECK:
            self._draw_steps(surface, cx)
        elif self.stage == STAGE_DOWNLOAD:
            self._draw_download(surface, cx)
        else:
            self._draw_report(surface, cx)

        if self.stage != STAGE_REPORT:
            self._draw_progress_bar(surface)
        if self.confirm_skip:
            self._draw_confirm(surface)
        elif self.dl_prompt:
            self._draw_dl_prompt(surface)

    def _draw_backdrop(self, surface):
        g = self.game
        surface.fill((8, 11, 15))
        if self._slides:
            i = min(self._slide_i, len(self._slides) - 1)
            surface.blit(self._slides[i], (0, 0))
            if self._flip is not None and self._flip_a > 0:
                layer = self._flip.copy()
                layer.fill((int(255 * (1 - self._flip_a)),) * 3,
                           special_flags=pygame.BLEND_RGB_MULT)
                surface.blit(layer, (0, 0))
        # 压暗 + 上下渐变，保证文字永远可读（截图本身很亮）
        veil = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        veil.fill((6, 9, 13, 188))
        surface.blit(veil, (0, 0))
        grad = pygame.Surface((g.sw, int(g.sh * 0.42)), pygame.SRCALPHA)
        for y in range(grad.get_height()):
            a = int(210 * (1.0 - y / grad.get_height()) ** 1.6)
            pygame.draw.line(grad, (5, 8, 11, a), (0, y), (g.sw, y))
        surface.blit(grad, (0, g.sh - grad.get_height()))
        # 底部 UI 区再垫一层实底：进度条 / 跳过按钮要压在截图里最花的那一块上。
        # 做成上浅下深的渐变，屏幕最下沿的 HUD 色块沉下去，别跟状态文字抢注意力。
        band = pygame.Surface((g.sw, 200), pygame.SRCALPHA)
        for i in range(200):
            a = int(132 + 88 * (i / 199.0))
            pygame.draw.line(band, (5, 8, 11, a), (0, i), (g.sw, i))
        surface.blit(band, (0, g.sh - 200))

    # ---- 检查：步骤清单 -------------------------------------------
    def _draw_mark(self, surface, cx, cy, kind, col):
        """状态标记一律**画**出来，不用字符。

        字体缺 `✓`（U+2713）、`×` 这类符号的字形，直接 render 出来是豆腐块。
        """
        if kind == "ok":
            pygame.draw.lines(surface, col, False,
                              [(cx - 5, cy), (cx - 1, cy + 4), (cx + 6, cy - 5)], 2)
        elif kind == "fail":
            pygame.draw.line(surface, col, (cx - 5, cy - 5), (cx + 5, cy + 5), 2)
            pygame.draw.line(surface, col, (cx + 5, cy - 5), (cx - 5, cy + 5), 2)
        elif kind == "warn":
            pygame.draw.line(surface, col, (cx, cy - 6), (cx, cy + 1), 2)
            pygame.draw.circle(surface, col, (cx, cy + 5), 1)
        elif kind == "run":
            for dx in (-5, 0, 5):
                pygame.draw.circle(surface, col, (cx + dx, cy), 1)
        else:                                   # note / wait：一个小圆点
            pygame.draw.circle(surface, col, (cx, cy), 2)

    def _draw_steps(self, surface, cx):
        g = self.game
        top = int(g.sh * 0.30)
        x = cx - 300
        for i, (name, st) in enumerate(self.steps):
            y = top + i * 64
            col = {"ok": (132, 226, 160), "warn": (240, 196, 112),
                   "fail": (240, 120, 108), "run": (150, 208, 244)}.get(
                       st, (120, 136, 150))
            pygame.draw.circle(surface, (16, 22, 28), (x + 12, y + 10), 11)
            pygame.draw.circle(surface, col, (x + 12, y + 10), 11, 1)
            self._draw_mark(surface, x + 12, y + 10,
                            st if st in ("ok", "warn", "fail", "run") else "note", col)
            surface.blit(self.font.render(name, True, (218, 228, 236)), (x + 36, y))
            note = self._step_note(name)
            if note:
                surface.blit(self.font_small.render(note, True, (146, 160, 172)),
                             (x + 36, y + 24))
        tip = self.font_small.render(
            "检查期间无法退出或进行其它操作 · 完成后自动进入主菜单",
            True, (128, 144, 158))
        surface.blit(tip, tip.get_rect(center=(cx, int(g.sh * 0.72))))

    # ---- 下载：进度条 + 跳过 --------------------------------------
    def _draw_download(self, surface, cx):
        g = self.game
        ui = self.ui
        y0 = int(g.sh * 0.55)

        # 文件名（中间区域第一行）
        name = ui.get("current") or "准备中…"
        idx, cnt = ui.get("file_index", 0), ui.get("file_count", 0)
        if cnt:
            label = f"{name}   （{min(idx + 1, cnt)}/{cnt}）"
        else:
            label = name
        img = self.font.render(label, True, (226, 238, 246))
        surface.blit(img, img.get_rect(center=(cx, y0)))

        # 第二行：本文件百分比 + 已下载/需下载
        fp = float(ui.get("file_progress", 0.0))
        line = f"本文件 {int(fp * 100)}%   ·   {ui.get('file_size', '-')}"
        t = self.font.render(line, True, (196, 214, 228))
        surface.blit(t, t.get_rect(center=(cx, y0 + 34)))

        # 第三行：还剩几个文件
        left = int(ui.get("files_left", 0))
        if left > 0:
            more = f"剩余 {left} 个文件待下载"
        else:
            more = "当前文件下载完成后即全部就绪"
        m = self.font_small.render(more, True, (138, 156, 172))
        surface.blit(m, m.get_rect(center=(cx, y0 + 62)))

        # 第四行：下载器状态（有没有拿到 aria2、要不要重启）
        dl = self._downloader_text()
        if dl:
            d = self.font_tiny.render(dl, True, (124, 158, 148))
            surface.blit(d, d.get_rect(center=(cx, y0 + 88)))

        # 跳过按钮（唯一的可操作项）
        rect = pygame.Rect(g.sw - 190, g.sh - 74, 118, 34)
        hov = self._hover == "skip"
        pygame.draw.rect(surface, (70, 56, 52) if hov else (44, 38, 36),
                         rect, border_radius=6)
        pygame.draw.rect(surface, (238, 178, 150) if hov else (128, 104, 96),
                         rect, 1, border_radius=6)
        t = self.font.render("跳过下载", True, (246, 214, 200))
        surface.blit(t, t.get_rect(center=rect.center))
        self._skip_rect = rect
        h = self.font_tiny.render("S 键同效", True, (132, 120, 116))
        surface.blit(h, h.get_rect(center=(rect.centerx, rect.bottom + 12)))

        # 断点续传提示：排在跳过按钮左边，别再挤在左下角压着状态文字
        if ui.get("done", 0) > 0:
            r = self.font_tiny.render(
                "已下载部分保留在本地，下次启动自动续传", True, (124, 142, 158))
            surface.blit(r, (rect.left - 16 - r.get_width(), rect.centery - 6))

    # ---- 加速下载器：状态行 + 重启确认 ----------------------------
    def _downloader_text(self):
        g = self.game
        try:
            d = g.downloader
            va = g.video_assets
        except Exception:                          # noqa: BLE001
            return ""
        if getattr(va, "downloader", "builtin") == "aria2" and d.ready:
            return "加速下载器：aria2 已启用"
        if d.state == "download":
            return f"加速下载器：获取中 {int(d.progress * 100)}%（不影响当前下载）"
        if d.ready:
            return "加速下载器：已就绪 · 重启后启用"
        return ""

    def _draw_dl_prompt(self, surface):
        """「重启以启用 aria2」确认框：把「为什么要重启」说清楚。"""
        g = self.game
        layer = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        layer.fill((4, 6, 9, 200))
        surface.blit(layer, (0, 0))
        pw, ph = min(640, g.sw - 120), 252
        px, py = (g.sw - pw) // 2, (g.sh - ph) // 2
        pygame.draw.rect(surface, (18, 24, 30), (px, py, pw, ph))
        pygame.draw.rect(surface, (110, 176, 152), (px, py, pw, ph), 2)

        surface.blit(self.font_title.render("加速下载器已就绪", True, (216, 240, 228)),
                     (px + 26, py + 20))
        lines = [
            "aria2 已下载并通过校验。重启一次游戏，由它接着下载剩余资源。",
            "· 重启由游戏自己完成，不换目录、不带参数，联机与更新不受影响；",
            "· 已下载的分片会保留，重启后从断点继续，不会重下；",
            "· 也可以不重启，内置下载器同样是多连接分片，只是稍慢一点。",
        ]
        for i, line in enumerate(lines):
            col = (206, 224, 216) if i == 0 else (162, 180, 190)
            surface.blit(self.font_small.render(line, True, col),
                         (px + 28, py + 74 + i * 26))

        yes = pygame.Rect(px + pw - 320, py + ph - 62, 158, 36)
        no = pygame.Rect(px + pw - 148, py + ph - 62, 124, 36)
        for rect, label, base, kind in (
                (yes, "立即重启", (54, 108, 88), "restart"),
                (no, "稍后再说", (58, 62, 68), "later")):
            hov = self._hover == kind
            col = tuple(min(255, c + 28) for c in base) if hov else base
            pygame.draw.rect(surface, col, rect, border_radius=6)
            pygame.draw.rect(surface, (206, 236, 222) if hov else (86, 104, 96),
                             rect, 1, border_radius=6)
            t = self.font.render(label, True, (246, 250, 246))
            surface.blit(t, t.get_rect(center=rect.center))
        self._btn_restart, self._btn_later = yes, no
        surface.blit(self.font_tiny.render("R 重启 · Esc 稍后", True, (146, 156, 166)),
                     (px + 28, py + ph - 50))

    def _draw_progress_bar(self, surface):
        """进度条：下方一根长条；上方左百分比、右速度与大小，中间文件名在上面。"""
        g = self.game
        ui = self.ui or {}
        p = float(ui.get("progress", 0.0))
        if self.stage == STAGE_CHECK and not self.steps[1][1] == "run":
            p = 0.0
        bar = pygame.Rect(92, g.sh - 128, g.sw - 184, 12)
        pygame.draw.rect(surface, (18, 24, 30), bar, border_radius=6)
        if p > 0:
            fill = bar.copy()
            fill.width = max(3, int(bar.width * min(1.0, p)))
            pygame.draw.rect(surface, (104, 196, 232), fill, border_radius=6)
            # 头部一小段高光，进度条「在动」
            head = pygame.Rect(max(bar.x, fill.right - 22), bar.y, min(22, fill.width), 12)
            pygame.draw.rect(surface, (196, 236, 252), head, border_radius=6)
        pygame.draw.rect(surface, (44, 58, 68), bar, 1, border_radius=6)

        # 左：百分比
        pct = self.font_pct.render(f"{int(p * 100)}%", True, (232, 242, 250))
        surface.blit(pct, (bar.x, bar.y - 40))
        # 右：速度 + 当前/总
        right = f"{ui.get('speed', '0 KB/s')}   ·   {ui.get('size', '-')}"
        r = self.font_small.render(right, True, (168, 190, 206))
        surface.blit(r, (bar.right - r.get_width(), bar.y - 30))
        # 条下方：整体状态
        status = self.font_small.render(self.msg or "", True, (140, 156, 170))
        surface.blit(status, (bar.x, bar.bottom + 12))

    # ---- 完成提示 -------------------------------------------------
    def _draw_report(self, surface, cx):
        g = self.game
        top = int(g.sh * 0.34)
        x = cx - 280
        for i, (kind, name, note) in enumerate(self.report_lines or []):
            y = top + i * 52
            col = {"ok": (132, 226, 160), "warn": (240, 196, 112),
                   "fail": (240, 120, 108)}.get(kind, (150, 170, 186))
            self._draw_mark(surface, x + 8, y + 10, kind, col)
            surface.blit(self.font.render(name, True, col), (x + 26, y))
            if note:
                surface.blit(self.font_small.render(note, True, (150, 164, 178)),
                             (x + 26, y + 24))
        msg = self.font.render(self.msg or "", True, (222, 234, 242))
        surface.blit(msg, msg.get_rect(center=(cx, int(g.sh * 0.66))))
        if self.stage == STAGE_REPORT:
            tip = self.font_small.render("按 Enter 立即进入主菜单", True, (132, 148, 162))
            surface.blit(tip, tip.get_rect(center=(cx, int(g.sh * 0.66) + 30)))

    # ---- 跳过确认 -------------------------------------------------
    def _draw_confirm(self, surface):
        g = self.game
        layer = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        layer.fill((4, 6, 9, 205))
        surface.blit(layer, (0, 0))
        pw, ph = min(660, g.sw - 120), 288
        px, py = (g.sw - pw) // 2, (g.sh - ph) // 2
        pygame.draw.rect(surface, (20, 24, 30), (px, py, pw, ph))
        pygame.draw.rect(surface, (188, 138, 112), (px, py, pw, ph), 2)

        surface.blit(self.font_title.render("确认跳过资源下载？", True, (246, 220, 206)),
                     (px + 26, py + 20))
        lines = [
            "剩余资源将不再下载，游戏仍可正常游玩，但：",
            "· 联机开场的启动动画只能看到程序化回退演出（无视频）；",
            "· PL 护盾破裂过场、部分剧情片段会缺失；",
            "· 已下载的部分会保留，下次启动会从断点自动续传。",
        ]
        for i, line in enumerate(lines):
            col = (208, 214, 220) if i == 0 else (168, 180, 192)
            surface.blit(self.font_small.render(line, True, col),
                         (px + 28, py + 74 + i * 26))

        yes = pygame.Rect(px + pw - 300, py + ph - 62, 124, 36)
        no = pygame.Rect(px + pw - 160, py + ph - 62, 124, 36)
        for rect, label, base, kind in (
                (yes, "确认跳过", (156, 88, 72), "yes"),
                (no, "继续下载", (62, 96, 84), "no")):
            hov = self._hover == kind
            col = tuple(min(255, c + 30) for c in base) if hov else base
            pygame.draw.rect(surface, col, rect, border_radius=6)
            pygame.draw.rect(surface, (238, 208, 196) if hov else (94, 78, 72),
                             rect, 1, border_radius=6)
            t = self.font.render(label, True, (250, 244, 240))
            surface.blit(t, t.get_rect(center=rect.center))
        self._btn_yes, self._btn_no = yes, no
        surface.blit(self.font_tiny.render("Enter 确认 · Esc 返回", True, (146, 154, 166)),
                     (px + 28, py + ph - 50))


def _ver():
    try:
        from src.core.version import VERSION
        return VERSION
    except Exception:
        return "?"

"""视频演出状态（v7.8）：联机开局的启动动画 / 护盾破裂的整段过场。

两条播放入口
------------
- `kind="intro"`：联机房主掷到 50% 时，用它**替代**原来的 INTRO 演出。
  成员不用自己掷骰子 —— 房主在 `PKT_START` 里带 `vid=1`，全队跟着播。
- `kind="shield"`：联机中 PL 护盾归零。房主广播 `EV k="sbrk"`，全员同时起播。

交互
----
- 任何人按 **Esc** 跳过（只影响自己，立刻进游戏）。
- **房主按 Enter**：等于「我开始打了」→ 广播 `EV k="vskip"`，
  所有还没看完的人**立刻关掉视频**进对局（需求原文）。
- 播到片尾自然结束。
- 视频期间世界冻结（`update_world=False`），联机下也不推进 —— 与 INTRO 一致。

优雅降级
--------
视频文件 / ffmpeg 任一缺失 → 直接走回退：intro 走原 INTRO 演出或直接进游戏，
shield 走原来的震动 + 红闪。**绝不会把玩家留在黑屏里。**
"""

import math

import pygame

from src.core.game_state import GameState, State
from src.ui.fonts import get_font


class VideoState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.cfg = {}
        self.vkey = ""
        self.kind = "intro"          # intro / shield
        self.duration = 0.0
        self.fps = 24.0
        self.player = None
        self.t = 0.0
        self.done = False
        self.skipped = False
        self.fallback = False
        self.title = ""
        self._font_title = get_font(20)
        self._font = get_font(14)
        self._font_small = get_font(12)
        self._last_frame = None
        self._frame_t = -1.0
        self._veil = None

    # ---------------------------------------------------------- 进入
    def on_enter(self, prev_state=None):
        g = self.game
        req = getattr(g, "_video_req", None) or {}
        g._video_req = None
        self.cfg = g.config.get("video.json") or {}
        self.vkey = str(req.get("key") or "")
        self.kind = str(req.get("kind") or "intro")
        self.t = float(req.get("start_at") or 0.0)
        self.done = False
        self.skipped = False
        self._last_frame = None
        self._frame_t = -1.0
        meta = ((self.cfg.get("videos") or {}).get(self.vkey) or {})
        self.duration = float(meta.get("duration", 0.0) or 0.0)
        self.fps = float(self.cfg.get("fps", 24.0) or 24.0)
        self.title = str(meta.get("title", meta.get("name", "")))

        # 暂停区域 BGM / 警报，视频自己的音轨说了算
        try:
            g.audio.stop_music(180)
            g.audio.stop_all()
        except Exception:
            pass

        self.player = self._make_player(meta)
        if self.player is None:
            # 没有素材：别把玩家卡在演出里，下一帧立刻按「演完」处理
            g.log.add("SYS", f"视频 {self.vkey or '?'} 不可用（缺文件/缺解码器）→ 跳过")
            self.fallback = True
            self.done = True
            return
        self.fallback = False
        vol = self._volume()
        self.player.play_audio(vol)
        g.log.add("SYS", f"视频演出开始：{self.vkey}（{self.duration:.1f}s）")

    def _make_player(self, meta):
        from src.systems.video_player import VideoPlayer, find_media_dir
        if not self.cfg.get("enabled", True) or not meta:
            return None
        if meta.get("lan_only", True) and not self._is_lan():
            return None
        mdir = find_media_dir()
        path = self._resolve(str(meta.get("file", "")), mdir)
        audio = self._resolve(str(meta.get("audio", "")), mdir)
        size = meta.get("size")
        player = VideoPlayer(
            path, fps=self.fps,
            width=int(self.cfg.get("decode_width", 1280) or 1280),
            prefetch=int(self.cfg.get("prefetch", 6) or 6),
            audio_path=audio, size=size)
        return player if player.open() else None

    def _resolve(self, rel, mdir):
        import os
        if not rel:
            return ""
        if os.path.isabs(rel) and os.path.isfile(rel):
            return rel
        name = os.path.basename(rel)
        cand = os.path.join(mdir, name)
        if os.path.isfile(cand):
            return cand
        return cand                       # 交给 VideoPlayer 报「缺少文件」

    def _is_lan(self):
        lan = getattr(self.game, "lan", None)
        return bool(lan is not None and getattr(lan, "in_game", False))

    def _volume(self):
        try:
            vol = float((self.game.config.get("audio.json") or {}).get(
                "master_volume", 1.0) or 1.0)
        except Exception:
            vol = 1.0
        return max(0.0, min(1.0, vol))

    def on_exit(self, next_state=None):
        self._close()

    def _close(self):
        player, self.player = self.player, None
        if player is not None:
            try:
                player.close()
            except Exception:
                pass

    # ---------------------------------------------------------- 更新
    def update(self, dt):
        # 演出期间世界冻结，但房主的「开始游戏」指令要能收到
        try:
            self.game.lan.pump_video_events()
        except Exception:
            pass
        if self.fallback:
            self.fallback = False
            self._finish()
            return
        if self.done:
            return
        self.t += dt
        if self.duration > 0 and self.t >= self.duration - 0.03:
            self.done = True
            self._finish()
            return
        if self.player is not None and self.player.eof and not self.player.buffered():
            # 解码提前结束（文件比配置短）：以实际流为准
            if self.t > 0.8:
                self.done = True
                self._finish()

    def _finish(self):
        g = self.game
        self._close()
        if self.kind == "intro":
            if self.fallback and g.machine.current_name == GameState.VIDEO:
                # 素材缺失：退回原本的 INTRO 演出，别让开局少一段
                self.fallback = False
                g.start_intro()
                return
            g.finish_intro()               # 内部会切 PLAYING + lan.intro_finished()
            return
        # 护盾破裂：回到对局（如果演出是被别的东西打断，就别抢状态）
        if g.machine.current_name == GameState.VIDEO:
            g.machine.change(GameState.PLAYING)

    # ---------------------------------------------------------- 事件
    def handle_event(self, event):
        g = self.game
        if event.type != pygame.KEYDOWN:
            if event.type == pygame.MOUSEBUTTONDOWN:
                return True                # 演出期间屏蔽点击，避免误触 HUD
            return True
        if event.key in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_KP_ENTER):
            # **只有房主**能结束这段演出（Esc / Enter 同效，且会广播给全队）；
            # 成员按什么都不会跳 —— 剧情进度以房主为准，否则队友还在看、人已经进图了。
            self._skip()
            return True
        return True

    def _skip(self):
        g = self.game
        lan = getattr(g, "lan", None)
        in_game = bool(lan is not None and getattr(lan, "in_game", False))
        is_host = bool(lan is not None and getattr(lan, "host", None) is not None)
        if in_game and not is_host:
            g.toast("视频由房主控制，等待房主开始对局", 1.8)
            try:
                g.audio.play("ui_cancel")
            except Exception:
                pass
            return
        if is_host:
            try:
                lan.broadcast_video_skip(self.kind)
            except Exception:
                pass
        self.skipped = True
        self.done = True
        self._finish()

    def on_net_skip(self):
        """房主说「开始了」：不管看到第几秒，立刻关掉进对局。"""
        if self.done:
            return
        self.skipped = True
        self.done = True
        self._finish()

    # ---------------------------------------------------------- 绘制
    def draw(self, surface):
        g = self.game
        surface.fill((0, 0, 0))
        surf = None
        if self.player is not None:
            surf = self.player.frame(self.t)
            if surf is not None:
                self._last_frame = surf
        if self._last_frame is None:
            self._last_frame = surf
        img = surf or self._last_frame
        if img is not None:
            rect = img.get_rect(center=(g.sw // 2, g.sh // 2))
            surface.blit(img, rect)
        self._draw_letterbox(surface)
        self._draw_hud(surface)

    def _draw_letterbox(self, surface):
        """视频上下留黑边（源是 2.17:1，窗口 16:9）。"""
        g = self.game
        img = self._last_frame
        if img is None:
            return
        h = img.get_height()
        top = (g.sh - h) // 2
        if top > 0:
            surface.fill((0, 0, 0), pygame.Rect(0, 0, g.sw, top))
            surface.fill((0, 0, 0), pygame.Rect(0, g.sh - top, g.sw, top))

    def _draw_hud(self, surface):
        g = self.game
        # 底部进度条（细，不挡画面）
        if self.duration > 0:
            p = max(0.0, min(1.0, self.t / self.duration))
            y = g.sh - 6
            pygame.draw.rect(surface, (26, 30, 36), pygame.Rect(0, y, g.sw, 4))
            pygame.draw.rect(surface, (120, 210, 250), pygame.Rect(0, y, int(g.sw * p), 4))

        # 左上角片名（淡）
        if self.title:
            img = self._font_small.render(self.title, True, (150, 172, 190))
            surface.blit(img, (16, 14))

        lan = getattr(g, "lan", None)
        is_host = bool(lan is not None and getattr(lan, "host", None) is not None)
        in_game = bool(lan is not None and getattr(lan, "in_game", False))
        if is_host or not in_game:
            hint = "Esc / Enter 跳过并进入备战区（全队一起跳过）"
        else:
            hint = "视频由房主控制 · 房主按 Enter 后全队进入备战区"
        t = self._font.render(hint, True, (206, 218, 230))
        box = t.get_rect(bottomright=(g.sw - 16, g.sh - 14))
        bg = box.inflate(20, 10)
        layer = pygame.Surface(bg.size, pygame.SRCALPHA)
        layer.fill((8, 12, 16, 170))
        surface.blit(layer, bg.topleft)
        surface.blit(t, box)

        # 右下角时间码
        tt = self._font_small.render(f"{self._fmt(self.t)} / {self._fmt(self.duration)}",
                                     True, (150, 166, 180))
        surface.blit(tt, (g.sw - tt.get_width() - 16, g.sh - 52))

    @staticmethod
    def _fmt(sec):
        sec = max(0, int(sec))
        return f"{sec // 60:02d}:{sec % 60:02d}"

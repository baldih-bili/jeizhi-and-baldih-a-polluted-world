"""设置界面（第三组）：鼠标灵敏度 / 移动速度 / 音量 / 画质 + 联机昵称。

- 选项定义来自 data/options.json；取值存于 data/player_config.json 的 options 块。
- ←→ 调整（枚举项循环），改动立即生效（apply_options）并写回文件（save_options）。
- 列表末尾固定追加一项「联机昵称」：Enter 打开输入框，写进 data/player_profile.json。
"""

import pygame

from src.core.game_state import State, GameState
from src.core.version import VERSION
from src.ui.fonts import get_font
from src.ui.text_input import TextInput

QUALITY_LABEL = {"low": "低", "medium": "中", "high": "高"}


class SettingsState(State):
    update_world = False
    update_world_in_lan = True     # 联机里改设置不暂停世界

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(26)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.index = 0
        self.message = ""
        self.nick_input = TextInput(12, placeholder="输入昵称")
        self.nick_modal = False

    def on_enter(self, prev_state=None):
        self.index = 0
        self.message = ""
        self.nick_modal = False
        self.game.audio.play("ui_confirm")

    def on_exit(self, next_state=None):
        self.nick_input.deactivate()
        self.nick_modal = False

    # ---------------------------------------------------------- 数据
    def _defs(self):
        return self.game.config.get("options.json").get("options", [])

    def _values(self):
        return self.game.config.get("player_config.json").setdefault("options", {})

    def _total_rows(self):
        return len(self._defs()) + 2          # 末尾两行：联机昵称 + 检查更新

    def _is_nick_row(self):
        return bool(self._defs()) and self.index == len(self._defs())

    def _is_update_row(self):
        return bool(self._defs()) and self.index == len(self._defs()) + 1

    # ---------------------------------------------------------- 检查更新
    def _update_action(self):
        """一行搞定「检查 → 下载 → 替换重启」三步，按当前状态决定按下去干什么。"""
        up = self.game.updater
        st = up.state
        if st == "unconfigured" or (st == "idle" and not up.manifest_url):
            if up.open_page():
                self.message = "已打开下载页 · 手动下载新包覆盖即可"
            else:
                self.message = "没有更新源，也没有下载页地址"
            self.game.audio.play("ui_confirm")
            return
        if st == "available":
            up.download_async()
            self.message = f"开始下载 v{up.info.version if up.info else ''}…"
            self.game.audio.play("ui_confirm")
            return
        if st == "ready":
            # 替换完直接退出（不自动重启）：避免新旧两个进程抢端口/存档
            ok, msg = up.apply_update(restart=False)
            self.message = msg
            self.game.audio.play("ui_confirm" if ok else "ui_cancel")
            if ok:
                self.game.toast(msg, 4.0)
                self.game.quit_after = 1.6
            return
        if st in ("downloading", "checking"):
            self.message = "正在进行中，稍等…"
            return
        up.check_async()
        self.message = "正在检查更新…"
        self.game.audio.play("ui_move")

    # ---------------------------------------------------------- 昵称
    def _open_nick(self):
        self.nick_modal = True
        self.nick_input.set_text(self.game.lan.nickname)
        self.nick_input.activate()

    def _commit_nick(self):
        name = self.nick_input.value
        if not name:
            self.message = "昵称不能为空"
            self.game.audio.play("ui_cancel")
            return
        saved = self.game.lan.set_nickname(name)
        self.message = f"昵称已保存：{saved}"
        self.nick_modal = False
        self.nick_input.deactivate()
        self.game.audio.play("ui_confirm")

    def _handle_nick_event(self, event):
        consumed, enter = self.nick_input.handle_event(event)
        if consumed and enter:
            self._commit_nick()
            return True
        if consumed:
            return True
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.nick_modal = False
            self.nick_input.deactivate()
            return True
        return True

    # ---------------------------------------------------------- 输入
    def handle_event(self, event):
        g = self.game
        k = g.keys
        if self.nick_modal:
            return self._handle_nick_event(event)
        if event.type != pygame.KEYDOWN:
            return False
        if k.match(event, "settings") or k.match(event, "cancel"):
            g.machine.change(getattr(g, "settings_prev", GameState.PLAYING))
            return True
        defs = self._defs()
        if not defs:
            return True
        total = self._total_rows()
        if k.match(event, "menu_up"):
            self.index = (self.index - 1) % total
            g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            self.index = (self.index + 1) % total
            g.audio.play("ui_move")
        elif k.match(event, "menu_left"):
            if self._is_update_row():
                self._update_action()
            elif self._is_nick_row():
                self._open_nick()
            else:
                self._adjust(-1)
        elif k.match(event, "menu_right"):
            if self._is_update_row():
                self._update_action()
            elif self._is_nick_row():
                self._open_nick()
            else:
                self._adjust(1)
        elif k.match(event, "confirm"):
            if self._is_update_row():
                self._update_action()
            elif self._is_nick_row():
                self._open_nick()
            else:
                self._adjust(1)
        elif k.match(event, "delete_save"):
            if not self._is_nick_row() and not self._is_update_row():
                self._reset_defaults()
        return True

    def _adjust(self, direction):
        g = self.game
        defs = self._defs()
        if self.index >= len(defs):
            return
        d = defs[self.index]
        vals = self._values()
        oid = d["id"]
        if d.get("kind") == "bool":
            # 开关项：左右/回车都是「切换」，不需要区分方向
            vals[oid] = not bool(vals.get(oid, False))
        elif d.get("kind") == "choice":
            choices = d.get("choices", [])
            cur = vals.get(oid, choices[0])
            i = choices.index(cur) if cur in choices else 0
            vals[oid] = choices[(i + direction) % len(choices)]
        else:
            lo, hi = d.get("min", 0.0), d.get("max", 1.0)
            step = d.get("step", 0.1)
            cur = float(vals.get(oid, lo))
            v = cur + step * direction
            # 夹取并把浮点规整，避免 0.30000004
            v = max(lo, min(hi, round(v, 3)))
            vals[oid] = v
        self._commit(f"{d['label']} 已更新")

    def _reset_defaults(self):
        default = self.game.config.get("_options_default")
        if not default:
            # 从 options.json 的 min / choices 生成默认
            default = {}
            for d in self._defs():
                if d.get("kind") == "choice":
                    default[d["id"]] = d.get("choices", [""])[0]
                elif d.get("kind") == "bool":
                    default[d["id"]] = False
                else:
                    default[d["id"]] = d.get("min", 0.0)
        self._values().update(default)
        self._commit("已恢复默认设置")

    def _commit(self, msg):
        g = self.game
        g.config.save("player_config.json")
        g.apply_options()
        self.message = msg
        g.audio.play("ui_confirm")

    # ---------------------------------------------------------- 绘制
    def _ellipsis(self, text, max_w):
        """按像素宽度截断（中文字宽不固定，不能按字符数算）。"""
        if self.font.size(text)[0] <= max_w:
            return text
        out = text
        while out and self.font.size(out + "…")[0] > max_w:
            out = out[:-1]
        return (out + "…") if out else ""

    def _fmt(self, d, v):
        if d.get("kind") == "bool":
            return "开" if v else "关"
        if d.get("kind") == "choice":
            return QUALITY_LABEL.get(v, str(v)) if d["id"] == "quality" else str(v)
        unit = d.get("unit", "")
        if unit == "x":
            return f"{v:.1f}x"
        if d["id"] == "mouse_sensitivity":
            return f"{v:.0f}"
        return f"{v:.2f}"

    def draw(self, surface):
        g = self.game
        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, g.overlay_alpha(236)))
        surface.blit(overlay, (0, 0))

        surface.blit(self.font_title.render("设置", True, (225, 235, 240)), (60, 30))
        surface.blit(self.font_small.render(
            "←→ 调整 | ↑↓ 选择 | Enter 增加 / 修改昵称 | Del 恢复默认 | Esc/F2 返回",
            True, (130, 145, 160)), (60, 70))

        defs = self._defs()
        vals = self._values()
        x, y = 90, 130
        for i, d in enumerate(defs):
            sel = i == self.index
            col = (255, 235, 150) if sel else (185, 195, 205)
            mark = "◆" if sel else " "
            surface.blit(self.font.render(f"{mark} {d['label']}", True, col), (x, y))
            v = vals.get(d["id"])
            surface.blit(self.font.render(self._fmt(d, v), True,
                                          (150, 230, 180) if sel else (160, 180, 170)),
                         (x + 260, y))
            # 进度条（只有连续项才有）
            if d.get("kind") not in ("choice", "bool"):
                lo, hi = d.get("min", 0.0), d.get("max", 1.0)
                ratio = (float(v) - lo) / max(1e-6, hi - lo)
                bw = 260
                bx, by = x + 400, y + 7
                pygame.draw.rect(surface, (30, 36, 42), (bx, by, bw, 10))
                pygame.draw.rect(surface, (120, 220, 150), (bx, by, int(bw * ratio), 10))
                pygame.draw.rect(surface, (80, 90, 100), (bx, by, bw, 10), 1)
            y += 44

        # 联机昵称（倒数第二行）
        sel = self._is_nick_row()
        mark = "◆" if sel else " "
        surface.blit(self.font.render(f"{mark} 联机昵称", True,
                                      (255, 235, 150) if sel else (185, 195, 205)), (x, y))
        nick = g.lan.nickname or "（未设置）"
        surface.blit(self.font.render(nick, True,
                                      (150, 230, 180) if sel else (160, 180, 170)),
                     (x + 260, y))
        surface.blit(self.font_small.render("Enter 修改", True, (120, 135, 150)),
                     (x + 460, y + 4))
        y += 44

        # 检查更新（最后一行）：左边状态、右边按键后会发生什么
        up = g.updater
        sel = self._is_update_row()
        mark = "◆" if sel else " "
        surface.blit(self.font.render(f"{mark} 检查更新", True,
                                      (255, 235, 150) if sel else (185, 195, 205)), (x, y))
        col = {"error": (240, 140, 120), "ready": (150, 230, 180),
               "available": (250, 220, 130)}.get(up.state, (160, 180, 170))
        # 状态串按像素截断：中文一长就会顶到右侧提示上
        st_txt = self._ellipsis(up.status_text(), 250)
        surface.blit(self.font.render(st_txt, True,
                                      col if sel else (150, 170, 165)), (x + 260, y))
        surface.blit(self.font_small.render(f"v{VERSION} · {up.action_text()}",
                                            True, (120, 135, 150)), (x + 520, y + 4))

        if self.message:
            surface.blit(self.font_small.render(self.message, True, (140, 230, 170)),
                         (90, y + 44))

        if self.nick_modal:
            self._draw_nick_modal(surface)

    def _draw_nick_modal(self, surface):
        g = self.game
        mask = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        mask.fill((0, 0, 0, 200))
        surface.blit(mask, (0, 0))
        box = pygame.Rect(0, 0, 440, 180)
        box.center = (g.sw // 2, g.sh // 2)
        pygame.draw.rect(surface, (22, 30, 36), box, border_radius=8)
        pygame.draw.rect(surface, (120, 220, 150), box, 2, border_radius=8)
        surface.blit(self.font.render("修改联机昵称", True, (225, 240, 230)),
                     (box.x + 24, box.y + 20))
        inp = pygame.Rect(box.x + 24, box.y + 70, 300, 36)
        self.nick_input.draw(surface, inp, self.font, True)
        self.nick_input.draw_caret(surface, inp, self.font, g.time)
        surface.blit(self.font_small.render("Enter 保存 · Esc 取消", True, (130, 145, 158)),
                     (box.x + 24, box.y + 128))

import math
import random

import pygame

from src.ui.fonts import get_font


class UIManager:
    """HUD 与屏幕特效：生命/污染条、盖格计数器、弹药、准星、污染色偏与心跳、晕厥黑屏。"""

    def __init__(self, config, screen_size):
        self.config = config
        self.sw, self.sh = screen_size
        self.font = get_font(16)
        self.font_small = get_font(13)
        self.font_big = get_font(28)
        cc = config.get("contamination_config.json")
        self.max_contamination = cc.get("max_contamination", 2000)

        # 顶部被联机队列表占掉的高度（由 GameManager 每帧写入）
        self.top_inset = 0

        # 缓存的整屏特效表面（避免每帧重建）
        self._tint = pygame.Surface((self.sw, self.sh))
        self._pulse = pygame.Surface((self.sw, self.sh))
        self._faint = pygame.Surface((self.sw, self.sh))

    def draw_effects(self, surface, player):
        c = player.contamination
        # 绿色色偏（污染 1000+）
        if c >= 1000:
            a = int(min(120, 40 + (c - 1000) / 1000 * 60))
            self._tint.fill((30, 120, 60))
            self._tint.set_alpha(a)
            surface.blit(self._tint, (0, 0))
        # 心跳红色脉冲（污染 1500+）
        if c >= 1500 and player.faint_timer <= 0:
            pulse = abs(math.sin(pygame.time.get_ticks() / 400.0))
            a = int(20 + pulse * 40)
            self._pulse.fill((160, 20, 20))
            self._pulse.set_alpha(a)
            surface.blit(self._pulse, (0, 0))
        # 晕厥黑屏
        if player.faint_timer > 0:
            self._faint.fill((0, 0, 0))
            self._faint.set_alpha(160)
            surface.blit(self._faint, (0, 0))
            txt = self.font_big.render("晕厥", True, (255, 60, 60))
            surface.blit(txt, txt.get_rect(center=(self.sw // 2, self.sh // 2 - 40)))

    def draw(self, surface, game):
        p = game.player
        # 高污染时 UI 轻微抖动
        jitter = 2 if p.contamination >= 1500 else 0
        jx = random.randint(-jitter, jitter)
        jy = random.randint(-jitter, jitter)

        # 生命值
        bar_w, bar_h = 220, 16
        x, y = 20 + jx, self.sh - 84 + jy
        self._bar(surface, x, y, bar_w, bar_h, p.health / p.max_health, (200, 40, 40), "生命")
        # 污染值
        y2 = y + bar_h + 6
        ratio = p.contamination / self.max_contamination
        self._bar(surface, x, y2, bar_w, bar_h, ratio, (120, 220, 90),
                  f"污染 {int(p.contamination)}/{self.max_contamination}")

        # ---------------------------------------------------- 盖格计数器（左上，与小地图解耦）
        gx, gy = 20 + jx, 20 + jy
        panel_w, panel_h = 248, 100
        panel = pygame.Surface((panel_w, panel_h), pygame.SRCALPHA)
        panel.fill((10, 14, 18, 180))
        surface.blit(panel, (gx, gy))
        pygame.draw.rect(surface, (70, 92, 112), (gx, gy, panel_w, panel_h), 1)
        level = game.radiation.level_label
        dose = game.radiation.dose
        rate = getattr(game.radiation, "current_rate", 0.0)
        in_purifier = game.scene.is_in_purifier(p.x, p.y)
        lv = level
        lv_color = (255, 120, 60) if lv in ("高辐射", "极高辐射") else (
            (255, 210, 90) if lv == "中辐射" else (120, 220, 90))
        surface.blit(self.font.render("盖格计数器", True, (180, 200, 220)), (gx + 10, gy + 8))
        # 读数带动态波动，显示为跳动的数值
        display_dose = getattr(game.radiation, "display_dose", dose)
        surface.blit(self.font.render(f"{lv}   {display_dose:.1f} μSv/h", True, lv_color),
                     (gx + 10, gy + 30))
        # 实时辐射率（连续变化，用于验证非断崖式）
        rate_color = (255, 180, 120) if rate > 0.05 else (120, 200, 160)
        surface.blit(self.font_small.render(f"污染增量  +{rate:.2f} /s", True, rate_color),
                     (gx + 10, gy + 54))
        # 状态行：净化中 / 扫描显形
        status_y = gy + 70
        if in_purifier:
            decay = getattr(game.contamination, "decay", 0.0)
            surface.blit(self.font_small.render(
                f"净化中…  -{decay:.0f} /s", True, (120, 200, 255)), (gx + 10, status_y))
        elif getattr(game, "in_water", False):
            surface.blit(self.font_small.render(
                f"涉水 · 污染 +{getattr(game, 'water_rate', 0):.0f}/s", True, (110, 235, 190)),
                (gx + 10, status_y))
        elif getattr(game, "scan_timer", 0) > 0:
            surface.blit(self.font_small.render(
                f"污染区显形 {game.scan_timer:.1f}s", True, (120, 255, 200)), (gx + 10, status_y))
        elif not game.scan_can_use():
            surface.blit(self.font_small.render(
                f"扫描冷却 {game.scan_cooldown:.1f}s", True, (150, 160, 175)), (gx + 10, status_y))
        else:
            surface.blit(self.font_small.render(
                "Q 扫描污染区", True, (150, 220, 190)), (gx + 10, status_y))
        # 近源警报提示
        if rate >= 40.0:
            warn = self.font_small.render("※ 强辐射源接近", True, (255, 90, 90))
            surface.blit(warn, (gx + 10, status_y + 15))

        # ---------------------------------------------------- 扫描冷却进度条（盖格面板下方）
        self._draw_scan_cooldown(surface, game, jx, jy)

        # 弹药与武器名（右下）
        ax, ay = self.sw - 220 + jx, self.sh - 84 + jy
        w = game.weapon.current_weapon()
        wname = w.name if w else ""
        surface.blit(self.font.render(wname, True, (220, 220, 220)), (ax, ay))
        if w is not None and getattr(w, "heat_only", False):
            # 能量武器：没有弹匣，靠散热限制持续输出。
            # 热量条直接画在弹药那一行，避免压到屏幕底部的操作提示栏。
            heat_now = max(0.0, min(100.0, float(getattr(game.weapon, "heat", 0.0))))
            jammed = getattr(game.weapon, "jam_timer", 0) > 0
            label = "过热！强制冷却" if jammed else "能量核心"
            lcol = (255, 110, 90) if jammed else (176, 214, 236)
            surface.blit(self.font.render(label, True, lcol), (ax, ay + 20))
            if not jammed:
                # 锁死时热量条没有信息量（固定钉在过热线上），让位给文字
                bx0, by0 = ax + 96, ay + 26
                pygame.draw.rect(surface, (30, 34, 40), (bx0, by0, 84, 8))
                frac = heat_now / 100.0
                hcol = (255, 120, 70) if heat_now >= game.weapon.OVERHEAT_AT else (250, 195, 90)
                if frac > 0.01:
                    pygame.draw.rect(surface, hcol, (bx0, by0, int(84 * frac), 8))
                pygame.draw.rect(surface, (92, 104, 118), (bx0, by0, 84, 8), 1)
        elif game.weapon.is_reloading:
            prog = game.weapon.reload_progress
            pygame.draw.rect(surface, (60, 50, 30), (ax, ay + 22, 160, 14))
            pygame.draw.rect(surface, (255, 200, 90), (ax, ay + 22, int(160 * prog), 14))
            surface.blit(self.font_small.render("换弹中…", True, (255, 220, 140)), (ax + 4, ay + 22))
        else:
            ammo_color = (255, 220, 120) if game.weapon.ammo > 0 else (230, 90, 90)
            surface.blit(
                self.font.render(f"{game.weapon.ammo}/{game.weapon.magazine}", True, ammo_color),
                (ax, ay + 20),
            )
            if w:
                surface.blit(
                    self.font_small.render(f"备弹 {w.reserve}", True, (160, 170, 180)),
                    (ax + 90, ay + 22),
                )
        # 枪管热量条（过载核心会明显更快烧红）
        heat = getattr(game.weapon, "heat", 0.0)
        if heat > 2.0 and not (w is not None and getattr(w, "heat_only", False)):
            hx, hy = ax, ay + 46
            pygame.draw.rect(surface, (46, 34, 30), (hx, hy, 160, 7))
            frac = min(1.0, heat / 100.0)
            hcol = (255, 120, 70) if heat >= game.weapon.OVERHEAT_AT else (250, 195, 90)
            pygame.draw.rect(surface, hcol, (hx, hy, int(160 * frac), 7))
            pygame.draw.rect(surface, (92, 104, 118), (hx, hy, 160, 7), 1)
            if getattr(game.weapon, "jam_timer", 0) > 0:
                surface.blit(self.font_small.render("过热！强制冷却", True, (255, 110, 90)),
                             (hx, hy + 10))
            elif heat >= game.weapon.OVERHEAT_AT:
                surface.blit(self.font_small.render("枪管过热 · 射速下降", True, (255, 160, 90)),
                             (hx, hy + 10))

        # 区域信息（左上，扫描冷却条下方）
        rm = getattr(game, "region_mgr", None)
        if rm is not None and rm.current:
            name = rm.current.get("name", "")
            surface.blit(self.font.render(f"RBMK-4号机组 · {name}", True, (180, 195, 210)),
                         (20, gy + panel_h + 42))
            solved = sum(1 for q in getattr(game.puzzles, "puzzles", []) if q.solved)
            total = len(getattr(game.puzzles, "puzzles", []))
            boss_id = rm.current.get("boss")
            boss_txt = ""
            if boss_id:
                if boss_id in rm.cleared_bosses:
                    boss_txt = "｜Boss 已清"
                else:
                    # 找到存活的该 BOSS，给出方位与距离，避免「面板说有但找不到」
                    live = [e for e in getattr(game, "enemies", [])
                            if getattr(e, "type", "") == "boss" and not e.dead
                            and getattr(e, "id", "") == boss_id]
                    if live:
                        b = live[0]
                        dx, dy = b.x - game.player.x, b.y - game.player.y
                        dist = (dx * dx + dy * dy) ** 0.5
                        direction = ("北" if dy < -40 else "南" if dy > 40 else "")
                        direction += ("西" if dx < -40 else "东" if dx > 40 else "")
                        boss_txt = f"｜Boss {direction} {dist / 32:.0f}格" if direction else f"｜Boss 附近 {dist / 32:.0f}格"
                    else:
                        boss_txt = "｜Boss 未清（本区未找到）"
            surface.blit(self.font_small.render(
                f"机关 {solved}/{total}{boss_txt}", True, (150, 165, 180)),
                (20, gy + panel_h + 64))

        # 警报（M6：机关错误触发——刷新增援，倒计时内持续提示）
        alarm_t = getattr(game, "alarm_timer", 0.0)
        if alarm_t > 0:
            pulse = 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / 110.0)
            col = (255, int(64 + 96 * pulse), int(56 + 64 * pulse))
            surface.blit(self.font.render(f"※ 警报 · 变异体靠近 {alarm_t:.0f}s", True, col),
                         (20, gy + panel_h + 88))

        # 卡关提示（本区机关久解不开 → 逐级给出提示）
        hint = game.current_hint() if hasattr(game, "current_hint") else ""
        if hint:
            hy = gy + panel_h + (112 if alarm_t > 0 else 88)
            self._draw_hint(surface, hint, 20, hy)

        # 反应堆状态（全局常驻：温度 / 护盾 / 熔毁倒计时）
        reactor_h = self._draw_reactor_status(surface, game)
        if reactor_h:
            reactor_h += self.top_inset

        # ---------------------------------------------------- Boss 血条（M9，顶部居中）
        # 避开反应堆状态条与新手教学提示条（教学动作步骤在 y=16 占 58px，血条顺延下移）
        tut = getattr(game, "tutorial", None)
        tut_off = 0
        if tut is not None and tut.active:
            stp = tut.step
            if stp and stp.get("mode") == "act":
                tut_off = 74
        self._draw_boss_bar(surface, game, top=24 + self.top_inset + reactor_h + tut_off)

        # 准星（按武器形态 + 实时散布张开）
        mx, my = game.mouse_screen
        self._draw_crosshair(surface, game, mx, my)

        # 交互提示（屏幕中下）
        prompt = getattr(game, "interact_prompt", "")
        if prompt:
            t = self.font.render(prompt, True, (255, 240, 180))
            rect = t.get_rect(center=(self.sw // 2, self.sh - 130))
            bg = pygame.Surface((rect.width + 28, rect.height + 14), pygame.SRCALPHA)
            bg.fill((10, 14, 18, 210))
            surface.blit(bg, (rect.x - 14, rect.y - 7))
            surface.blit(t, rect)

        # 多目标重合：在提示上方列出候选，滚轮切换
        self._draw_interact_list(surface, game)

        # 临界阶段：屏幕下方常驻「去下水道」的逃生指引
        self._draw_escape_banner(surface, game)
        # 紧急关机 / 引爆降温阶段：明确告诉玩家下一步做什么（此前主线没有指引）
        self._draw_shutdown_guide(surface, game)

        # 新手教学：动作步骤提示条（暂停式说明卡由 TutorialCardState 绘制）
        self._draw_tutorial_hint(surface, game)

        # 操作提示（底部，带深色底条；按键名来自 data/keys.json，不硬编码）
        k = game.keys

        def _lbl(action):
            n = k.key_label(action)
            return {"ESCAPE": "Esc", "RETURN": "Enter", "SPACE": "空格"}.get(n, n)

        hint = (f"WASD 移动 | Shift 冲刺 | 左键射击 | {_lbl('reload')} 换弹 | "
                f"{_lbl('scan')} 辐射扫描 | 1/2/滚轮 切枪 | {_lbl('interact')} 交互 | "
                f"{_lbl('inventory')} 背包 | {_lbl('journal')} 任务 | {_lbl('map')} 地图 | "
                f"{_lbl('pda')} 改装台 | {_lbl('settings')} 设置 | {_lbl('debug')} 调试 | "
                f"{_lbl('hot_reload')} 重载 | {_lbl('pause')} 暂停")
        strip = pygame.Surface((self.sw, 24), pygame.SRCALPHA)
        strip.fill((8, 10, 14, 165))
        surface.blit(strip, (0, self.sh - 24))
        surface.blit(self.font_small.render(hint, True, (140, 152, 168)), (20, self.sh - 21))

    def _draw_reactor_status(self, surface, game):
        """反应堆危机状态条（顶部居中常驻）：温度 / 状态 / 护盾 / 熔毁倒计时。返回占用高度。"""
        r = getattr(game, "reactor", None)
        if r is None or not getattr(r, "active", False):
            return 0
        w, h = 420, 52
        x, y = (self.sw - w) // 2, 8 + self.top_inset
        panel = pygame.Surface((w, h), pygame.SRCALPHA)
        panel.fill((12, 14, 18, 208))
        surface.blit(panel, (x, y))
        st, st_txt = r.temp_state()
        phase = getattr(r, "phase", "normal")
        hot = r.meltdown or phase in ("emergency", "critical") or st in ("alarm", "critical")
        pulse = 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / (90.0 if hot else 420.0))
        border = (255, int(72 + 92 * pulse), 62) if hot else (92, 126, 154)
        pygame.draw.rect(surface, border, (x, y, w, h), 2)

        col = {"stable": (150, 230, 180), "overheat": (252, 202, 112), "alarm": (255, 160, 82),
               "critical": (255, 112, 82), "cold": (150, 200, 240)}.get(st, (210, 220, 230))
        surface.blit(self.font_small.render("反应堆温度", True, (166, 180, 194)), (x + 10, y + 5))
        surface.blit(self.font.render(f"{r.temperature:.0f}°C", True, col), (x + 10, y + 20))
        surface.blit(self.font_small.render(st_txt, True, col), (x + 100, y + 27))

        # 护盾条
        surface.blit(self.font_small.render(f"护盾 {r.shield:.0f}%", True, (196, 210, 224)),
                     (x + 158, y + 7))
        bar = pygame.Rect(x + 158, y + 30, 132, 10)
        pygame.draw.rect(surface, (24, 28, 34), bar)
        sfrac = max(0.0, min(1.0, r.shield / max(1.0, float(r.thermal.get("shield_max", 100)))))
        pygame.draw.rect(surface, (120, 220, 240) if sfrac > 0.4 else (240, 150, 90),
                         (bar.x, bar.y, int(bar.width * sfrac), bar.height))
        pygame.draw.rect(surface, (92, 104, 118), bar, 1)

        # 右侧：降温窗口 / 临界逃生 / 关机演出 / 详情提示
        if phase == "critical":
            surface.blit(self.font.render(f"临界 {r.critical_timer:.0f}s", True, (255, 96, 72)),
                         (x + 302, y + 15))
        elif phase == "emergency":
            surface.blit(self.font.render(f"关机 {r.emergency_timer:.0f}s", True, (255, 178, 96)),
                         (x + 302, y + 15))
        elif phase == "blast":
            surface.blit(self.font.render(f"降温 {r.emergency_timer:.0f}s", True, (255, 178, 96)),
                         (x + 302, y + 15))
        elif phase == "shutdown":
            surface.blit(self.font.render("关机中", True, (140, 235, 170)), (x + 302, y + 18))
        elif phase == "resolved":
            surface.blit(self.font.render("已解除", True, (140, 235, 170)), (x + 302, y + 18))
        elif r.meltdown:
            surface.blit(self.font.render(f"熔毁 {r.meltdown_timer:.0f}s", True, (255, 96, 72)),
                         (x + 306, y + 15))
        elif getattr(r, "blast_active", False):
            surface.blit(self.font_small.render(
                f"温度回落 {r.blast_progress * 100:.0f}%", True, (255, 196, 120)),
                (x + 300, y + 24))
        elif getattr(r, "finished", False):
            surface.blit(self.font_small.render("已关闭", True, (140, 235, 170)), (x + 316, y + 24))
        else:
            surface.blit(self.font_small.render("K 查看详情", True, (146, 160, 176)), (x + 306, y + 24))
        # 冷却液室泵状态（在开启时提示，作为独立降温来源）
        pumps_on = sum(1 for p in getattr(r, "pumps", []) if p.get("on"))
        if pumps_on:
            surface.blit(self.font_small.render(
                f"泵 {pumps_on}/{len(r.pumps)} 运行 {r.pump_output():.0f}%", True, (130, 210, 240)),
                (x + 158, y + 22))
        return h + 8

    def _draw_shutdown_guide(self, surface, game):
        """紧急关机 / 引爆降温阶段的下一步指引。

        此前主线任务只写「完成反应堆关闭序列」，玩家不知道要先引爆控制棒切断热源，
        在冷却液室开泵时温度仍上涨 → 以为卡关。这里直接告诉玩家流程。
        """
        r = getattr(game, "reactor", None)
        if r is None or not getattr(r, "active", False):
            return
        phase = getattr(r, "phase", "normal")
        txt = None
        color = (255, 196, 120)
        if phase == "emergency" and not getattr(r, "pl_destroyed", False):
            txt = "护盾破裂 · 回反应堆核心室终端执行【引爆手续】切断热源（K 看状态）"
        elif phase in ("blast", "emergency") and getattr(r, "pl_destroyed", False):
            txt = "热源已切断 · 去冷却液室开泵 + 核心室散热，把温度压到安全线"
        elif phase == "shutdown":
            txt = "温度已到安全线 · 自动关机程序进行中"
        if not txt:
            return
        img = self.font_small.render(txt, True, color)
        rect = img.get_rect(center=(self.sw // 2, self.sh - 108))
        pad = 10
        bg = pygame.Surface((rect.width + pad * 2, rect.height + pad * 2), pygame.SRCALPHA)
        bg.fill((12, 14, 18, 210))
        surface.blit(bg, (rect.x - pad, rect.y - pad))
        surface.blit(img, rect)

    def _draw_escape_banner(self, surface, game):
        """临界阶段的逃生指引：红底条 + 倒计时 + 目的地。"""
        r = getattr(game, "reactor", None)
        if r is None or getattr(r, "phase", "normal") != "critical":
            return
        pulse = 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / 220.0)
        txt = (f"临界状态 · {r.critical_timer:,.0f}s 内抵达「下水道逃生点」"
               f"（本区入口门）")
        img = self.font.render(txt, True, (255, 218, 196))
        rect = img.get_rect(center=(self.sw // 2, self.sh - 168))
        bg = pygame.Surface((rect.width + 40, rect.height + 16), pygame.SRCALPHA)
        bg.fill((52, 10, 8, int(180 + 40 * pulse)))
        surface.blit(bg, (rect.x - 20, rect.y - 8))
        pygame.draw.rect(surface, (255, int(96 + 60 * pulse), 82),
                         (rect.x - 20, rect.y - 8, rect.width + 40, rect.height + 16), 2)
        surface.blit(img, rect)

    def _draw_boss_bar(self, surface, game, top=24):
        """Boss 血条：名字 + 分段阶段指示 + HP 条。Boss 存活且在感知范围内才显示。"""
        p = game.player
        boss = None
        for e in game.enemies:
            if e.type == "boss" and not e.dead:
                d = math.hypot(e.x - p.x, e.y - p.y)
                if d <= e.detect_range + 260 or e.health < e.max_health:
                    boss = e
                    break
        if boss is None:
            return

        bw = int(self.sw * 0.5)
        bx = (self.sw - bw) // 2
        by = top
        # 名字
        name = self.font.render(boss.name, True, (255, 210, 200))
        surface.blit(name, name.get_rect(center=(self.sw // 2, by)))
        # 阶段指示：大号阶段块 + 阶段转换时屏幕中央闪现提示
        phases = getattr(boss, "phases", []) or []
        if len(phases) > 1:
            py = by + 18
            total = len(phases)
            gap = 22
            phase_now = getattr(boss, "phase_index", 0)
            x0 = self.sw // 2 - (total - 1) * gap // 2
            for i in range(total):
                cx = x0 + i * gap
                active = i <= phase_now
                col = (255, 90, 70) if active else (70, 60, 60)
                pygame.draw.circle(surface, col, (cx, py), 7)
                pygame.draw.circle(surface, (10, 10, 12), (cx, py), 7, 1)
                if active:
                    surf = self.font_small.render(str(i + 1), True, (255, 255, 255))
                    surface.blit(surf, surf.get_rect(center=(cx, py)))
            surface.blit(self.font_small.render(
                f"阶段 {getattr(boss, 'boss_phase', 1)}/{total}", True, (255, 200, 140)),
                (x0 + total * gap + 8, py - 7))
            # 阶段刚转换（phase_banner>0）时在血条上方闪现大字，避免看不到 BOSS 头顶提示
            if getattr(boss, "phase_banner", 0) > 0:
                desc = phases[phase_now].get("desc", "") if phase_now < len(phases) else ""
                txt = f"阶段 {phase_now + 1} · {desc}"
                img = self.font.render(txt, True, (255, 180, 90))
                rect = img.get_rect(center=(self.sw // 2, by + 58))
                bg = pygame.Surface((rect.width + 24, rect.height + 12), pygame.SRCALPHA)
                bg.fill((50, 20, 10, 220))
                surface.blit(bg, (rect.x - 12, rect.y - 6))
                surface.blit(img, rect)

        bar_y = by + (34 if len(phases) > 1 else 22)
        ratio = max(0.0, min(1.0, boss.health / max(1.0, boss.max_health)))
        bg = pygame.Surface((bw, 14), pygame.SRCALPHA)
        bg.fill((20, 12, 12, 220))
        surface.blit(bg, (bx, bar_y))
        if ratio > 0:
            pygame.draw.rect(surface, (220, 60, 50), (bx, bar_y, int(bw * ratio), 14))
        pygame.draw.rect(surface, (120, 60, 60), (bx, bar_y, bw, 14), 2)
        hp = self.font_small.render(f"{int(boss.health)}/{int(boss.max_health)}", True, (255, 235, 235))
        surface.blit(hp, hp.get_rect(center=(self.sw // 2, bar_y + 7)))

    def _draw_scan_cooldown(self, surface, game, jx, jy):
        """扫描冷却进度条（配置化外观）。就绪时绿字提示，冷却时显示剩余秒数。"""
        cfg = (getattr(game, "scan_cfg", {}) or {}).get("cooldown_bar", {})
        bx = cfg.get("x", 20) + jx
        by = cfg.get("y", 132) + jy
        bw = cfg.get("width", 168)
        bh = cfg.get("height", 10)
        ready = game.scan_can_use() if hasattr(game, "scan_can_use") else True
        ratio = game.scan_cooldown_ratio() if hasattr(game, "scan_cooldown_ratio") else 1.0

        label = cfg.get("label", "扫描冷却")
        surface.blit(self.font_small.render(label, True, (150, 165, 180)), (bx, by - 2))
        lx = bx + self.font_small.size(label)[0] + 8
        bg = pygame.Surface((bw, bh), pygame.SRCALPHA)
        bg.fill((20, 24, 28, 200))
        surface.blit(bg, (lx, by + 2))
        if ready:
            col = tuple(cfg.get("color_ready", [120, 255, 200]))
        else:
            col = tuple(cfg.get("color_cooling", [120, 130, 145]))
        if ratio > 0:
            pygame.draw.rect(surface, col, (lx, by + 2, int(bw * ratio), bh))
        pygame.draw.rect(surface, (90, 100, 110), (lx, by + 2, bw, bh), 1)
        # 状态文字：就绪 / 冷却剩余秒数
        if ready:
            state, scol = "就绪", (120, 255, 200)
        else:
            remain = getattr(game, "scan_cooldown", 0.0)
            state, scol = f"冷却 {remain:.1f}s", (150, 160, 175)
        surface.blit(self.font_small.render(state, True, scol), (lx + bw + 6, by - 2))

    def _draw_tutorial_hint(self, surface, game):
        """引导提示已改为《余影》式角色头顶气泡（见 thought_bubble.py），此处不再画顶部条。"""
        return
        tut = getattr(game, "tutorial", None)
        if tut is None or not tut.active:
            return
        step = tut.step
        if not step or step.get("mode") != "act":
            return
        hint = step.get("hint", "")
        if not hint:
            return
        done, need = tut.goal_progress()
        idx, total = tut.progress()
        text = self.font.render(hint, True, (232, 246, 238))
        badge = self.font_small.render(f"教学 {idx + 1} / {total}", True, (138, 206, 166))
        prog = self.font_small.render(f"{min(done, need):.0f} / {need:.0f}",
                                      True, (150, 220, 180))
        w = max(text.get_width(), badge.get_width() + prog.get_width() + 40) + 44
        h = 58
        x = (self.sw - w) // 2
        y = 16
        bg = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(bg, (12, 18, 20, 222), (0, 0, w, h), border_radius=10)
        pygame.draw.rect(bg, (96, 180, 132, 235), (0, 0, w, h), 2, border_radius=10)
        surface.blit(bg, (x, y))
        surface.blit(badge, (x + 16, y + 7))
        surface.blit(prog, (x + w - prog.get_width() - 16, y + 7))
        surface.blit(text, (x + 16, y + 28))

    # ---------------------------------------------------------- 准星
    def _draw_crosshair(self, surface, game, mx, my):
        """准星随武器类型换形态，并随「基础散布 + 连射膨胀」张开。

        手枪=短十字+中心点，步枪=长十字，霰弹=圆圈，轨道枪=细长十字带角标。
        """
        w = game.weapon.current_weapon()
        if not w:
            return
        spread = game.weapon.current_spread(w)
        gap = min(38, 7 + int(spread * 3.4))       # 度 → 屏幕像素
        heat = game.weapon.heat
        if heat >= 90:
            color = (255, 120, 96)
        elif heat >= 70:
            color = (255, 196, 120)
        else:
            color = (242, 248, 255)
        kind = getattr(w, "kind", "pistol")

        if kind == "shotgun":
            # 霰弹：圆圈，半径直接反映散布
            pygame.draw.circle(surface, color, (mx, my), gap + 6, 1)
            pygame.draw.circle(surface, color, (mx, my), gap - 2, 1)
            pygame.draw.circle(surface, color, (mx, my), 1)
        elif kind == "rail":
            # 轨道枪：细长十字 + 四角短标
            seg = gap + 16
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                pygame.draw.line(surface, color, (mx + dx * gap, my + dy * gap),
                                 (mx + dx * seg, my + dy * seg), 1)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    pygame.draw.line(surface, color,
                                     (mx + sx * (gap + 6), my + sy * (gap + 6)),
                                     (mx + sx * (gap + 11), my + sy * (gap + 6)), 1)
            pygame.draw.circle(surface, color, (mx, my), 1)
        elif kind == "mg":
            # 重机枪：粗四段十字 + 四角括号，连射时张开得最明显
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                pygame.draw.line(surface, color, (mx + dx * gap, my + dy * gap),
                                 (mx + dx * (gap + 12), my + dy * (gap + 12)), 3)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    x0, y0 = mx + sx * (gap + 5), my + sy * (gap + 5)
                    pygame.draw.line(surface, color, (x0, y0), (x0 + sx * 6, y0), 1)
                    pygame.draw.line(surface, color, (x0, y0), (x0, y0 + sy * 6), 1)
            pygame.draw.circle(surface, color, (mx, my), 2)
        elif kind == "arc":
            # 电弧枪：三叉
            for ang in (90.0, 210.0, 330.0):
                a = math.radians(ang)
                pygame.draw.line(surface, color, (mx, my),
                                 (mx + math.cos(a) * (gap + 8),
                                  my + math.sin(a) * (gap + 8)), 1)
            pygame.draw.circle(surface, color, (mx, my), 2, 1)
        else:
            # 手枪 / 步枪：四段线，手枪更短
            ln = 6 if kind == "pistol" else 10
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                pygame.draw.line(surface, color, (mx + dx * gap, my + dy * gap),
                                 (mx + dx * (gap + ln), my + dy * (gap + ln)), 2)
            pygame.draw.circle(surface, color, (mx, my), 1)

        # 换弹进度环（手算折线，避免 pygame.draw.arc 的角度方向坑）
        if game.weapon.is_reloading:
            p = max(0.0, min(1.0, game.weapon.reload_progress))
            r = gap + 13
            steps = max(3, int(60 * p))
            pts = []
            for i in range(steps + 1):
                a = -math.pi / 2 + math.tau * p * (i / steps)
                pts.append((mx + math.cos(a) * r, my + math.sin(a) * r))
            if len(pts) > 1:
                pygame.draw.lines(surface, (120, 214, 255), False, pts, 2)

    def _draw_interact_list(self, surface, game):
        """多个交互目标重合时，在提示上方列出候选列表并高亮当前选中项。"""
        targets = getattr(game, "_interact_targets_cache", None) or []
        if len(targets) < 2:
            return
        sel = getattr(game, "_interact_index", 0)
        sel = max(0, min(sel, len(targets) - 1))
        # 去掉列表项里的 "[E] " 前缀，只留对象描述
        labels = [t["prompt"].replace("[E] ", "").split("   [滚轮")[0] for t in targets]

        arrow = self.font_small.render("▲", True, (210, 180, 110))
        # 条目从下往上排列，最下面一条靠近提示文字
        line_h = 21
        base_y = self.sh - 152
        max_w = 0
        for lb in labels:
            max_w = max(max_w, self.font_small.size(lb)[0])
        w = max_w + 70
        h = len(labels) * line_h + 8
        x0 = self.sw // 2 - w // 2
        y0 = base_y - h
        panel = pygame.Surface((w, h), pygame.SRCALPHA)
        panel.fill((8, 12, 16, 195))
        surface.blit(panel, (x0, y0))
        pygame.draw.rect(surface, (86, 108, 128), (x0, y0, w, h), 1)
        for i, lb in enumerate(labels):
            yy = y0 + 4 + i * line_h
            if i == sel:
                hl = pygame.Surface((w - 4, line_h - 2), pygame.SRCALPHA)
                hl.fill((70, 96, 60, 200))
                surface.blit(hl, (x0 + 2, yy))
                c = (255, 244, 190)
            else:
                c = (150, 164, 178)
            surface.blit(self.font_small.render(lb, True, c), (x0 + 26, yy + 2))
            if i == sel:
                surface.blit(arrow, (x0 + 8, yy + 3))

    def _draw_hint(self, surface, text, x, y):
        """卡关提示：琥珀色小字，自动换行（每行约 36 字），带底色便于阅读。"""
        width = 36
        lines = [text[i:i + width] for i in range(0, max(1, len(text)), width)]
        pad = 6
        w = max(self.font_small.size(ln)[0] for ln in lines) + pad * 2
        h = len(lines) * 18 + pad * 2
        bg = pygame.Surface((w, h), pygame.SRCALPHA)
        bg.fill((30, 26, 14, 190))
        surface.blit(bg, (x - pad, y - pad))
        pygame.draw.rect(surface, (150, 120, 50), (x - pad, y - pad, w, h), 1)
        for i, ln in enumerate(lines):
            surface.blit(self.font_small.render("提示 · " + ln if i == 0 else ln, True, (240, 214, 130)),
                         (x, y + i * 18))

    def _bar(self, surface, x, y, w, h, ratio, color, label):
        ratio = max(0.0, min(1.0, ratio))
        bg = pygame.Surface((w, h), pygame.SRCALPHA)
        bg.fill((20, 24, 28, 200))
        surface.blit(bg, (x, y))
        if ratio > 0:
            pygame.draw.rect(surface, color, (x, y, int(w * ratio), h))
        pygame.draw.rect(surface, (90, 100, 110), (x, y, w, h), 1)
        surface.blit(self.font_small.render(label, True, (230, 235, 240)), (x + 6, y))

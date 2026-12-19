"""机关解谜交互界面：阀门 / 电路 / 密码 三类 + 反应堆控制台（观察窗 + 一排控制台）。"""

import math
import random

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font
from src.ui.reactor_fx import ChamberFX


class PuzzleState(State):
    update_world = False
    update_world_in_lan = True     # 联机里解机关不暂停世界（怪物会追上来）

    def __init__(self, game):
        super().__init__(game)
        self.font = get_font(18)
        self.font_small = get_font(14)
        self.font_title = get_font(26)
        self.puzzle = None
        self.reactor_mode = False
        self.reactor_readonly = False
        self.reactor_console = False   # True = 四段式控制面板模式（可操作）
        self.coolant_room = False      # True = 冷却液室泵控制面板模式（可操作）
        self.message = ""
        self.message_timer = 0.0
        self._anim_t = 0.0
        # --- 鼠标拖拽控制台 ---
        # _widgets：本帧控件几何（update 重建，draw 与事件处理共用同一份，保证命中与显示一致）
        self._widgets = []
        self._dragging = None       # 正在拖拽的控件 dict
        self._hover_key = None      # 鼠标悬停控件 key
        self._last_drag_sound = 0.0 # 拖拽音效节流
        self._fx = ChamberFX()      # 观察窗渲染层（贴图缓存常驻，切界面不重建）
        self._tex = {}              # 面板拉丝贴图缓存
        self._temp_hist = []        # 堆芯温度历史（总览面板的趋势图）
        self._temp_tick = 0.0
        # HBM RBMK 控制台（真实 HBM NTM 贴图，取代 DFC 风格观察窗）
        self.hbm_skin = True        # True=用 HBM RBMK 控制台贴图；Tab 切回原观察窗
        self._hbm_console = None
        self._hbm_az5_rect = None
        self._hbm_az5_open = False
        self._hbm_hint_t = 0.0
        # 实时 RBMK 堆芯（HBM 方程移植）：在控制台界面里实时运算
        try:
            from game.rbmk_core import RBMKCore
        except ImportError:
            from src.game.rbmk_core import RBMKCore
        self.rbmk_core = RBMKCore("uranium")
        self._core_tick = 0.0

    def on_enter(self, prev_state=None):
        self.message = ""
        self._dragging = None
        self._hover_key = None
        # 联机：把「我正在操作这个机关」广播出去，别人会看到占用提示
        if self.puzzle is not None:
            self.game.lan.puzzle_busy_set(self.puzzle.id, True)

    def on_exit(self, next_state=None):
        # 离开界面就释放占用（解谜成功时 puzzle 会被清空，这里用 id 兜底）
        pid = getattr(self.puzzle, "id", None)
        if pid:
            self.game.lan.puzzle_busy_set(pid, False)
            self.puzzle = None

    def open(self, puzzle):
        self.puzzle = puzzle
        self.reactor_mode = False
        self.coolant_room = False
        self.message = ""
        self._dragging = None
        self._hover_key = None

    def open_reactor(self, readonly=False, console=False):
        """进入反应堆界面（M12）。

        console=True  → 控制面板模式（四段式长面板，可操作）；
        console=False → 观察窗/K 键查看模式（观察窗视图 + 系统总览，readonly 时不可操作）。
        """
        self.puzzle = None
        self.reactor_mode = True
        self.reactor_console = bool(console)
        self.coolant_room = False
        self.reactor_readonly = bool(readonly) and not console
        self.message = ""
        self._dragging = None
        self._hover_key = None
        self.game.reactor.cfg  # 确保配置已加载
        # 首帧就把历史填满：先用当前温度铺平，之后由采样点逐步替换
        try:
            t0 = float(self.game.reactor.temperature)
            self._temp_hist = [t0] * 72
        except Exception:
            self._temp_hist = []
        self._temp_tick = 0.0

    def open_coolant_console(self):
        """进入冷却液室的长控制面板（泵 1 / 泵 2 拉杆 + 各泵开关，可操作）。"""
        self.puzzle = None
        self.reactor_mode = True
        self.reactor_console = False
        self.coolant_room = True
        self.reactor_readonly = False
        self.message = ""
        self._dragging = None
        self._hover_key = None
        self.game.reactor.cfg

    def handle_event(self, event):
        if self.reactor_mode:
            return self._handle_reactor(event)
        p = self.puzzle
        if p is None:
            self.game.machine.change(GameState.PLAYING)
            return True
        g = self.game
        k = g.keys
        if event.type != pygame.KEYDOWN:
            return False
        key = event.key
        if k.match(event, "cancel"):
            g.machine.change(GameState.PLAYING)
            return True

        if p.type == "valve":
            step = 5
            if k.match(event, "menu_left"):
                p.angle = (p.angle - step) % 360
            elif k.match(event, "menu_right"):
                p.angle = (p.angle + step) % 360
            elif k.match(event, "confirm"):
                ok, msg = g.puzzles.check_requirements(p, g)
                if not ok:
                    self._msg(msg)
                    return True
                if p.is_valve_correct():
                    g.puzzles.solve_success(p, g)
                    g.machine.change(GameState.PLAYING)
                else:
                    g.puzzles.solve_failure(p, g)
                    self._msg("阀门角度不对！")
        elif p.type == "circuit":
            if key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
                idx = key - pygame.K_1
                p.switches[idx] = 1 - p.switches[idx]
                g.audio.play("ui_move")
            elif k.match(event, "confirm"):
                ok, msg = g.puzzles.check_requirements(p, g)
                if not ok:
                    self._msg(msg)
                    return True
                if p.is_circuit_correct():
                    g.puzzles.solve_success(p, g)
                    g.machine.change(GameState.PLAYING)
                else:
                    g.puzzles.solve_failure(p, g)
                    self._msg("回路未接通！")
        elif p.type == "keypad":
            # 刷卡通关：剧情里 Echo-7 说过「门禁认卡不认人」。持有 A 级权限卡时
            # 按 C 直接开门，避免玩家记错密码就卡死（密码仍是备用解法）。
            if key == pygame.K_c:
                if g.inventory.has("keycard_a"):
                    g.puzzles.solve_success(p, g)
                    self._msg("A 级权限卡验证通过 · 门禁已解除")
                    g.machine.change(GameState.PLAYING)
                else:
                    self._msg("没有 A 级权限卡，可输入授权码开门")
                return True
            if pygame.K_0 <= key <= pygame.K_9:
                code = p.solution.get("code", [])
                if len(p.input_code) < len(code):
                    p.input_code.append(key - pygame.K_0)
                    g.audio.play("ui_move")
            elif key == pygame.K_BACKSPACE:
                if p.input_code:
                    p.input_code.pop()
                    g.audio.play("ui_cancel")
            elif k.match(event, "confirm"):
                ok, msg = g.puzzles.check_requirements(p, g)
                if not ok:
                    self._msg(msg)
                    return True
                if p.is_keypad_correct():
                    g.puzzles.solve_success(p, g)
                    g.machine.change(GameState.PLAYING)
                else:
                    p.input_code = []
                    g.puzzles.solve_failure(p, g)
                    self._msg("密码错误，已重置")
        elif p.type == "pressure":
            if k.match(event, "menu_up") or k.match(event, "menu_down"):
                p.sel_channel = 1 - p.sel_channel
                g.audio.play("ui_move")
            elif k.match(event, "menu_left") or k.match(event, "menu_right"):
                d = -5 if k.match(event, "menu_left") else 5
                i = p.sel_channel
                p.pressures[i] = max(0.0, min(100.0, p.pressures[i] + d))
                g.audio.play("ui_move")
            elif k.match(event, "confirm"):
                ok, msg = g.puzzles.check_requirements(p, g)
                if not ok:
                    self._msg(msg)
                    return True
                if p.is_pressure_correct():
                    g.puzzles.solve_success(p, g)
                    g.machine.change(GameState.PLAYING)
                else:
                    g.puzzles.solve_failure(p, g)
                    ok_each, ok_bal, _ = p.pressure_state()
                    self._msg("压力未对准！" if not ok_each else "两路压差过大！")
        return True

    def _handle_reactor(self, event):
        """反应堆：控制台降温（第一阶段）/ 6 阶段关闭序列（第二阶段）。

        控制台模式交互：**鼠标拖拽拉杆 / 点击开关按钮**（主），键盘 ↑↓←→ Enter（兼容路径）。
        """
        g = self.game
        r = g.reactor
        k = g.keys

        # Tab：HBM RBMK 控制台贴图 <-> 原观察窗 切换
        if event.type == pygame.KEYDOWN and event.key == pygame.K_TAB:
            self.hbm_skin = not self.hbm_skin
            g.audio.play("ui_move")
            return True

        # ---------------- 鼠标：拖拽拉杆 / 点击开关（控制台模式） ----------------
        if event.type == pygame.MOUSEMOTION:
            self._hover_key = self._hit_key(event.pos)
            if self._dragging is not None:
                self._apply_drag(event.pos)
                return True
            return bool(self._hover_key)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            # HBM RBMK 控制台的 AZ-5 急停按钮：点盖子先开盖，再点按钮触发紧急停堆
            if self.hbm_skin and self._hbm_az5_rect and self._hbm_az5_rect.collidepoint(event.pos):
                if not self._hbm_az5_open:
                    self._hbm_az5_open = True
                    g.audio.play("ui_confirm")
                    self._msg("AЗ-5 保护盖已掀开 —— 再次点击执行紧急停堆")
                else:
                    self.rbmk_core.az5_scram()   # HBM 实时堆芯：全控制棒插入
                    self._try_emergency()         # 游戏危机链：紧急停堆手续
                    self._hbm_az5_open = False
                    self._msg("AЗ-5 已触发：控制棒全插入，链式反应中断")
                return True
            w = self._hit_widget(event.pos)
            if w is not None and w.get("enabled", True):
                if w.get("kind") == "lever":
                    self._dragging = w
                    self._apply_drag(event.pos)
                    return True
                if w.get("kind") in ("toggle", "button"):
                    self._activate(w)
                    return True
            return False
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            if self._dragging is not None:
                # 拖拽结束：把最终值再上报一次，防止最后一次设置被丢包
                kind, idx = self._dragging["action"]
                r2 = self.game.reactor
                val = {"sl": lambda i: r2.sls[i], "pl": lambda i: r2.pls[i],
                       "fan": lambda i: r2.fans[i],
                       "cool": lambda i: r2.coolant_loops[i]["level"],
                       "pump": lambda i: r2.pumps[i]["level"]}.get(kind)
                if val is not None:
                    self._net_reactor_op(kind, idx, val(idx))
                self._dragging = None
                return True
            return False

        if event.type != pygame.KEYDOWN:
            return False
        if k.match(event, "cancel"):
            g.machine.change(GameState.PLAYING)
            return True
        if self.reactor_readonly:
            return True

        # ---------------- 控制面板（四段式） ----------------
        rows = self._console_rows()
        if k.match(event, "menu_up"):
            r.sel_row = (r.sel_row - 1) % len(rows)
            g.audio.play("ui_move")
        elif k.match(event, "menu_down"):
            r.sel_row = (r.sel_row + 1) % len(rows)
            g.audio.play("ui_move")
        elif k.match(event, "menu_left") or k.match(event, "menu_right"):
            left = k.match(event, "menu_left")
            sign = -1.0 if left else 1.0
            kind, idx = rows[r.sel_row % len(rows)]
            if kind == "sl":
                r.adjust_sl(idx, sign * r.sl_step)
                g.audio.play("ui_move")
            elif kind == "pl":
                r.adjust_pl(idx, sign * r.pl_step)
                g.audio.play("ui_move")
            elif kind == "fan":
                r.adjust_fan(idx, sign * r.fan_step)
                g.audio.play("ui_move")
            elif kind == "cool":
                r.adjust_coolant(idx, sign * r.coolant_step)
                g.audio.play("ui_move")
            elif kind == "pump":
                r.adjust_pump(idx, sign * r.pump_step)
                g.audio.play("ui_move")
        elif event.key == pygame.K_RETURN:
            kind, idx = rows[r.sel_row % len(rows)]
            if kind == "emergency":
                self._try_emergency()
            elif kind == "pump_on":
                on = r.toggle_pump(idx)
                g.audio.play("ui_confirm" if on else "ui_cancel")
                self._msg(f"冷却液泵 {idx + 1} 已{'开启' if on else '关闭'}")
                self._net_reactor_op("pump_on", idx)
            elif kind == "cool":
                if r.toggle_coolant(idx):
                    g.audio.play("ui_confirm")
                    self._net_reactor_op("cool_on", idx)
                else:
                    g.audio.play("ui_cancel")
                    self._msg("冷却通道未修复，冷却液不可用。")
            else:
                g.audio.play("ui_cancel")
        elif k.match(event, "interact"):
            # E 键：紧急关机窗口内随时可启动引爆手续
            self._try_emergency()
        return True

    def _console_rows(self):
        """控制面板可操作行：(kind, index)，按段排列：
        ① 紧急停堆（仅紧急关机窗口） ② 冷却回路/控制棒 ③ 冷却液×2 ④ 风扇×3。"""
        r = self.game.reactor
        if self.coolant_room:
            return self._coolant_room_rows()
        head = [("emergency", None)] if r.phase == "emergency" else []
        return (head
                + [("sl", i) for i in range(r.sl_count)]
                + [("pl", i) for i in range(r.pl_count)]
                + [("cool", i) for i in range(len(r.coolant_loops))]
                + [("fan", i) for i in range(r.fan_count)])

    def _coolant_room_rows(self):
        """冷却液室面板行（按草图）：泵 1 拉杆 / 泵 1 开关 / 泵 2 拉杆 / 泵 2 开关。"""
        r = self.game.reactor
        rows = []
        for i in range(r.pump_count):
            rows.append(("pump", i))         # 流量拉杆
            rows.append(("pump_on", i))      # 开关
        return rows

    # ====================================================== 鼠标拖拽控制台框架
    def _add_widget(self, kind, action, rect, track=None, orient="h", key=None, enabled=True):
        """登记一个可交互控件几何。kind: lever（可拖拽）/ toggle / button。"""
        self._widgets.append({
            "kind": kind,
            "action": action,                       # (kind, index)
            "rect": pygame.Rect(rect),              # 命中热区
            "track": pygame.Rect(track) if track is not None else pygame.Rect(rect),
            "orient": orient,                       # lever 的取值方向 h / v
            "key": key or f"{action[0]}:{action[1]}",
            "enabled": bool(enabled),
        })

    def _rebuild_widgets(self):
        """按当前界面重建控件几何（每帧调用；draw 与事件处理共用同一份）。"""
        self._widgets = []
        if not self.reactor_mode:
            self._dragging = None
            self._hover_key = None
            return
        if not self.reactor_readonly:
            if self.coolant_room:
                self._layout_coolant_panel()
            elif self.reactor_console:
                self._layout_console()
        # 界面切换（如温度达标自动进入关机序列）后，清掉指向已消失控件的拖拽/悬停状态
        keys = {w["key"] for w in self._widgets}
        if self._dragging is not None and self._dragging.get("key") not in keys:
            self._dragging = None
        if self._hover_key is not None and self._hover_key not in keys:
            self._hover_key = None

    def _stage_panel_rect(self):
        """6 阶段列表所在面板矩形（与控制台模式 / 只读模式的绘制保持一致）。"""
        g = self.game
        if self.reactor_console:
            return self._console_rects()[1]
        win = pygame.Rect(44, 76, int(g.sw * 0.48), int(g.sh * 0.70))
        return pygame.Rect(win.right + 32, 76, g.sw - win.right - 76, win.height)

    def _hit_widget(self, pos):
        for w in reversed(self._widgets):
            if w["rect"].collidepoint(pos):
                return w
        return None

    def _hit_key(self, pos):
        w = self._hit_widget(pos)
        return w["key"] if w else None

    def _apply_drag(self, pos, silent=False):
        """把鼠标位置换算成控件比例并写入反应堆状态。"""
        w = self._dragging
        if not w:
            return
        tr = w["track"]
        if w.get("orient") == "v":
            ratio = 1.0 - (pos[1] - tr.y) / max(1, tr.height)
        else:
            ratio = (pos[0] - tr.x) / max(1, tr.width)
        ratio = max(0.0, min(1.0, ratio))
        if self._set_ratio(w["action"], ratio) and not silent:
            now = self._anim_t
            if now - self._last_drag_sound > 0.07:
                self._last_drag_sound = now
                self.game.audio.play("ui_move")

    def _net_reactor_op(self, kind, idx=0, val=0.0):
        """联机客户端：把反应堆操作上报房主（本机已乐观生效，真实值随快照回来）。"""
        g = self.game
        if g is None or not g.lan.is_client_match() or g.lan.client is None:
            return
        g.lan.client.send_reactor_op(kind, idx, val)

    def _set_ratio(self, action, ratio):
        """用差值调用 adjust_*（内部 clamp），实现"直接设值"。返回是否有效。"""
        r = self.game.reactor
        kind, idx = action
        if kind == "sl":
            if r.sl_overloaded:        # 自动化协议接管：冷却拉杆冻结
                return False
            r.adjust_sl(idx, ratio - r.sls[idx])
            self._net_reactor_op("sl", idx, r.sls[idx])
            return True
        if kind == "pl":
            changed = r.adjust_pl(idx, ratio - r.pls[idx])   # 锁死台返回 False
            if changed:
                self._net_reactor_op("pl", idx, r.pls[idx])
            return changed
        if kind == "fan":
            r.adjust_fan(idx, ratio - r.fans[idx])
            self._net_reactor_op("fan", idx, r.fans[idx])
            return True
        if kind == "cool":
            r.adjust_coolant(idx, ratio - r.coolant_loops[idx]["level"])
            self._net_reactor_op("cool", idx, r.coolant_loops[idx]["level"])
            return r.coolant_available
        if kind == "pump":
            r.adjust_pump(idx, ratio - r.pumps[idx]["level"])
            self._net_reactor_op("pump", idx, r.pumps[idx]["level"])
            return True
        return False

    def _activate(self, w):
        """点击开关 / 按钮。"""
        g = self.game
        r = g.reactor
        kind, idx = w["action"]
        if kind == "pump_on":
            on = r.toggle_pump(idx)
            g.audio.play("ui_confirm" if on else "ui_cancel")
            self._msg(f"冷却液泵 {idx + 1} 已{'开启' if on else '关闭'}")
            self._net_reactor_op("pump_on", idx)
        elif kind == "emergency":
            self._try_emergency()
        elif kind == "cool_on":
            if r.toggle_coolant(idx):
                g.audio.play("ui_confirm")
                self._net_reactor_op("cool_on", idx)
            else:
                g.audio.play("ui_cancel")
                self._msg("冷却通道未修复，冷却液不可用。")
        elif kind == "resolve":
            self._resolve_reactor()

    def _try_emergency(self):
        """引爆手续：护盾破裂后的紧急关机（成功时爆炸音效由 GameManager 统一播）。"""
        g = self.game
        r = g.reactor
        if g.lan.is_client_match():
            # 房主权威：成功率与结果都在房主端裁定，广播回来
            self._net_reactor_op("emergency")
            self._msg("引爆手续已提交，等待房主端判定……")
            return
        ok, msg = r.try_emergency_shutdown()
        if not ok:
            g.audio.play("ui_cancel")
        self._msg(msg)

    # ---------------------------------------------- 布局：反应堆四段控制台
    def _console_rects(self):
        """控制室控制台几何（观察窗 / 面板）——绘制与控件布局共用，杜绝几何漂移。"""
        g = self.game
        win = pygame.Rect(44, 76, g.sw - 88, int(g.sh * 0.36))
        return win, pygame.Rect(44, win.bottom + 12, g.sw - 88, g.sh - win.bottom - 48)

    def _coolant_rects(self):
        g = self.game
        win = pygame.Rect(44, 76, g.sw - 88, int(g.sh * 0.30))
        return win, pygame.Rect(44, win.bottom + 12, g.sw - 88, g.sh - win.bottom - 48)

    def _layout_console(self):
        r = self.game.reactor
        win, panel = self._console_rects()
        n = 4
        cw = (panel.width - 8) // n

        # ① 关机状态：状态面板 + （仅紧急窗口）紧急停堆 大按钮
        col = pygame.Rect(panel.x + 4, panel.y + 4, cw - 8, panel.height - 8)
        body0 = pygame.Rect(col.x + 10, col.y + 34, col.width - 20, col.height - 46)
        if r.phase == "emergency":
            btn = pygame.Rect(body0.x + 4, body0.bottom - 78, body0.width - 8, 64)
            self._add_widget("button", ("emergency", None), btn, key="emergency")

        # ② 冷却回路 ×2 + 控制棒 ×4：每行一条水平拉杆（底部留 22px 给汇总）
        col = pygame.Rect(panel.x + 4 + cw, panel.y + 4, cw - 8, panel.height - 8)
        body = pygame.Rect(col.x + 10, col.y + 34, col.width - 20, col.height - 68)
        row_h = body.height / max(1, r.sl_count + r.pl_count)
        y = body.y
        for i in range(r.sl_count):
            tr = pygame.Rect(body.x + 66, int(y + row_h * 0.5 - 7), max(50, body.width - 118), 14)
            self._add_widget("lever", ("sl", i), tr.inflate(8, 18), track=tr,
                             orient="h", key=f"sl:{i}")
            y += row_h
        for i in range(r.pl_count):
            ctrl = bool(r.pl_controllable[i]) if i < len(r.pl_controllable) else False
            tr = pygame.Rect(body.x + 66, int(y + row_h * 0.5 - 7), max(50, body.width - 118), 14)
            kind = "lever" if (ctrl and not r.pl_destroyed) else "locked"
            self._add_widget(kind, ("pl", i), tr.inflate(8, 18), track=tr,
                             orient="h", key=f"pl:{i}", enabled=(kind == "lever"))
            y += row_h

        # ③ 冷却液 ×2：每路一组（LED + 开关 + 流量拉杆）
        col = pygame.Rect(panel.x + 4 + 2 * cw, panel.y + 4, cw - 8, panel.height - 8)
        body = pygame.Rect(col.x + 10, col.y + 34, col.width - 20, col.height - 46)
        seg_h = body.height / max(1, len(r.coolant_loops))
        for i in range(len(r.coolant_loops)):
            sy = int(body.y + i * seg_h)
            seg = pygame.Rect(body.x, sy, body.width, int(seg_h) - 10)
            sw = pygame.Rect(seg.right - 60, seg.y + 4, 56, 26)
            self._add_widget("toggle", ("cool_on", i), sw, key=f"cool_on:{i}",
                             enabled=r.coolant_available)
            tr = pygame.Rect(seg.x + 2, seg.y + 40, seg.width - 4, 14)
            self._add_widget("lever", ("cool", i), tr.inflate(8, 14), track=tr,
                             orient="h", key=f"cool:{i}", enabled=r.coolant_available)

        # ④ 风扇 ×3：每台一条水平拉杆
        col = pygame.Rect(panel.x + 4 + 3 * cw, panel.y + 4, cw - 8, panel.height - 8)
        body = pygame.Rect(col.x + 10, col.y + 34, col.width - 20, col.height - 46)
        row_h = body.height / max(1, r.fan_count)
        for i in range(r.fan_count):
            tr = pygame.Rect(body.x + 4, int(body.y + i * row_h + row_h * 0.62),
                             body.width - 8, 14)
            self._add_widget("lever", ("fan", i), tr.inflate(8, 14), track=tr,
                             orient="h", key=f"fan:{i}")

    # ---------------------------------------------- 布局：冷却液室泵面板
    def _layout_coolant_panel(self):
        r = self.game.reactor
        win, panel = self._coolant_rects()
        body = pygame.Rect(panel.x + 10, panel.y + 34, panel.width - 20, panel.height - 44)
        n = max(1, r.pump_count)
        cw = (body.width - (n - 1) * 14) // n
        for i in range(n):
            col = pygame.Rect(body.x + i * (cw + 14), body.y, cw, body.height)
            # 竖直流量拉杆（右侧）
            tr = pygame.Rect(col.right - 66, col.y + 96, 24, max(60, col.height - 96 - 78))
            self._add_widget("lever", ("pump", i), tr.inflate(16, 8), track=tr,
                             orient="v", key=f"pump:{i}")
            # 大开关按钮（底部）
            sw = pygame.Rect(col.x + 14, col.bottom - 56, col.width - 28, 46)
            self._add_widget("toggle", ("pump_on", i), sw, key=f"pump_on:{i}")

    def _resolve_reactor(self):
        """根据 flags 判定结局并进入结局画面。"""
        g = self.game
        g.trigger_ending()

    def _msg(self, text):
        self.message = text
        self.message_timer = 2.5

    def update(self, dt):
        self._anim_t += dt
        # RBMK 堆芯实时运算（HBM 方程）：约每 0.5s 推进一个 tick
        if self.reactor_mode:
            self._core_tick += dt
            while self._core_tick >= 0.5:
                self._core_tick -= 0.5
                if not self.rbmk_core.melted:
                    self.rbmk_core.step(1.0)
        if self.message_timer > 0:
            self.message_timer -= dt
        # 温度趋势采样（0.25s 一点，保留 72 点 = 18 秒），只给总览面板画曲线
        if self.reactor_mode:
            self._temp_tick += dt
            if self._temp_tick >= 0.25:
                self._temp_tick = 0.0
                try:
                    self._temp_hist.append(float(self.game.reactor.temperature))
                except Exception:
                    pass
                if len(self._temp_hist) > 72:
                    del self._temp_hist[:len(self._temp_hist) - 72]
        # 反应堆界面打开期间热工模拟照常推进（熔毁倒计时不因查看而停滞）。
        # 联机里 `machine.update_world` 本来就为真（界面不暂停世界），
        # 那时由 GameManager 统一推进，这里绝不能再推一次 —— 否则温度双倍速。
        if self.reactor_mode and not self.game.machine.update_world:
            r = self.game.reactor
            if r.active:
                r.update(dt, self.game)
                # 界面打开时 update_world 不跑，连爆音效需在这里补触发
                self.game._update_blast_audio()
        # 重建鼠标控件几何（每帧一次，draw 与事件处理共用）
        self._rebuild_widgets()

    def draw(self, surface):
        g = self.game
        overlay = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, g.overlay_alpha(190)))
        surface.blit(overlay, (0, 0))
        if self.reactor_mode:
            self._draw_reactor(surface)
            return
        p = self.puzzle
        if p is None:
            return

        cx, cy = g.sw // 2, g.sh // 2 - 40
        title = self.font_title.render(f"{p.name}（难度 {p.difficulty}）", True, (235, 240, 245))
        surface.blit(title, title.get_rect(center=(cx, cy - 160)))
        for i, line in enumerate(_wrap(p.desc, 30)):
            d = self.font_small.render(line, True, (170, 180, 190))
            surface.blit(d, d.get_rect(center=(cx, cy - 120 + i * 22)))

        if p.type == "valve":
            self._draw_valve(surface, p, cx, cy)
        elif p.type == "circuit":
            self._draw_circuit(surface, p, cx, cy)
        elif p.type == "keypad":
            self._draw_keypad(surface, p, cx, cy)
        elif p.type == "pressure":
            self._draw_pressure(surface, p, cx, cy)

        if self.message_timer > 0:
            m = self.font.render(self.message, True, (255, 120, 120))
            surface.blit(m, m.get_rect(center=(cx, cy + 170)))

        # 卡关提示（超过设定时长后逐级显示）
        hint = g.current_hint() if hasattr(g, "current_hint") else ""
        if hint:
            for i, ln in enumerate(_wrap(hint, 44)):
                prefix = "提示 · " if i == 0 else "        "
                t = self.font_small.render(prefix + ln, True, (240, 214, 130))
                surface.blit(t, t.get_rect(center=(cx, g.sh - 96 + i * 20)))

    def _draw_valve(self, surface, p, cx, cy):
        pygame.draw.circle(surface, (70, 80, 90), (cx, cy), 70, 6)
        pygame.draw.circle(surface, (120, 140, 150), (cx, cy), 60, 2)
        # 目标角度标记
        tgt = p.solution.get("target_angle", 90)
        ta = math.radians(tgt)
        pygame.draw.line(surface, (255, 220, 90),
                         (cx + math.cos(ta) * 50, cy + math.sin(ta) * 50),
                         (cx + math.cos(ta) * 80, cy + math.sin(ta) * 80), 3)
        # 当前指针
        a = math.radians(p.angle)
        color = (120, 230, 140) if p.is_valve_correct() else (240, 180, 90)
        pygame.draw.line(surface, color, (cx, cy),
                         (cx + math.cos(a) * 60, cy + math.sin(a) * 60), 6)
        surface.blit(self.font_small.render(f"当前角度 {p.angle}°  目标 {tgt}°",
                                            True, (200, 210, 220)),
                     (cx - 90, cy + 84))
        surface.blit(self.font_small.render("←/→ 旋转阀门 | Enter 确认", True, (150, 160, 170)),
                     (cx - 120, cy + 110))

    def _draw_circuit(self, surface, p, cx, cy):
        target = p.solution.get("switches", [])
        n = len(p.switches)
        w = 90
        total = n * w + (n - 1) * 20
        x0 = cx - total // 2
        for i, val in enumerate(p.switches):
            x = x0 + i * (w + 20)
            on = val == 1
            pygame.draw.rect(surface, (40, 60, 50) if on else (40, 44, 50), (x, cy - 50, w, 100))
            pygame.draw.rect(surface, (120, 220, 140) if on else (90, 100, 110), (x, cy - 50, w, 100), 2)
            label = self.font.render(f"{i + 1}", True, (220, 230, 240))
            surface.blit(label, label.get_rect(center=(x + w // 2, cy - 30)))
            state = self.font_small.render("通" if on else "断", True,
                                           (140, 230, 150) if on else (150, 120, 120))
            surface.blit(state, state.get_rect(center=(x + w // 2, cy + 20)))
            if i < len(target) and target[i] == val:
                pygame.draw.circle(surface, (120, 230, 140), (x + w // 2, cy + 40), 4)
        surface.blit(self.font_small.render("按 1-4 拨动开关 | Enter 送电", True, (150, 160, 170)),
                     (cx - 110, cy + 84))

    def _draw_pressure(self, surface, p, cx, cy):
        """双路压力平衡：两根竖直压力柱 + 目标区间带 + 压差指示。"""
        target = float(p.solution.get("target", 50))
        tol = float(p.solution.get("tolerance", 8))
        bal = float(p.solution.get("balance", 6))
        ok_each, ok_bal, diff = p.pressure_state()
        bar_w, bar_h = 62, 176
        top = cy - bar_h // 2 + 16
        base_y = top + bar_h
        # 目标区间带（两根柱共用）
        y_hi = base_y - int((target + tol) / 100.0 * bar_h)
        y_lo = base_y - int((target - tol) / 100.0 * bar_h)
        band = pygame.Rect(cx - 126, y_hi, 210, max(3, y_lo - y_hi))
        pygame.draw.rect(surface, (58, 56, 32), band)
        pygame.draw.line(surface, (235, 205, 90), (band.x, y_hi), (band.right, y_hi), 1)
        pygame.draw.line(surface, (235, 205, 90), (band.x, y_lo), (band.right, y_lo), 1)

        for i, val in enumerate(p.pressures):
            x = cx - 120 + i * 130
            sel = i == p.sel_channel
            pygame.draw.rect(surface, (22, 26, 30), (x, top, bar_w, bar_h))
            inside = abs(val - target) <= tol
            fill_h = int(val / 100.0 * bar_h)
            col = (110, 220, 140) if (inside and ok_bal) else ((235, 200, 90) if inside else (225, 120, 90))
            pygame.draw.rect(surface, col, (x, base_y - fill_h, bar_w, fill_h))
            border = (255, 235, 150) if sel else (86, 96, 108)
            pygame.draw.rect(surface, border, (x - 2, top - 2, bar_w + 4, bar_h + 4), 2 if sel else 1)
            label = self.font.render("A" if i == 0 else "B", True,
                                     (255, 238, 160) if sel else (190, 200, 210))
            surface.blit(label, label.get_rect(center=(x + bar_w // 2, top - 20)))
            v = self.font_small.render(f"{val:.0f}", True, col)
            surface.blit(v, v.get_rect(center=(x + bar_w // 2, base_y + 16)))
        # 中线刻度
        for k in range(0, 101, 25):
            yy = base_y - int(k / 100.0 * bar_h)
            pygame.draw.line(surface, (60, 68, 78), (cx - 126, yy), (cx + 84, yy), 1)

        surface.blit(self.font_small.render(
            f"目标 {target:.0f}±{tol:.0f}   压差 {diff:.0f} / 允许 {bal:.0f}",
            True, (200, 210, 220) if ok_bal else (240, 140, 110)),
            (cx - 120, cy + bar_h // 2 + 34))
        surface.blit(self.font_small.render(
            "↑↓ 切换通道 | ←/→ 调节压力 | Enter 确认", True, (150, 160, 170)),
            (cx - 140, cy + bar_h // 2 + 58))

    def _draw_keypad(self, surface, p, cx, cy):
        code = p.solution.get("code", [])
        # 已输入
        disp = "".join(str(d) for d in p.input_code)
        disp += "·" * (len(code) - len(p.input_code))
        t = self.font.render(disp, True, (255, 220, 120))
        surface.blit(t, t.get_rect(center=(cx, cy - 40)))
        # 数字键盘
        for i in range(10):
            col = i % 3
            row = i // 3
            bx = cx - 90 + col * 60
            by = cy - 5 + row * 46
            pygame.draw.rect(surface, (40, 46, 54), (bx, by, 48, 40))
            pygame.draw.rect(surface, (90, 100, 110), (bx, by, 48, 40), 1)
            n = self.font_small.render(str(i), True, (210, 220, 230))
            surface.blit(n, n.get_rect(center=(bx + 24, by + 20)))
        surface.blit(self.font_small.render(f"输入 {len(code)} 位授权码 | Enter 确认 | Backspace 删除 | C 刷卡",
                                            True, (150, 160, 170)),
                     (cx - 170, cy + 160))
        if p.requires:
            item = self.game.inventory.item_defs.get(p.requires)
            name = item.name if item else p.requires
            has = self.game.inventory.has(p.requires)
            surface.blit(self.font_small.render(f"需要：{name} {'●' if has else '○'}",
                                                True, (140, 230, 150) if has else (230, 120, 120)),
                         (cx - 40, cy + 182))

    # ------------------------------------------------------ 反应堆界面（M12）
    def _draw_reactor(self, surface):
        """反应堆界面（两种形态）：
        - 控制面板模式（console）：上半观察窗全景 + 下半四段式长控制面板（可操作）；
        - 查看模式（观察窗按 E / K 键）：观察窗视图 + 系统总览（只读）；
        - 关机序列启动后：观察窗 + 6 阶段列表。"""
        g = self.game
        r = g.reactor
        cx = g.sw // 2
        title = self.font_title.render(r.cfg.get("title", "反应堆紧急控制"), True, (238, 205, 165))
        surface.blit(title, title.get_rect(center=(cx, 24)))

        if self.coolant_room:
            surface.blit(self.font_small.render(
                "拖动拉杆调节流量 · 点击开关启停泵 · Esc 离开",
                True, (150, 165, 180)), (cx - 240, 52))
            win, panel = self._coolant_rects()
            self._draw_coolant_room(surface, win, r)
            self._draw_coolant_sections(surface, panel, r)
        elif self.reactor_console:
            surface.blit(self.font_small.render(
                "拖动拉杆调节强度 · 点击开关切换 · 紧急窗口内按 E 紧急停堆 · 降到 400°C 自动关机 · Esc 离开",
                True, (150, 165, 180)), (cx - 280, 52))
            win, panel = self._console_rects()
            if self.hbm_skin:
                self._draw_hbm_console(surface, win, r)
            else:
                self._draw_chamber_shaken(surface, win, r)
            self._draw_sections(surface, panel, r)
        else:
            if r.finished:
                tip, tcol = "反应堆已安全停堆 · 危机解除", (150, 235, 170)
            else:
                tip, tcol = "只读视图 · 操作需在控制室靠近长控制面板按 E   Esc 离开", (232, 172, 92)
            surface.blit(self.font_small.render(tip, True, tcol), (cx - 244, 52))
            win = pygame.Rect(44, 76, int(g.sw * 0.48), int(g.sh * 0.70))
            self._draw_chamber_shaken(surface, win, r)
            panel = self._stage_panel_rect()
            self._draw_overview(surface, panel, r)

        # 引爆瞬间的全屏闪白（最后叠加，压在所有界面元素之上）
        self._draw_blast_flash(surface, r)

        if self.message_timer > 0:
            surface.blit(self.font_small.render(self.message, True, (255, 196, 130)),
                         (44, g.sh - 58))
        surface.blit(self.font_small.render("Esc 离开", True, (130, 140, 150)),
                     (g.sw - 110, g.sh - 34))

    # ------------------------------------------------------ 系统总览（查看模式右侧）
    def _draw_overview(self, surface, panel, r):
        self._metal_panel(surface, panel, accent=(96, 110, 126))
        pygame.draw.line(surface, (70, 78, 92), (panel.x + 12, panel.y + 34),
                         (panel.right - 12, panel.y + 34), 1)
        pygame.draw.line(surface, (32, 36, 44), (panel.x + 12, panel.y + 35),
                         (panel.right - 12, panel.y + 35), 1)
        surface.blit(self.font.render("系统总览 · OVERVIEW", True, (214, 220, 228)),
                     (panel.x + 16, panel.y + 9))
        # 标题右侧的状态灯：稳定绿 / 报警橙红，一眼看出当前有没有事
        _st0, _ = r.temp_state()
        led = {"stable": (112, 236, 142), "cold": (120, 190, 255),
               "overheat": (250, 200, 110), "alarm": (255, 150, 70),
               "critical": (255, 96, 72)}.get(_st0, (150, 160, 172))
        self._led(surface, panel.right - 22, panel.y + 20, True, led, 4)
        st, st_txt = r.temp_state()
        state_col = {"stable": (140, 230, 170), "overheat": (250, 200, 110), "alarm": (255, 158, 80),
                     "critical": (255, 110, 80), "cold": (150, 200, 240)}.get(st, (200, 210, 220))
        x0, w = panel.x + 16, panel.width - 32
        oy = panel.y + 52
        surface.blit(self.font.render(f"堆芯温度 {r.temperature:.0f}°C", True, state_col), (x0, oy))
        surface.blit(self.font_small.render(f"[{st_txt}]", True, state_col), (x0 + 220, oy + 5))
        oy += 34
        surface.blit(self.font_small.render("护盾耐久", True, (186, 200, 214)), (x0, oy))
        sh = pygame.Rect(x0 + 92, oy + 2, max(80, w - 170), 14)
        pygame.draw.rect(surface, (22, 26, 32), sh, border_radius=3)
        sfrac = max(0.0, min(1.0, r.shield / max(1.0, float(r.thermal.get("shield_max", 100)))))
        pygame.draw.rect(surface, (120, 220, 240) if sfrac > 0.4 else (240, 150, 90),
                         (sh.x, sh.y, int(sh.width * sfrac), sh.height), border_radius=3)
        pygame.draw.rect(surface, (96, 108, 122), sh, 1, border_radius=3)
        surface.blit(self.font_small.render(f"{r.shield:.0f}%", True, (210, 220, 232)),
                     (sh.right + 6, oy))
        oy += 30
        net = r.net_rate()
        surface.blit(self.font_small.render(
            f"温度变化 {net:+.1f}°C/s（功率发热 {r.heat_rate():.0f} · 散热 {r.cooling_rate():.1f}）",
            True, (140, 230, 170) if net < 0 else (250, 150, 110)), (x0, oy))
        oy += 28
        surface.blit(self.font_small.render(
            f"冷却回路 {sum(r.sls) * 100:.0f}%   风扇 {sum(r.fans) * 100:.0f}%   "
            f"冷却液 {self._coolant_pct(r):.0f}%   泵 {r.pump_output():.0f}%",
            True, (176, 190, 204)), (x0, oy))
        oy += 22
        surface.blit(self.font_small.render(
            f"控制棒功率：可控 {r.pl_controllable_count()} 台 / 锁死 {r.pl_locked_count()} 台"
            + ("（含冷却液室 2 泵）" if r.pump_output() > 0 else "（去冷却液室可额外降温）"),
            True, (200, 186, 150)), (x0, oy))
        oy += 34
        if r.meltdown:
            surface.blit(self.font.render(f"※ 临界 · 熔毁 {r.meltdown_timer:.0f}s", True,
                                          (255, 96, 72)), (x0, oy))
            surface.blit(self.font_small.render(
                "立刻前往下水道逃生点", True, (255, 200, 120)), (x0 + 176, oy + 5))
        elif r.finished:
            surface.blit(self.font.render("反应堆已安全停堆 · 危机解除", True, (140, 235, 170)),
                         (x0, oy))
        elif r.pl_destroyed:
            surface.blit(self.font_small.render(
                f"控制棒已全插入（紧急停堆，热源清零）—— 把温度压到 {r.shutdown_temp:.0f}°C 即自动关机",
                True, (180, 220, 200)), (x0, oy + 4))
        else:
            surface.blit(self.font_small.render(
                "控制棒手动释放失效：护盾破裂后须在控制台手动引爆（紧急关机窗口 320s）",
                True, (200, 150, 120)), (x0, oy + 4))
        self._draw_trend(surface, panel, r)

    def _draw_trend(self, surface, panel, r):
        """温度趋势：网格 + 折线 + 阈值线 + 刻度，把总览下半屏的空洞填掉。"""
        box = pygame.Rect(panel.x + 16, panel.bottom - 146, panel.width - 32, 134)
        if box.height < 56 or box.y < panel.y + 120:
            return
        self._inset_panel(surface, box, radius=5, fill=(14, 16, 20))
        surface.blit(self.font_small.render("堆芯温度趋势 · 近 18s", True, (150, 164, 180)),
                     (box.x + 10, box.y + 5))
        plot = pygame.Rect(box.x + 46, box.y + 26, box.width - 58, box.height - 36)
        if plot.height < 20 or plot.width < 40:
            return
        data = list(self._temp_hist)
        vals = data + [float(r.temperature), float(r.thermal.get("stable_max", 6000) or 0)]
        hi = max(max(vals), 1.0)
        lo = min(min(vals), 0.0)
        span = max(1.0, hi - lo)
        # 网格
        for k in range(1, 4):
            gy = plot.y + plot.height * k // 4
            pygame.draw.line(surface, (30, 34, 42), (plot.x, gy), (plot.right, gy), 1)
        # 报警阈值线
        for key, col in (("alarm_temp", (240, 140, 70)), ("stable_max", (94, 200, 140))):
            lv = float(r.thermal.get(key, 0) or 0)
            if lv <= 0:
                continue
            gy = plot.bottom - int(plot.height * (lv - lo) / span)
            if not (plot.y <= gy <= plot.bottom):
                continue
            for gx in range(plot.x, plot.right, 6):
                pygame.draw.line(surface, col, (gx, gy), (min(plot.right, gx + 3), gy), 1)
        # 折线
        if len(data) >= 2:
            pts = []
            n = len(data)
            for i, v in enumerate(data):
                px = plot.x + int(plot.width * i / max(1, n - 1))
                py = plot.bottom - int(plot.height * (v - lo) / span)
                pts.append((px, max(plot.y, min(plot.bottom, py))))
            pygame.draw.lines(surface, (120, 220, 250), False, pts, 2)
            pygame.draw.circle(surface, (220, 248, 255), pts[-1], 3)
        # 纵轴刻度
        for k in range(5):
            v = lo + span * (4 - k) / 4.0
            surface.blit(self.font_small.render(f"{v:.0f}", True, (120, 132, 146)),
                         (box.x + 6, plot.y + plot.height * k // 4 - 7))

    @staticmethod
    def _coolant_pct(r):
        """冷却液总输出百分比（已开启回路的流量和 / 回路数）。"""
        if not r.coolant_loops:
            return 0.0
        return sum(l["level"] for l in r.coolant_loops if l["on"]) / len(r.coolant_loops) * 100

    # ------------------------------------------------------ 四段式长控制面板
    def _w(self, key):
        """按 key 取本帧控件几何。"""
        for w in self._widgets:
            if w["key"] == key:
                return w
        return None

    # ------------------------------------------------------ 四段式长控制面板
    def _draw_sections(self, surface, panel, r):
        self._metal_panel(surface, panel,
                          accent=(255, 96, 74) if r.meltdown else (104, 112, 124),
                          seams=True)
        n = 4
        cw = (panel.width - 8) // n
        titles = ("① STATUS · 关机状态", "② RODS · 控制棒/冷却",
                  "③ COOLANT · 冷却液 ×2", "④ FAN · 散热风扇 ×3")
        for i in range(n):
            col = pygame.Rect(panel.x + 4 + i * cw, panel.y + 4, cw - 8, panel.height - 8)
            self._inset_panel(surface, col, led=(110, 216, 255) if i == 1 else None)
            inner = pygame.Rect(col.x + 6, col.y + 28, col.width - 12, col.height - 34)
            pygame.draw.rect(surface, (13, 15, 18), inner, border_radius=5)
            pygame.draw.rect(surface, (34, 38, 44), inner, 1, border_radius=5)
            surface.blit(self.font_small.render(titles[i], True, (204, 214, 226)),
                         (col.x + 12, col.y + 7))
        self._sec_status(surface, r)
        self._sec_laser(surface, r)
        self._sec_coolant(surface, r)
        self._sec_fans(surface, r)
        # 段②底部：控制棒可控 / 锁死汇总
        col2 = pygame.Rect(panel.x + 4 + cw, panel.y + 4, cw - 8, panel.height - 8)
        surface.blit(self.font_small.render(
            f"可控 {r.pl_controllable_count()} 台 · 锁死 {r.pl_locked_count()} 台",
            True, (206, 194, 152)), (col2.x + 12, col2.bottom - 34))

    # ------------------------------------------------------ 冷却液室面板（泵 1 / 泵 2）
    def _draw_coolant_room(self, surface, rect, r):
        """冷却液室：泵房（涡壳 + 叶轮 + 电机）+ 主管路 + 储液罐，横贯整个窗口。"""
        t = self._anim_t
        self._metal_panel(surface, rect, accent=(96, 152, 182))
        surface.blit(self.font_small.render("冷却液室 · COOLANT ROOM", True, (204, 228, 244)),
                     (rect.x + 18, rect.y + 9))

        body = pygame.Rect(rect.x + 12, rect.y + 28, rect.width - 24, rect.height - 56)
        # 舱底：深色 + 地板格栅 + 底部警示条
        pygame.draw.rect(surface, (12, 15, 20), body, border_radius=5)
        for gx in range(body.x + 8, body.right - 8, 26):
            pygame.draw.line(surface, (18, 22, 29), (gx, body.y + 6), (gx, body.bottom - 8), 1)
        pygame.draw.line(surface, (26, 31, 40), (body.x + 6, body.bottom - 6),
                         (body.right - 6, body.bottom - 6), 1)

        trunk_y = body.centery + 6
        tank_w, tank_h = 78, 96
        tank = pygame.Rect(body.right - tank_w - 92, body.centery - tank_h // 2, tank_w, tank_h)

        # ---- 主管路：两条平行管壁 + 内部流动光点 ----
        px0 = body.x + 26
        px1 = tank.x
        pygame.draw.line(surface, (44, 62, 74), (px0, trunk_y), (px1, trunk_y), 9)
        pygame.draw.line(surface, (30, 44, 56), (px0, trunk_y), (px1, trunk_y), 5)
        pygame.draw.line(surface, (74, 104, 124), (px0, trunk_y - 4), (px1, trunk_y - 4), 1)
        flow = r.pump_output() / 100.0
        if flow > 0.02:
            for k in range(9):
                fx_ = px0 + ((t * 120 * flow + k * 66) % max(1, px1 - px0))
                pygame.draw.circle(surface, (108, 206, 246), (int(fx_), trunk_y), 2)
                pygame.draw.circle(surface, (196, 240, 255), (int(fx_), trunk_y), 1)

        # ---- 泵房：涡壳 + 叶轮 + 电机 ----
        for i in range(r.pump_count):
            p = r.pumps[i]
            on = p["on"]
            cx = body.x + 88 + i * 132
            cy = trunk_y
            # 电机（左侧方块 + 散热片）
            mrect = pygame.Rect(cx - 62, cy - 20, 46, 40)
            pygame.draw.rect(surface, (34, 38, 46), mrect, border_radius=4)
            pygame.draw.rect(surface, (62, 70, 82), mrect, 1, border_radius=4)
            for gy in range(mrect.y + 5, mrect.bottom - 4, 5):
                pygame.draw.line(surface, (24, 28, 34), (mrect.x + 4, gy),
                                 (mrect.right - 4, gy), 1)
            # 涡壳：同心圆 + 6 颗螺栓
            pygame.draw.circle(surface, (40, 46, 56), (cx, cy), 27)
            pygame.draw.circle(surface, (86, 98, 114), (cx, cy), 27, 2)
            pygame.draw.circle(surface, (24, 28, 34), (cx, cy), 21)
            for b in range(6):
                ba = math.tau * b / 6 + 0.3
                pygame.draw.circle(surface, (96, 108, 124),
                                   (int(cx + math.cos(ba) * 24), int(cy + math.sin(ba) * 24)), 1)
            # 叶轮：5 片弯叶
            spin = t * (7.2 if on else 0.4)
            col_imp = (140, 240, 178) if on else (86, 92, 102)
            for k in range(5):
                a0 = spin + k * math.tau / 5
                pts = [(cx + math.cos(a0) * 4, cy + math.sin(a0) * 4),
                       (cx + math.cos(a0 + 0.5) * 19, cy + math.sin(a0 + 0.5) * 19),
                       (cx + math.cos(a0 + 0.9) * 17, cy + math.sin(a0 + 0.9) * 17),
                       (cx + math.cos(a0 + 0.35) * 5, cy + math.sin(a0 + 0.35) * 5)]
                pygame.draw.polygon(surface, col_imp, pts)
            pygame.draw.circle(surface, (30, 34, 42), (cx, cy), 5)
            pygame.draw.circle(surface, (110, 120, 136), (cx, cy), 5, 1)
            # 泵体到主管路的竖直短管
            pygame.draw.line(surface, (52, 72, 86), (cx + 20, cy - 16), (cx + 20, trunk_y - 6), 6)
            # 标签 + 状态
            surface.blit(self.font_small.render(f"泵 {i + 1}", True, (208, 224, 240)),
                         (cx - 34, cy - 46))
            self._led(surface, cx + 40, cy - 42, on, (112, 236, 142), 3)
            surface.blit(self.font_small.render(f"{p['level'] * 100:.0f}%", True,
                                                (150, 220, 180) if on else (150, 158, 168)),
                         (cx - 10, cy + 32))

        # ---- 储液罐：圆柱 + 液位 + 气泡 ----
        lvl = max(0.0, min(1.0, sum(p["level"] for p in r.pumps if p["on"])
                           / max(1, r.pump_count)))
        pygame.draw.rect(surface, (16, 20, 26), tank, border_radius=9)
        pygame.draw.rect(surface, (96, 148, 176), tank, 2, border_radius=9)
        inner = tank.inflate(-8, -8)
        fh = int(inner.height * lvl)
        if fh > 1:
            liquid = pygame.Surface((inner.width, fh), pygame.SRCALPHA)
            for y in range(fh):
                f = y / max(1.0, fh - 1.0)
                c = (int(34 + 30 * f), int(96 + 60 * f), int(148 + 60 * f))
                pygame.draw.line(liquid, (*c, 235), (0, y), (inner.width, y))
            surface.blit(liquid, (inner.x, inner.bottom - fh))
            pygame.draw.line(surface, (176, 232, 255), (inner.x, inner.bottom - fh),
                             (inner.right, inner.bottom - fh), 2)
            rnd = random.Random(int(t * 3))
            for _ in range(6):
                by = inner.bottom - int(rnd.uniform(4, max(5, fh)))
                bx = inner.x + rnd.randint(4, max(5, inner.width - 4))
                pygame.draw.circle(surface, (200, 240, 255), (bx, by), 1)
        for k in range(1, 5):
            gy = inner.y + inner.height * k // 5
            pygame.draw.line(surface, (40, 58, 70), (inner.x, gy), (inner.x + 6, gy), 1)
            pygame.draw.line(surface, (40, 58, 70), (inner.right - 6, gy), (inner.right, gy), 1)
        surface.blit(self.font_small.render("冷却液罐", True, (188, 214, 232)),
                     (tank.x - 4, tank.y - 17))
        pc = self.font.render(f"{lvl * 100:.0f}%", True, (168, 228, 250))
        surface.blit(pc, pc.get_rect(center=(tank.centerx, tank.centery)))

        # ---- 罐 → 堆芯 出液管 ----
        ex0 = tank.right
        pygame.draw.line(surface, (44, 62, 74), (ex0, trunk_y), (body.right - 8, trunk_y), 9)
        pygame.draw.line(surface, (30, 44, 56), (ex0, trunk_y), (body.right - 8, trunk_y), 5)
        arrow = body.right - 34
        pygame.draw.polygon(surface, (120, 200, 236),
                            [(arrow - 8, trunk_y - 5), (arrow, trunk_y), (arrow - 8, trunk_y + 5)])
        surface.blit(self.font_small.render("堆芯", True, (160, 196, 218)),
                     (body.right - 40, trunk_y - 20))

        net = r.net_rate()
        surface.blit(self.font_small.render(
            f"当前净率 {net:+.1f}°C/s    泵输出 {r.pump_output():.0f}%",
            True, (140, 230, 170) if net < 0 else (250, 150, 110)),
            (rect.x + 18, rect.bottom - 24))

    def _pipe(self, surface, a, b):
        pygame.draw.line(surface, (48, 66, 80), a, b, 6)
        pygame.draw.line(surface, (96, 150, 178), a, b, 2)

    def _draw_coolant_sections(self, surface, panel, r):
        t = self._anim_t
        self._metal_panel(surface, panel, accent=(108, 152, 178))
        surface.blit(self.font_small.render(
            "冷却液泵控制面板 · 默认全关 —— 手动开启后为堆芯降温（独立于控制室冷却液）",
            True, (174, 194, 212)), (panel.x + 18, panel.y + 10))
        body = pygame.Rect(panel.x + 10, panel.y + 34, panel.width - 20, panel.height - 44)
        n = max(1, r.pump_count)
        cw = (body.width - (n - 1) * 14) // n
        for i in range(n):
            col = pygame.Rect(body.x + i * (cw + 14), body.y, cw, body.height)
            self._pump_column(surface, col, i, r, t)

    def _pump_column(self, surface, col, i, r, t):
        """单台泵的控制卡：涡壳剖面 + 叶轮 + 转速/流量读数 + 竖直流量拉杆 + 电源开关。"""
        p = r.pumps[i]
        on = p["on"]
        accent = (110, 236, 142) if on else (96, 104, 116)
        self._inset_panel(surface, col, radius=8, led=accent)
        surface.blit(self.font.render(f"冷却液泵 {i + 1}", True, (216, 228, 242)),
                     (col.x + 16, col.y + 11))
        surface.blit(self.font_small.render("运行中" if on else "已停止", True,
                                            (130, 240, 160) if on else (200, 134, 116)),
                     (col.x + 18, col.y + 38))
        # 分隔线
        pygame.draw.line(surface, (44, 50, 60), (col.x + 14, col.y + 60),
                         (col.right - 14, col.y + 60), 1)

        # ---- 涡壳剖面（左）----
        cy = col.y + 60 + max(58, (col.height - 160) // 2)
        cx = col.x + 104
        rad = max(40, min(58, col.height // 5))
        pygame.draw.circle(surface, (22, 26, 32), (cx, cy), rad + 10)
        pygame.draw.circle(surface, (52, 60, 72), (cx, cy), rad + 10, 1)
        for b_ in range(8):
            ba = math.tau * b_ / 8 + 0.2
            pygame.draw.circle(surface, (44, 50, 60),
                               (int(cx + math.cos(ba) * (rad + 5)),
                                int(cy + math.sin(ba) * (rad + 5))), 2)
        pygame.draw.circle(surface, (34, 40, 50), (cx, cy), rad)
        pygame.draw.circle(surface, (86, 98, 114), (cx, cy), rad, 2)
        # 蜗道（螺旋）——一粗一细两条弧，叶轮看起来在壳里转
        rect = pygame.Rect(0, 0, (rad - 6) * 2, (rad - 6) * 2)
        rect.center = (cx, cy)
        try:
            pygame.draw.arc(surface, (56, 66, 80), rect, -0.5, math.pi * 1.45, 3)
        except Exception:
            pass
        # 叶轮
        spin = t * (7.2 if on else 0.35)
        imp = (146, 244, 182) if on else (84, 90, 100)
        rr_out = rad - 14
        for k in range(6):
            a0 = spin + k * math.tau / 6
            pts = [(cx + math.cos(a0) * 5, cy + math.sin(a0) * 5),
                   (cx + math.cos(a0 + 0.48) * rr_out, cy + math.sin(a0 + 0.48) * rr_out),
                   (cx + math.cos(a0 + 0.86) * (rr_out - 3),
                    cy + math.sin(a0 + 0.86) * (rr_out - 3)),
                   (cx + math.cos(a0 + 0.34) * 6, cy + math.sin(a0 + 0.34) * 6)]
            pygame.draw.polygon(surface, imp, pts)
            if on:
                pygame.draw.polygon(surface, (196, 255, 214), pts, 0)
        pygame.draw.circle(surface, (28, 32, 40), (cx, cy), 7)
        pygame.draw.circle(surface, (120, 130, 146), (cx, cy), 7, 1)
        # 运行时的旋转残影（一圈淡淡的环）
        if on:
            for k in range(2):
                rect = pygame.Rect(0, 0, (rr_out + k * 6) * 2, (rr_out + k * 6) * 2)
                rect.center = (cx, cy)
                try:
                    pygame.draw.arc(surface, (120, 220, 160, 60), rect,
                                    spin * 1.6 + k, spin * 1.6 + k + 2.2, 2)
                except Exception:
                    pass

        # ---- 读数（中）----
        tx = cx + rad + 28
        rpms = 1480 if on else 0
        rows = (("转速", f"{rpms} rpm", (168, 226, 190) if on else (150, 158, 170)),
                ("流量设定", f"{p['level'] * 100:.0f}%", (255, 214, 110)),
                ("扬程", f"{(p['level'] * 32):.0f} m" if on else "—",
                 (168, 226, 190) if on else (150, 158, 170)))
        ry = cy - 34
        for label, val, vc in rows:
            surface.blit(self.font_small.render(label, True, (140, 152, 166)), (tx, ry))
            surface.blit(self.font.render(val, True, vc), (tx + 82, ry - 3))
            ry += 30
        # 流量条：带刻度与百分比，替代原来那条几乎看不见的细线
        bar = pygame.Rect(tx, ry + 6, max(80, col.right - tx - 96), 14)
        self._well(surface, bar, radius=4)
        fw = int((bar.width - 6) * (0.7 if on else 0.02))
        if fw > 0:
            fc = (58, 150, 104) if on else (40, 46, 54)
            pygame.draw.rect(surface, fc, (bar.x + 3, bar.y + 3, fw, bar.height - 6),
                             border_radius=3)
            pygame.draw.line(surface, (130, 236, 172) if on else (70, 78, 90),
                             (bar.x + 3, bar.y + 4), (bar.x + 3 + fw, bar.y + 4), 1)
        for k in range(1, 4):
            gx = bar.x + 3 + (bar.width - 6) * k // 4
            pygame.draw.line(surface, (58, 62, 70), (gx, bar.y + 3), (gx, bar.bottom - 4), 1)
        surface.blit(self.font_small.render("流量", True, (140, 152, 166)),
                     (bar.x, bar.bottom + 4))

        # ---- 流量拉杆（右）----
        w = self._w(f"pump:{i}")
        if w:
            self._vslider(surface, w["track"], p["level"], True, self._ctrl_state(w))
            # 标签放拉杆左侧：100% 时把手顶在最上面，放上方会压住把手
            pct = self.font.render(f"{p['level'] * 100:.0f}%", True, (176, 208, 228))
            surface.blit(pct, pct.get_rect(topright=(w["track"].x - 10, w["track"].y + 2)))

        # ---- 电源开关（底部）----
        wsw = self._w(f"pump_on:{i}")
        if wsw:
            rect = wsw["rect"]
            state = self._ctrl_state(wsw)
            base = (30, 92, 56) if on else (86, 42, 42)
            if state == "hover":
                base = tuple(min(255, c + 30) for c in base)
            pygame.draw.rect(surface, (14, 16, 20), rect.move(0, 2), border_radius=7)
            pygame.draw.rect(surface, base, rect, border_radius=7)
            pygame.draw.rect(surface, (96, 224, 140) if on else (168, 92, 88),
                             rect, 1, border_radius=7)
            pygame.draw.rect(surface,
                             (255, 214, 110) if state in ("hover", "sel") else (60, 68, 80),
                             rect, 2 if state in ("hover", "sel") else 1, border_radius=7)
            label = "● 运行中" if on else "○ 已停止"
            s2 = self.font.render(label, True, (212, 250, 222) if on else (232, 192, 186))
            surface.blit(s2, s2.get_rect(center=(rect.centerx, rect.centery - 6)))
            tip = self.font_small.render("点击开关", True, (146, 156, 168))
            surface.blit(tip, tip.get_rect(center=(rect.centerx, rect.centery + 14)))

    # ------------------------------------------------------ 段 ①：紧急关机
    # ------------------------------------------------------ 段 ①：关机状态
    def _sec_status(self, surface, r):
        """段 ①：关机状态面板；紧急关机窗口内下方是「紧急停堆」大按钮。"""
        win, panel = self._console_rects()
        n = 4
        cw = (panel.width - 8) // n
        col = pygame.Rect(panel.x + 4, panel.y + 4, cw - 8, panel.height - 8)
        body = pygame.Rect(col.x + 10, col.y + 34, col.width - 20, col.height - 46)
        # 紧急窗口：底部留给引爆按钮
        if r.phase == "emergency":
            body = pygame.Rect(body.x, body.y, body.width, body.height - 86)
        accent = ((140, 235, 170) if r.finished else
                  (255, 120, 90) if r.meltdown else
                  (255, 178, 96) if r.phase == "emergency" else
                  (120, 240, 170) if r.pl_destroyed else (104, 112, 124))
        pygame.draw.rect(surface, (16, 19, 23), body, border_radius=6)
        pygame.draw.rect(surface, accent, body, 1, border_radius=6)

        y = body.y + 10
        surface.blit(self.font.render("关机状态", True, (222, 232, 240)), (body.x + 10, y))
        y += 30
        phase_txt = {"normal": "正常运行", "emergency": "紧急关机窗口",
                     "blast": "引爆降温中",
                     "shutdown": "关机程序执行中", "critical": "临界 · 熔毁边缘",
                     "resolved": "已停堆"}.get(r.phase, r.phase)
        surface.blit(self.font_small.render(f"阶段：{phase_txt}", True, accent),
                     (body.x + 10, y))
        y += 24

        temp = r.temperature
        ratio = max(0.0, min(1.0, (temp - 200.0) / 6800.0))
        st, _txt = r.temp_state()
        gcol = {"stable": (140, 230, 170), "overheat": (250, 200, 110),
                "alarm": (255, 158, 80), "critical": (255, 110, 80),
                "cold": (152, 202, 242)}.get(st, (200, 210, 220))
        surface.blit(self.font_small.render("堆芯温度", True, (170, 190, 204)),
                     (body.x + 10, y))
        gy = y + 62
        self._gauge(surface, (body.centerx, gy), 46, ratio, "", f"{temp:.0f}", gcol)
        y = gy + 74

        if r.pl_destroyed:
            target = float(getattr(r, "shutdown_temp", 400.0))
            base = max(target + 1.0, float(r.blast_from or temp))
            prog = max(0.0, min(1.0, (base - temp) / max(1.0, base - target)))
            bar = pygame.Rect(body.x + 10, y, body.width - 20, 10)
            pygame.draw.rect(surface, (22, 26, 30), bar, border_radius=4)
            pygame.draw.rect(surface, (120, 240, 170),
                             (bar.x, bar.y, int(bar.width * prog), bar.height),
                             border_radius=4)
            surface.blit(self.font_small.render(
                f"降温 {prog * 100:.0f}% → 额定值 {target:.0f}°C", True, (150, 220, 180)),
                (body.x + 10, y + 16))
            y += 40
            surface.blit(self.font_small.render(
                f"窗口剩余 {r.emergency_timer:.0f}s", True, (255, 196, 120)),
                (body.x + 10, y))
        elif r.phase == "emergency":
            surface.blit(self.font_small.render(
                f"引爆成功率 {r.emergency_chance() * 100:.0f}% · 失败 +400°C",
                True, (255, 200, 120)), (body.x + 10, y))
            y += 22
            surface.blit(self.font_small.render(
                f"窗口剩余 {r.emergency_timer:.0f}s · 超时即临界",
                True, (255, 196, 120)), (body.x + 10, y))
            y += 22
            surface.blit(self.font_small.render(
                "按 [E] 或下方按钮启动引爆手续", True, (168, 178, 190)),
                (body.x + 10, y))
        else:
            surface.blit(self.font_small.render("护盾耐久", True, (186, 200, 214)),
                         (body.x + 10, y))
            sh = pygame.Rect(body.x + 10, y + 20, body.width - 20, 12)
            pygame.draw.rect(surface, (22, 26, 32), sh, border_radius=3)
            sfrac = max(0.0, min(1.0, r.shield / max(1.0, float(r.thermal.get("shield_max", 100)))))
            pygame.draw.rect(surface, (120, 220, 240) if sfrac > 0.4 else (240, 150, 90),
                             (sh.x, sh.y, int(sh.width * sfrac), sh.height), border_radius=3)
            surface.blit(self.font_small.render(
                "护盾破裂后须手动紧急停堆 切断热源", True, (168, 178, 190)),
                (body.x + 10, y + 38))

        # 紧急关机窗口：把「紧急停堆」大按钮画在面板下方留出的空间里
        if r.phase == "emergency":
            w = self._w("emergency")
            if w:
                pulse = 0.5 + 0.5 * math.sin(self._anim_t * 6.0)
                self._big_button(surface, w["rect"], "紧急停堆 阵列", sub="[Enter / E]",
                                 state=self._ctrl_state(w), pulse=pulse,
                                 base=(92, 44, 40), hot=True)
                hz = pygame.Rect(w["rect"].x, w["rect"].bottom + 6,
                                 w["rect"].width, 6)
                self._hazard(surface, hz)

    def _sec_laser(self, surface, r):
        for i in range(r.sl_count):
            w = self._w(f"sl:{i}")
            if not w:
                continue
            tr = w["track"]
            lock = r.sl_overloaded
            self._hslider(surface, tr, r.sls[i], not lock,
                          self._ctrl_state(w) if not lock else "normal",
                          tint=(122, 206, 246))
            name = f"冷却-{i + 1}" + ("·过载" if lock else "")
            surface.blit(self.font_small.render(name, True, (178, 208, 234)),
                         (tr.x - 66, tr.y - 3))
            pct_col = (255, 200, 120) if lock else (152, 222, 248)
            v = self.font_small.render(f"{r.sls[i] * 100:.0f}%", True, pct_col)
            surface.blit(v, (tr.right + 6, tr.y - 3))
        for i in range(r.pl_count):
            w = self._w(f"pl:{i}")
            if not w:
                continue
            tr = w["track"]
            ctrl = bool(r.pl_controllable[i]) if i < len(r.pl_controllable) else False
            live = ctrl and not r.pl_destroyed
            surface.blit(self.font_small.render(f"棒{i + 1}", True, (226, 168, 148)),
                         (tr.x - 66, tr.y - 3))
            if live:
                self._hslider(surface, tr, r.pls[i], True, self._ctrl_state(w),
                              tint=(238, 128, 108))
                v = self.font_small.render(f"{r.pls[i] * 100:.0f}%", True, (255, 178, 152))
            else:
                self._well(surface, tr, radius=7)
                inner = tr.inflate(-6, -6)
                pygame.draw.rect(surface, (58, 30, 28),
                                 (inner.x, inner.y, int(inner.width * r.pls[i]), inner.height),
                                 border_radius=5)
                # 引爆是「一台接一台」的，逐台点亮状态文字以对上爆炸节拍
                beat = max(0.02, r.blast_beat_interval)
                blown = r.pl_destroyed and (not r.blast_seq or r.blast_time >= i * beat)
                tag = "已引爆" if blown else ("待引爆" if r.pl_destroyed else "失联")
                c = (150, 220, 170) if blown else ((255, 210, 130) if r.pl_destroyed else (236, 96, 84))
                v = self.font_small.render(tag, True, c)
            surface.blit(v, (tr.right + 6, tr.y - 3))

    # ------------------------------------------------------ 段 ③：冷却液 ×2
    def _sec_coolant(self, surface, r):
        for i in range(len(r.coolant_loops)):
            wtr = self._w(f"cool:{i}")
            wsw = self._w(f"cool_on:{i}")
            if not wtr:
                continue
            loop = r.coolant_loops[i]
            tr = wtr["track"]
            ok = r.coolant_available
            self._led(surface, tr.x + 7, tr.y - 24, bool(loop["on"]) and ok,
                      (112, 236, 142), 5)
            surface.blit(self.font_small.render(f"回路 {i + 1}", True, (208, 216, 228)),
                         (tr.x + 20, tr.y - 32))
            self._hslider(surface, tr, loop["level"], ok, self._ctrl_state(wtr),
                          tint=(122, 206, 246))
            if wsw:
                self._rocker(surface, wsw["rect"], bool(loop["on"]), ok,
                             self._ctrl_state(wsw))
            v = self.font_small.render(f"流量 {loop['level'] * 100:3.0f}%", True,
                                       (152, 222, 248) if ok else (112, 116, 122))
            surface.blit(v, (tr.x, tr.bottom + 4))
        if not r.coolant_available:
            w = self._w("cool:0")
            if w:
                tr = w["track"]
                surface.blit(self.font_small.render("冷却通道未修复", True, (240, 150, 110)),
                             (tr.x, tr.bottom + 26))
                surface.blit(self.font_small.render("解开「冷却管道阀门」后自动注入 50%",
                                                    True, (168, 154, 146)),
                             (tr.x, tr.bottom + 44))

    # ------------------------------------------------------ 段 ④：风扇 ×3
    def _sec_fans(self, surface, r):
        for i in range(r.fan_count):
            w = self._w(f"fan:{i}")
            if not w:
                continue
            tr = w["track"]
            on = r.fans[i] > 0.01
            self._fan_icon(surface, tr.x + 11, tr.y - 22, 12, 6.0 * r.fans[i] + 0.5,
                           self._anim_t, on)
            surface.blit(self.font_small.render(f"风扇 {i + 1}", True, (208, 216, 228)),
                         (tr.x + 28, tr.y - 30))
            self._hslider(surface, tr, r.fans[i], True, self._ctrl_state(w),
                          tint=(150, 214, 176))
            v = self.font_small.render(f"{r.fans[i] * 100:.0f}%", True, (170, 232, 192))
            surface.blit(v, (tr.x, tr.bottom + 3))
    # ------------------------------------------------------ 观察窗（科幻堆芯）
    def _core_tone(self, r, st):
        """按热工状态取堆芯主色 / 白热色（观察窗与控制棒驱动机构共用同一套色）。"""
        if r.meltdown:
            return (255, 84, 60), (255, 236, 220)
        if st == "critical":
            return (255, 122, 74), (255, 240, 224)
        if st == "alarm":
            return (255, 158, 76), (255, 244, 226)
        if st == "overheat":
            return (255, 206, 132), (255, 250, 236)
        if st == "cold":
            return (110, 168, 236), (228, 244, 255)
        return (196, 150, 255), (255, 246, 255)      # 稳定区：紫白辉光

    def _draw_hbm_console(self, surface, win, r):
        """用 HBM NTM 的真实 RBMK 控制台贴图绘制上半观察区（取代 DFC 风格）。"""
        try:
            from src.render.rbmk_console import RBMKConsole
        except ImportError:
            from render.rbmk_console import RBMKConsole
        if self._hbm_console is None:
            # 按窗口高度选缩放：控制台原始 244x172
            scale = max(1, min(3, int(win.height / 90)))
            self._hbm_console = RBMKConsole(scale)
        c = self._hbm_console
        cw, ch = c.size()
        # 左侧放控制台贴图，右侧留实时数据面板
        px = win.x + 8
        py = win.y + (win.height - ch) // 2
        pygame.draw.rect(surface, (6, 8, 12), win)
        az = c.draw(surface, px, py, core=self.rbmk_core, az5_open=self._hbm_az5_open)
        self._hbm_az5_rect = az
        core = self.rbmk_core
        # 右侧实时数据（HBM 方程运算结果）
        dx = px + cw + 16
        if dx + 200 < win.right:
            lines = [
                ("RBMK-1000 堆芯实时", (220, 235, 245)),
                ("燃料通道 %d  控制棒 %d" % (core.fuel_count(), core.control_count()), (150, 200, 220)),
                ("中子通量 %.0f" % core.total_flux, (255, 200, 120)),
                ("平均芯温 %.0f C" % core.avg_temp(), (255, 160, 120) if core.avg_temp() > 600 else (140, 230, 170)),
                ("氙毒 %.1f %%" % core.avg_xenon(), (190, 170, 235)),
                ("蒸汽 %s %.0f mB/s" % (core.steam_grade_name(), core.steam_total),
                 (170, 220, 245) if core.steam_total > 0 else (120, 140, 155)),
                ("累计产汽 %.0f mB" % core.total_steam(), (150, 200, 230)),
                ("模拟时间 %.0f s" % core.time, (140, 160, 175)),
                ("AЗ-5: %s" % ("已触发" if core.az5 else "待命"), (255, 120, 100) if core.az5 else (150, 170, 185)),
            ]
            yy = win.y + 30   # 避开顶部操作提示
            for txt, col in lines:
                surface.blit(self.font_small.render(txt, True, col), (dx, yy))
                yy += 20
            # 控制棒总插入度
            ctrls = [core.grid[i][j] for i in range(core.GRID) for j in range(core.GRID)
                     if core.grid[i][j] and core.grid[i][j].ctype in (2, 3)]
            if ctrls:
                ins = core.avg_control_level()
                pygame.draw.rect(surface, (40, 46, 54), (dx, yy + 4, 160, 10))
                pygame.draw.rect(surface, (120, 200, 255), (dx, yy + 4, int(160 * ins), 10))
                surface.blit(self.font_small.render("控制棒抽出 %.0f%%" % (ins * 100), True, (170, 190, 205)),
                             (dx, yy + 18))
                yy += 36
                for txt, col in (("壳温 %.0f C" % core.avg_hull_temp(), (230, 170, 130)),
                                 ("燃料富集 %.1f%%" % (core.avg_enrichment() * 100), (200, 210, 150))):
                    surface.blit(self.font_small.render(txt, True, col), (dx, yy))
                    yy += 18
        tip = "AЗ-5 紧急停堆 · 点击按钮（掀盖后再点）· Tab 切换视图"
        surface.blit(self.font_small.render(tip, True, (210, 170, 150)),
                     (win.x + 10, win.bottom - 18))

    def _draw_rbmk_core(self, surface, inner, cx, cy, core_r, heat, t):
        """RBMK 堆芯结构（换皮）：石墨砌体 + 垂直压力管 + 控制棒，画在发光球后面。"""
        half = int(core_r * 2.1)
        if half < 12:
            return
        a = 150
        pygame.draw.rect(surface, (34, 40, 46, a),
                         (cx - half, cy - int(half * 0.8), half * 2, int(half * 1.6)), 1)
        cols = 9
        gap = (half * 2 - 8) / cols
        for i in range(cols):
            px = int(cx - half + 4 + gap * (i + 0.5))
            top, bot = int(cy - half * 0.76), int(cy + half * 0.76)
            pygame.draw.line(surface, (58, 66, 76, a), (px, top), (px, bot), 2)
            d = abs(px - cx) / float(half)
            ga = int((60 + 50 * heat) * (1.0 - d * 0.6))
            if ga > 4:
                pygame.draw.line(surface, (255, 150, 90, ga), (px, top + 4), (px, bot - 4), 1)
            pygame.draw.rect(surface, (44, 52, 62, a), (px - 3, top - 8, 6, 7))
        for k in range(1, 5):
            yy = int(cy - half * 0.8 + half * 1.6 * k / 5.0)
            pygame.draw.line(surface, (36, 42, 50, 110), (cx - half, yy), (cx + half, yy), 1)

    def _draw_chamber(self, surface, rect, r):
        """反应堆观察窗：腔室底 → 控制棒驱动机构 → 体积光束 + 等离子堆芯（泛光）→ 玻璃 → 读数。

        这一型是裸芯堆：**没有反应堆外壳**（不画承压环 / 桁架 / 导轨），
        画面上只有悬在腔体里的一团等离子和打向它的光束。
        """
        t = self._anim_t
        st, st_txt = r.temp_state()
        tmin = float(r.thermal.get("stable_min", 200))
        tmax = max(float(r.thermal.get("bar_ref_temp", 12000)), r.temperature * 1.15)
        ratio = max(0.0, min(1.0, (r.temperature - tmin) / max(1.0, tmax - tmin)))
        core, hot = self._core_tone(r, st)
        fx = self._fx

        # 外框（带倒角与内阴影，像嵌进舱壁的玻璃窗）
        pygame.draw.rect(surface, (13, 15, 20), rect, border_radius=7)
        pygame.draw.rect(surface, (74, 86, 102), rect, 2, border_radius=7)
        pygame.draw.line(surface, (128, 144, 164), (rect.x + 8, rect.y + 2),
                         (rect.right - 8, rect.y + 2), 1)
        inner = rect.inflate(-18, -18)
        pygame.draw.rect(surface, (5, 7, 12), inner, border_radius=4)

        # ---------- 腔室底：竖渐变 + 体积尘雾 + 中心环境光 ----------
        fx.backdrop(surface, inner, t, core, ratio)

        # ---------- 控制棒驱动机构布局：4 组控制棒（对角）+ 2 台 SL（上下） ----------
        ccx, ccy = inner.centerx, inner.centery
        # 控制棒驱动机构落位：横向铺开，纵向必须留出机身长度，否则宽画幅下会被窗框切掉
        rx = inner.width * 0.40
        ry = max(44.0, min(inner.height * 0.375, inner.height * 0.5 - 44.0))
        pl_ang = (25, 155, 205, 335)     # 右下 / 左下 / 左上 / 右上
        sl_ang = (90, 270)               # 下 / 上
        emitters = []                    # (x, y, 朝堆芯角, kind, active, intensity)
        for i, deg in enumerate(pl_ang):
            a = math.radians(deg)
            emitters.append((ccx + math.cos(a) * rx, ccy + math.sin(a) * ry,
                             a + math.pi, "pl", not r.pl_destroyed,
                             0.0 if r.pl_destroyed else r.pls[i]))
        for i, deg in enumerate(sl_ang):
            a = math.radians(deg)
            emitters.append((ccx + math.cos(a) * rx, ccy + math.sin(a) * ry,
                             a + math.pi, "sl", r.sls[i] > 0.03, r.sls[i]))

        # 控制棒驱动机构先落金属，光束（加色层）再压上去 —— 喷口光晕正好盖住炮口
        for ex, ey, back, kind, active, inten in emitters:
            self._draw_emitter(surface, ex, ey, back, kind, active, t, inten, core, hot)

        # ---------- 光束（体积渐变 + 能量脉冲 + 喷口星芒） ----------
        # 堆芯半径：宽画幅要按高度给，只按短边算会让它在长窗里缩成一颗小豆
        unit = min(inner.width, inner.height)
        # 裸芯堆的构图全靠这颗球撑住：没有外壳兜边，半径要给得比带环版本更大
        core_r = max(14.0, min(inner.width * 0.095, inner.height * 0.26)
                     * (0.85 + 0.35 * ratio))
        beams = []
        for ex, ey, back, kind, active, inten in emitters:
            if not active:
                continue
            mask = 12.0
            nx = ex + math.cos(back) * mask
            ny = ey + math.sin(back) * mask
            if kind == "pl":
                beams.append((nx, ny, ccx, ccy, (255, 150, 84), 0.62 + 0.60 * inten,
                              max(7.0, unit * 0.048)))
            else:
                beams.append((nx, ny, ccx, ccy, (150, 210, 255), 0.46 + 0.50 * inten,
                              max(5.0, unit * 0.034)))

        # ---- RBMK 压力管堆芯结构（换皮 DFC→RBMK）：球后面画石墨砌体+垂直压力管 ----
        self._draw_rbmk_core(surface, inner, ccx, ccy, core_r, ratio, t)
        fx.draw_light(surface, inner, t, core, hot, beams, core_r,
                      heat=ratio, bloom_strength=0.72 + 0.28 * ratio,
                      core_gain=0.85 + 0.35 * ratio)

        # ---------- 浮尘（小而亮的十字光点，替代原来生硬的 "+"） ----------
        rnd = random.Random(int(t * 7))
        for _ in range(int(7 + 14 * ratio)):
            sx = rnd.randint(inner.x + 12, inner.right - 12)
            sy = rnd.randint(inner.y + 12, inner.bottom - 12)
            sz = rnd.choice((6, 8, 10))
            fl = fx.flare((255, 244, 226), sz)
            fl2 = fl.copy()
            fl2.fill((70, 70, 70), special_flags=pygame.BLEND_RGB_MULT)
            surface.blit(fl2, fl2.get_rect(center=(sx, sy)),
                         special_flags=pygame.BLEND_RGB_ADD)

        # 旋转警示灯
        self._draw_beacon(surface, inner, r, t, core)

        # 紧急停堆 的爆炸特效（4 台控制棒驱动机构接力炸开 + 冲击波 + 火花 + 堆芯闪爆）
        self._draw_blast_fx(surface, inner, emitters, r)

        # ---------- 玻璃 ----------
        fx.glass(surface, inner, t, core)
        surface.blit(self.font_small.render("观察窗 · 反应堆核心", True, (150, 175, 195)),
                     (rect.x + 16, rect.y + 7))
        for (bx, by) in ((rect.x + 8, rect.y + 8), (rect.right - 9, rect.y + 8),
                         (rect.x + 8, rect.bottom - 9), (rect.right - 9, rect.bottom - 9)):
            pygame.draw.circle(surface, (118, 130, 142), (bx, by), 2)

        # 底部读数
        pygame.draw.rect(surface, (8, 10, 16), (rect.x + 12, rect.bottom - 30,
                                                rect.width - 24, 22))
        pygame.draw.line(surface, (44, 52, 64), (rect.x + 12, rect.bottom - 30),
                         (rect.right - 12, rect.bottom - 30), 1)
        label = f"堆芯温度 {r.temperature:6.0f}°C   状态 {st_txt}   护盾 {r.shield:5.1f}%"
        surface.blit(self.font_small.render(label, True, (198, 212, 226)),
                     (rect.x + 18, rect.bottom - 26))

    # ------------------------------------------------------ 引爆特效
    def _draw_blast_fx(self, surface, inner, emitters, r):
        """紧急停堆 的爆炸演出：4 台控制棒驱动机构按节拍接力炸开（火球 / 冲击波 / 火花），
        随后堆芯补一次白热闪爆并留下扩散的烟尘。全部由 r.blast_time 驱动，无额外状态。"""
        t = r.blast_time
        if not r.blast_seq or t <= 0.0 or t > r.blast_fx_total:
            return
        w, h = inner.size
        add = pygame.Surface(inner.size)            # 黑底，加法混合（火球/火花过曝）
        add.fill((0, 0, 0))
        soft = pygame.Surface(inner.size, pygame.SRCALPHA)   # 常规混合（冲击波/烟尘）
        ox, oy = inner.x, inner.y
        delay = max(0.02, r.blast_beat_interval)

        for i, (ex, ey, back, kind, active, inten) in enumerate(emitters):
            if kind != "pl":
                continue
            age = t - i * delay
            if age <= 0.0 or age > 1.7:
                continue
            cx, cy = ex - ox, ey - oy
            p = min(1.0, age / 0.85)
            fade = max(0.0, 1.0 - p)
            # 火球：白心 → 橙红外壳，加法叠加（重叠处自然过曝）
            radius = 5 + 44 * (1.0 - (1.0 - p) ** 2.4)
            for rr in range(int(radius), 0, -2):
                fall = 1.0 - rr / max(1.0, radius)
                heat = (0.16 + 0.84 * fall ** 0.6) * (0.5 + 0.5 * fade)
                col = (int(255 * heat),
                       int((52 + 203 * fall ** 1.5) * heat),
                       int(150 * fall ** 3.5 * heat))
                pygame.draw.circle(add, tuple(min(255, v) for v in col), (int(cx), int(cy)), rr)
            # 冲击波环（快速扩散、变细变淡）
            if age < 0.9:
                q = age / 0.9
                rw = int(8 + 96 * q)
                wa = int(190 * (1.0 - q) ** 2.0)
                pygame.draw.circle(soft, (255, 232, 196, wa), (int(cx), int(cy)),
                                   rw, max(1, int(3 * (1.0 - q) + 1)))
            # 高速火花碎片
            rnd = random.Random(1000 + i * 37)
            for _ in range(22):
                ang = rnd.uniform(0.0, math.tau)
                spd = rnd.uniform(110.0, 380.0)
                sx, sy = cx + math.cos(ang) * spd * age, cy + math.sin(ang) * spd * age
                if not (0 <= sx < w and 0 <= sy < h):
                    continue
                ln = max(1.0, 7.0 * fade)
                k = int(255 * fade)
                pygame.draw.line(add, (k, int(k * 0.86), int(k * 0.55)),
                                 (int(sx), int(sy)),
                                 (int(sx - math.cos(ang) * ln), int(sy - math.sin(ang) * ln)), 2)

        # 堆芯闪爆：所有 PL 失效后堆芯整体过曝一次（锐利白心 + 橙红外壳，快速衰减）
        fa = t - (delay * max(1, r.pl_count - 1) + 0.10)
        if 0.0 <= fa < 0.9:
            k = (1.0 - fa / 0.9) ** 2.3
            gcx, gcy = inner.centerx - ox, inner.centery - oy
            rr = int(34 + 62 * min(1.0, fa / 0.22))
            for step in range(rr, 0, -2):
                fall = 1.0 - step / max(1.0, rr)
                heat = fall ** 1.7 * k
                col = (int(255 * heat),
                       int((60 + 195 * fall ** 1.3) * heat),
                       int(45 * fall ** 3.2 * heat))
                pygame.draw.circle(add, col, (gcx, gcy), step)
        # 扩散烟尘
        if 0.0 <= fa < 3.4:
            srnd = random.Random(77)
            for _ in range(16):
                ang = srnd.uniform(0.0, math.tau)
                dist = srnd.uniform(8.0, 62.0)
                rise = srnd.uniform(16.0, 58.0) * fa
                sx = inner.centerx - ox + math.cos(ang) * dist
                sy = inner.centery - oy + math.sin(ang) * dist - rise
                rad = int(9 + 24 * min(1.0, fa / 2.8) + srnd.uniform(0, 7))
                a = int(64 * max(0.0, 1.0 - fa / 3.4))
                pygame.draw.circle(soft, (56, 52, 50, a), (int(sx), int(sy)), rad)

        surface.blit(add, inner.topleft, special_flags=pygame.BLEND_RGB_ADD)
        surface.blit(soft, inner.topleft)

    def _draw_chamber_shaken(self, surface, rect, r):
        """引爆头 1.2 秒内让观察窗整体抖动（越靠后越弱）。"""
        t = r.blast_time
        amp = 0.0
        if r.blast_seq and 0.0 <= t < 1.2:
            amp = 7.0 * (1.0 - t / 1.2) ** 1.5
        if amp < 0.6:
            self._draw_chamber(surface, rect, r)
            return
        tmp = pygame.Surface(rect.size, pygame.SRCALPHA)
        self._draw_chamber(tmp, pygame.Rect(0, 0, rect.width, rect.height), r)
        dx = random.uniform(-amp, amp)
        dy = random.uniform(-amp, amp)
        surface.blit(tmp, (rect.x + dx, rect.y + dy))

    def _draw_blast_flash(self, surface, r):
        """全屏闪白：起爆瞬间的过曝，0.7 秒内衰减（强度刻意压低，避免糊掉整个界面）。"""
        t = r.blast_time
        if not r.blast_seq or t <= 0.0 or t > 0.7:
            return
        if t < 0.10:
            a = 0.42 * (t / 0.10)
        else:
            a = 0.42 * (1.0 - (t - 0.10) / 0.60) ** 2
        if a <= 0.01:
            return
        ov = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        ov.fill((255, 226, 186, int(255 * min(1.0, a))))
        surface.blit(ov, (0, 0))

    def _draw_emitter(self, surface, ex, ey, back_ang, kind, active, t, inten,
                      core=(196, 150, 255), hot=(255, 246, 255)):
        """控制棒驱动机构：螺栓底板 + 钢制机身（梯形）+ 散热鳍 + 发光观察窗 + 镜筒。

        机身走冷钢色、状态色只出现在灯带与镜片上 —— 整块橙色或棕色会读作「木箱」。
        """
        dx, dy = math.cos(back_ang), math.sin(back_ang)   # 指向堆芯
        px, py = -dy, dx                                   # 垂直
        if kind == "pl":
            tint = (255, 158, 96)
            steel, steel_hi = (58, 58, 64), (104, 106, 116)
        else:
            tint = (150, 216, 255)
            steel, steel_hi = (50, 56, 68), (96, 106, 122)
        if not active:
            tint = (74, 78, 86)
            steel, steel_hi = (40, 41, 46), (66, 68, 76)

        L = 30.0
        w_tail, w_nose = 12.0, 7.5
        bx, by = ex - dx * L, ey - dy * L

        # 底板：比机身宽一圈，四角有螺栓（说明它是装在舱壁上的）
        plate = [(bx + px * (w_tail + 5) + dx * 4, by + py * (w_tail + 5) + dy * 4),
                 (ex + px * (w_nose + 5), ey + py * (w_nose + 5)),
                 (ex - px * (w_nose + 5), ey - py * (w_nose + 5)),
                 (bx - px * (w_tail + 5) + dx * 4, by - py * (w_tail + 5) + dy * 4)]
        pygame.draw.polygon(surface, (30, 32, 38), plate)
        pygame.draw.polygon(surface, (54, 58, 68), plate, 1)
        for sgn in (1, -1):
            sbx = bx + px * (w_tail + 1) * sgn + dx * 2
            sby = by + py * (w_tail + 1) * sgn + dy * 2
            pygame.draw.circle(surface, (72, 76, 86), (int(sbx), int(sby)), 2)

        # 机身：梯形，上沿受光、下沿收暗
        quad = [(bx + px * w_tail, by + py * w_tail),
                (ex + px * w_nose, ey + py * w_nose),
                (ex - px * w_nose, ey - py * w_nose),
                (bx - px * w_tail, by - py * w_tail)]
        pygame.draw.polygon(surface, steel, quad)
        pygame.draw.polygon(surface, steel_hi, quad, 1)
        pygame.draw.line(surface, tuple(min(255, c + 22) for c in steel_hi),
                         (bx + px * w_tail, by + py * w_tail),
                         (ex + px * w_nose, ey + py * w_nose), 1)
        pygame.draw.line(surface, (22, 24, 28),
                         (bx - px * w_tail, by - py * w_tail),
                         (ex - px * w_nose, ey - py * w_nose), 1)

        # 状态灯带：沿机身中线一条（这是唯一的高饱和色，起指示作用）
        a0 = (bx + dx * 5, by + dy * 5)
        a1 = (ex - dx * 6, ey - dy * 6)
        if active:
            k = 0.55 + 0.45 * math.sin(t * 5.0 + ex * 0.11)
            pygame.draw.line(surface, tuple(int(c * (0.45 + 0.55 * k)) for c in tint),
                             a0, a1, 2)
        else:
            pygame.draw.line(surface, (36, 38, 44), a0, a1, 2)

        # 散热鳍
        for k in range(3):
            d = L * (0.26 + 0.22 * k)
            fx_, fy_ = ex - dx * d, ey - dy * d
            ww = w_tail + (w_nose - w_tail) * (1 - d / L)
            pygame.draw.line(surface, (26, 28, 32),
                             (fx_ + px * (ww + 2), fy_ + py * (ww + 2)),
                             (fx_ - px * (ww + 2), fy_ - py * (ww + 2)), 2)
            pygame.draw.line(surface, (76, 80, 90),
                             (fx_ + px * (ww + 2), fy_ + py * (ww + 2)),
                             (fx_ - px * (ww + 2), fy_ - py * (ww + 2)), 1)

        # 尾部散热口
        pygame.draw.line(surface, (20, 22, 26),
                         (bx + px * w_tail * 0.7, by + py * w_tail * 0.7),
                         (bx - px * w_tail * 0.7, by - py * w_tail * 0.7), 3)

        # 镜筒 + 镜片
        pygame.draw.circle(surface, (24, 26, 30), (int(ex), int(ey)), 8)
        pygame.draw.circle(surface, steel_hi, (int(ex), int(ey)), 8, 1)
        if active:
            iris = 5 if kind == "pl" else 4
            pygame.draw.circle(surface, tuple(int(c * 0.55) for c in tint),
                               (int(ex), int(ey)), iris)
            pygame.draw.circle(surface, hot, (int(ex), int(ey)), max(1, iris // 2))
        else:
            pygame.draw.circle(surface, (32, 34, 40), (int(ex), int(ey)), 5)
            rnd = random.Random(int(t * 7 + ex))
            if rnd.random() < 0.3:
                sx, sy = int(ex + rnd.randint(-5, 5)), int(ey + rnd.randint(-5, 5))
                pygame.draw.line(surface, (255, 208, 132), (sx - 2, sy), (sx + 2, sy), 1)
                pygame.draw.line(surface, (255, 208, 132), (sx, sy - 2), (sx, sy + 2), 1)

    def _draw_beacon(self, surface, inner, r, t, core):
        """旋转警示灯：带灯罩的红色灯泡 + 扇形光锥（过热/熔毁时加速加亮）。

        光锥按**低分辨率逐像素**算出（距离衰减 × 角向衰减），再放大回窗口 ——
        放大本身就是模糊。以前用几层多边形叠：多边形的边是硬直线，腔室空下来之后
        那块红三角直接读成「贴了一张红纸」，比不画还糟。
        """
        bx, by = inner.right - 34, inner.y + 30
        hot = (r.temperature > float(r.thermal.get("alarm_temp", 6200))) or r.meltdown
        spin = t * (6.2 if hot else 2.0)
        q = 6
        sw_, sh_ = max(8, inner.width // q), max(8, inner.height // q)
        cone = pygame.Surface((sw_, sh_), pygame.SRCALPHA)
        ccx, ccy = (bx - inner.x) / float(q), (by - inner.y) / float(q)
        base_a = 118 if hot else 44
        reach = min(inner.width, inner.height) * (0.66 if hot else 0.50) / float(q)
        spread = 0.30
        for y in range(sh_):
            dy = y + 0.5 - ccy
            for x in range(sw_):
                dx = x + 0.5 - ccx
                dist = math.hypot(dx, dy)
                if dist < 2.0 or dist > reach:
                    continue
                da = math.atan2(dy, dx) - spin
                da = (da + math.pi) % math.tau - math.pi
                if abs(da) >= spread:
                    continue
                fall = (1.0 - dist / reach) ** 1.7
                ang_f = (1.0 - abs(da) / spread) ** 1.4
                a = int(base_a * fall * ang_f)
                if a <= 1:
                    continue
                cone.set_at((x, y), (255, 88, 62, min(255, a)))
        surface.blit(pygame.transform.smoothscale(cone, inner.size), inner.topleft)
        lit = hot or int(spin * 1.6) % 2 == 0
        # 灯座 + 灯罩 + 灯泡
        pygame.draw.rect(surface, (30, 34, 40), (bx - 11, by - 12, 22, 24), border_radius=4)
        pygame.draw.rect(surface, (66, 72, 84), (bx - 11, by - 12, 22, 24), 1, border_radius=4)
        pygame.draw.circle(surface, (255, 78, 64) if lit else (108, 38, 36), (bx, by), 6)
        if lit:
            fx = self._fx
            g = fx.glow((255, 66, 52), 40, 2.0)
            gg = g.copy()
            gg.fill((150, 150, 150), special_flags=pygame.BLEND_RGB_MULT)
            surface.blit(gg, gg.get_rect(center=(bx, by)), special_flags=pygame.BLEND_RGB_ADD)
        pygame.draw.circle(surface, (255, 226, 214) if lit else (150, 96, 92), (bx, by), 2)
    # ====================================================== 拟物化绘制工具
    def _ctrl_state(self, w):
        """控件视觉状态：drag / hover / sel（键盘选中）/ normal。"""
        if self._dragging is not None and self._dragging.get("key") == w["key"]:
            return "drag"
        if self._hover_key == w["key"]:
            return "hover"
        rows = self._console_rows()
        if rows and not self.reactor_readonly:
            r = self.game.reactor
            cur = rows[r.sel_row % len(rows)]
            if tuple(w["action"]) == tuple(cur):
                return "sel"
        return "normal"

    def _brushed(self, size, accent):
        """拉丝金属底：竖向渐变 + 细拉丝 + 几道油污暗斑（按尺寸缓存）。"""
        key = ("brushed", size, tuple(accent))
        hit = self._tex.get(key)
        if hit is not None:
            return hit
        w, h = size
        base = pygame.Surface((w, h))
        # 竖向渐变：上亮下暗，金属才有「面朝上」的感觉
        col = pygame.Surface((1, max(2, h)))
        for y in range(max(2, h)):
            f = y / max(1.0, h - 1.0)
            v = int(52 - 16 * f)
            col.set_at((0, y), (v, v + 3, v + 8))
        base.blit(pygame.transform.scale(col, (w, h)), (0, 0))
        # 细拉丝（横向长纹理，随机明暗）
        rnd = random.Random(9137)
        for y in range(0, h, 3):
            a = rnd.randint(2, 6)
            c = 255 if rnd.random() < 0.5 else 0
            line = pygame.Surface((w, 1), pygame.SRCALPHA)
            line.fill((c, c, c, a))
            base.blit(line, (0, y))
        # 油污 / 磨损暗斑
        for _ in range(max(3, w * h // 26000)):
            bw = rnd.randint(40, 140)
            bh = rnd.randint(10, 40)
            spot = pygame.Surface((bw, bh), pygame.SRCALPHA)
            pygame.draw.ellipse(spot, (0, 0, 0, rnd.randint(14, 30)), (0, 0, bw, bh))
            base.blit(spot, (rnd.randint(-10, max(1, w - 10)),
                             rnd.randint(-4, max(1, h - 4))))
        # 顶部一条极淡的受光带
        hl = pygame.Surface((w, max(2, h // 5)), pygame.SRCALPHA)
        for y in range(hl.get_height()):
            a = int(16 * (1 - y / max(1, hl.get_height())))
            if a > 0:
                pygame.draw.line(hl, (200, 214, 236, a), (0, y), (w, y))
        base.blit(hl, (0, 0))
        if len(self._tex) > 12:
            self._tex.clear()
        self._tex[key] = base
        return base

    def _metal_panel(self, surface, rect, accent=None, radius=9, seams=False):
        """金属控制台面板：拉丝底 + 上沿高光 + 内凹描边 + 面板缝 + 四角螺丝。"""
        rect = pygame.Rect(rect)
        accent = accent or (98, 104, 114)
        tex = self._brushed(rect.size, accent)
        mask = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(),
                         border_radius=radius)
        body = tex.copy()
        body.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        surface.blit(body, rect.topleft)
        # 上沿受光 + 下沿暗边：面板才有厚度
        pygame.draw.line(surface, (104, 112, 124), (rect.x + radius, rect.y + 1),
                         (rect.right - radius, rect.y + 1), 1)
        pygame.draw.line(surface, (16, 18, 22), (rect.x + radius, rect.bottom - 2),
                         (rect.right - radius, rect.bottom - 2), 1)
        # 外框 + 内凹槽
        pygame.draw.rect(surface, accent, rect, 2, border_radius=radius)
        inner = rect.inflate(-10, -10)
        pygame.draw.rect(surface, (18, 20, 24), inner, 1,
                         border_radius=max(2, radius - 3))
        # 面板分缝（视觉上把面板切成几块拼起来的钢板）
        if seams and rect.width > 420:
            for k in range(1, 4):
                gx = rect.x + rect.width * k // 4
                pygame.draw.line(surface, (28, 31, 37), (gx, rect.y + 6), (gx, rect.bottom - 6), 1)
                pygame.draw.line(surface, (60, 65, 74), (gx + 1, rect.y + 6),
                                 (gx + 1, rect.bottom - 6), 1)
        for sx, sy in ((rect.x + 11, rect.y + 11), (rect.right - 12, rect.y + 11),
                       (rect.x + 11, rect.bottom - 12), (rect.right - 12, rect.bottom - 12)):
            self._screw(surface, sx, sy)

    def _screw(self, surface, cx, cy):
        pygame.draw.circle(surface, (146, 150, 156), (cx, cy), 3)
        pygame.draw.circle(surface, (72, 75, 81), (cx, cy), 3, 1)
        pygame.draw.line(surface, (96, 99, 105), (cx - 2, cy), (cx + 2, cy), 1)
        pygame.draw.line(surface, (96, 99, 105), (cx, cy - 2), (cx, cy + 2), 1)

    def _inset_panel(self, surface, rect, radius=7, led=None, fill=(30, 33, 39)):
        """内凹钢板：底 + 上沿暗缝（受光在下面）+ 下沿亮边 + 可选状态灯。"""
        rect = pygame.Rect(rect)
        pygame.draw.rect(surface, fill, rect, border_radius=radius)
        # 顶部内阴影（凹进去的东西，上沿是暗的）
        shade = pygame.Surface((rect.width, max(3, rect.height // 6)), pygame.SRCALPHA)
        for y in range(shade.get_height()):
            a = int(38 * (1 - y / max(1, shade.get_height())))
            if a > 0:
                pygame.draw.line(shade, (0, 0, 0, a), (0, y), (rect.width, y))
        surface.blit(shade, (rect.x, rect.y))
        pygame.draw.line(surface, (56, 62, 72), (rect.x + radius, rect.y + 1),
                         (rect.right - radius, rect.y + 1), 1)
        pygame.draw.line(surface, (72, 79, 90), (rect.x + radius, rect.bottom - 2),
                         (rect.right - radius, rect.bottom - 2), 1)
        pygame.draw.rect(surface, (58, 64, 74), rect, 1, border_radius=radius)
        if led is not None:
            self._led(surface, rect.right - 12, rect.y + 11, True, led, 3)

    def _well(self, surface, rect, radius=5, fill=(16, 18, 21)):
        """内凹槽（控件底座）。"""
        rect = pygame.Rect(rect)
        pygame.draw.rect(surface, fill, rect, border_radius=radius)
        pygame.draw.rect(surface, (58, 62, 70), rect, 1, border_radius=radius)
        pygame.draw.line(surface, (10, 11, 13), (rect.x + radius, rect.y + 1),
                         (rect.right - radius, rect.y + 1), 1)

    def _hazard(self, surface, rect, step=11, color=(198, 160, 52)):
        """黄黑警示斜纹。"""
        pygame.draw.rect(surface, (34, 32, 26), rect)
        prev = surface.get_clip()
        surface.set_clip(rect)
        for x in range(rect.x - rect.height, rect.right + rect.height, step * 2):
            pygame.draw.line(surface, color, (x, rect.bottom), (x + rect.height, rect.y), 4)
        surface.set_clip(prev)
        pygame.draw.rect(surface, (14, 15, 17), rect, 1)

    def _led(self, surface, cx, cy, on, color=(112, 236, 142), r=5):
        if on:
            for rr, aa in ((r + 6, 34), (r + 3, 62)):
                glow = pygame.Surface((rr * 2, rr * 2), pygame.SRCALPHA)
                pygame.draw.circle(glow, (*color, aa), (rr, rr), rr)
                surface.blit(glow, (cx - rr, cy - rr))
            pygame.draw.circle(surface, tuple(min(255, c + 70) for c in color), (cx, cy), r)
        else:
            pygame.draw.circle(surface, (56, 60, 66), (cx, cy), r)
        pygame.draw.circle(surface, (16, 18, 22), (cx, cy), r, 1)

    def _hslider(self, surface, track, ratio, enabled=True, state="normal",
                 tint=(122, 206, 146)):
        """水平拟物拉杆。"""
        ratio = max(0.0, min(1.0, ratio))
        self._well(surface, track, radius=7)
        inner = track.inflate(-6, -6)
        fw = int(inner.width * ratio)
        c = tint if enabled else (92, 96, 102)
        if fw > 0:
            pygame.draw.rect(surface, (c[0] // 3, c[1] // 3, c[2] // 3),
                             (inner.x, inner.y, max(2, fw), inner.height), border_radius=5)
            pygame.draw.rect(surface, c, (inner.x, inner.centery - 2, max(2, fw), 4))
        for k in range(1, 4):
            tx = inner.x + inner.width * k // 4
            pygame.draw.line(surface, (52, 56, 62), (tx, inner.y + 1), (tx, inner.bottom - 2), 1)
        hx = inner.x + int(inner.width * ratio)
        hw, hh = 15, track.height + 12
        handle = pygame.Rect(hx - hw // 2, track.centery - hh // 2, hw, hh)
        handle.clamp_ip(track.inflate(24, 24))
        body = (106, 110, 116) if not enabled else (198, 202, 210)
        if state == "drag":
            body = (255, 214, 110)
        elif state in ("hover", "sel"):
            body = (232, 236, 244)
        pygame.draw.rect(surface, body, handle, border_radius=4)
        pygame.draw.rect(surface, (34, 36, 40), handle, 1, border_radius=4)
        for gy in range(handle.y + 4, handle.bottom - 3, 4):
            pygame.draw.line(surface, (126, 130, 138), (handle.x + 3, gy), (handle.right - 3, gy), 1)
        if state in ("drag", "hover", "sel"):
            pygame.draw.rect(surface, (255, 214, 110), handle.inflate(6, 6), 1, border_radius=6)

    def _vslider(self, surface, track, ratio, enabled=True, state="normal"):
        """竖直拟物拉杆（顶 = 100%）。"""
        ratio = max(0.0, min(1.0, ratio))
        self._well(surface, track, radius=7)
        inner = track.inflate(-6, -6)
        fh = int(inner.height * ratio)
        c = (122, 206, 146) if enabled else (92, 96, 102)
        if fh > 0:
            pygame.draw.rect(surface, (c[0] // 3, c[1] // 3, c[2] // 3),
                             (inner.x, inner.bottom - fh, inner.width, max(2, fh)),
                             border_radius=5)
            pygame.draw.rect(surface, c, (inner.centerx - 2, inner.bottom - fh, 4, max(2, fh)))
        for k in range(1, 5):
            ty = inner.y + inner.height * k // 5
            pygame.draw.line(surface, (52, 56, 62), (inner.x + 1, ty), (inner.right - 2, ty), 1)
        hy = inner.bottom - int(inner.height * ratio)
        hw, hh = track.width + 14, 16
        handle = pygame.Rect(track.centerx - hw // 2, hy - hh // 2, hw, hh)
        handle.clamp_ip(track.inflate(24, 24))
        body = (106, 110, 116) if not enabled else (198, 202, 210)
        if state == "drag":
            body = (255, 214, 110)
        elif state in ("hover", "sel"):
            body = (232, 236, 244)
        pygame.draw.rect(surface, body, handle, border_radius=4)
        pygame.draw.rect(surface, (34, 36, 40), handle, 1, border_radius=4)
        pygame.draw.line(surface, (126, 130, 138), (handle.x + 3, handle.centery),
                         (handle.right - 3, handle.centery), 2)
        if state in ("drag", "hover", "sel"):
            pygame.draw.rect(surface, (255, 214, 110), handle.inflate(6, 6), 1, border_radius=6)

    def _rocker(self, surface, rect, on, enabled=True, state="normal"):
        """拨动开关（on 时滑块靠右、亮绿）。"""
        radius = rect.height // 2
        pygame.draw.rect(surface, (26, 29, 33), rect, border_radius=radius)
        pygame.draw.rect(surface, (16, 18, 21), rect.inflate(-4, -4), border_radius=max(2, radius - 2))
        kw = rect.width // 2
        kx = rect.right - kw - 2 if on else rect.x + 2
        kc = (112, 236, 142) if on else (152, 156, 164)
        if not enabled:
            kc = (94, 98, 104)
        elif state == "hover":
            kc = tuple(min(255, c + 26) for c in kc)
        knob = pygame.Rect(kx, rect.y + 2, kw, rect.height - 4)
        pygame.draw.rect(surface, kc, knob, border_radius=max(2, radius - 2))
        pygame.draw.rect(surface, (26, 28, 32), knob, 1, border_radius=max(2, radius - 2))
        if enabled and state in ("hover", "drag"):
            pygame.draw.rect(surface, (255, 214, 110), rect.inflate(5, 5), 1,
                             border_radius=radius + 2)

    def _big_button(self, surface, rect, label, sub=None, state="normal",
                    pulse=0.0, base=(150, 54, 48), hot=False):
        """拟物大按钮（顶面高光 + 投影 + 按下感）。"""
        col = base
        if hot:
            col = (int(190 + 55 * pulse), 58, 48)
        if state == "hover":
            col = tuple(min(255, c + 26) for c in col)
        pygame.draw.rect(surface, (24, 22, 22), rect.move(0, 3), border_radius=7)
        pygame.draw.rect(surface, col, rect, border_radius=7)
        pygame.draw.rect(surface, tuple(min(255, c + 46) for c in col),
                         pygame.Rect(rect.x + 4, rect.y + 3, rect.width - 8, max(4, rect.height // 3)),
                         border_radius=5)
        pygame.draw.rect(surface, (24, 20, 20), rect, 1, border_radius=7)
        if state in ("hover", "sel", "drag"):
            pygame.draw.rect(surface, (255, 214, 110), rect.inflate(6, 6), 2, border_radius=9)
        lab = self.font.render(label, True, (255, 236, 228))
        surface.blit(lab, lab.get_rect(center=(rect.centerx, rect.centery - (8 if sub else 0))))
        if sub:
            s = self.font_small.render(sub, True, (255, 196, 182))
            surface.blit(s, s.get_rect(center=(rect.centerx, rect.centery + 14)))

    def _gauge(self, surface, center, radius, ratio, title, value_txt, color):
        """圆形指针仪表盘（左下 → 顶部 → 右下）。"""
        cx, cy = center
        ratio = max(0.0, min(1.0, ratio))
        pygame.draw.circle(surface, (20, 22, 26), (cx, cy), radius)
        pygame.draw.circle(surface, (92, 98, 106), (cx, cy), radius, 2)
        pygame.draw.circle(surface, (52, 56, 62), (cx, cy), max(3, radius - 4), 1)

        def pt(ang_deg, rr):
            a = math.radians(ang_deg)
            return (cx + math.cos(a) * rr, cy - math.sin(a) * rr)

        for k in range(13):
            a = 225 - 270 * k / 12
            major = (k % 3 == 0)
            r1 = radius - 5
            r2 = r1 - (8 if major else 4)
            pygame.draw.line(surface, (168, 174, 182) if major else (108, 114, 122),
                             pt(a, r1), pt(a, r2), 2 if major else 1)
        for k in range(25):
            f = k / 24
            if f > ratio:
                break
            a0 = 225 - 270 * f
            pygame.draw.line(surface, color, pt(a0, radius - 10), pt(a0, radius - 15), 3)
        pa = 225 - 270 * ratio
        pygame.draw.line(surface, (240, 96, 78), (cx, cy), pt(pa, radius - 14), 3)
        pygame.draw.circle(surface, (204, 208, 216), (cx, cy), 4)
        pygame.draw.circle(surface, (40, 42, 46), (cx, cy), 4, 1)
        s = self.font_small.render(title, True, (176, 184, 194))
        surface.blit(s, s.get_rect(center=(cx, cy + radius - 20)))
        v = self.font.render(value_txt, True, color)
        surface.blit(v, v.get_rect(center=(cx, cy + radius + 14)))

    def _fan_icon(self, surface, cx, cy, r, speed, t, on):
        col = (126, 210, 156) if on else (92, 96, 102)
        for k in range(4):
            a = t * speed + k * math.tau / 4
            pygame.draw.line(surface, col, (cx, cy),
                             (cx + math.cos(a) * r, cy - math.sin(a) * r), 3)
        pygame.draw.circle(surface, (44, 48, 54), (cx, cy), 4)
        pygame.draw.circle(surface, (92, 98, 106), (cx, cy), r, 1)

    def _block(self, surface, x, y, w, h, title, selected):
        pygame.draw.rect(surface, (28, 32, 38), (x, y, w, h), border_radius=6)
        pygame.draw.rect(surface, (255, 214, 110) if selected else (78, 88, 100),
                         (x, y, w, h), 2, border_radius=6)
        surface.blit(self.font_small.render(title, True, (188, 200, 214)), (x + 8, y + 4))
        if selected:
            surface.blit(self.font_small.render("◆", True, (255, 214, 110)), (x + w - 20, y + 3))

    # ------------------------------------------------------ 6 阶段关闭序列


def _wrap(text, width):
    return [text[i:i + width] for i in range(0, max(1, len(text)), width)]

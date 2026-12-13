"""反应堆系统（v10）：PL/冷却 热工模型 + 「护盾破裂 → 手动引爆 → 降温 → 关机演出」危机链。

设计（全部虚构科幻设定，不对应任何现实核设施）：
  1. 危机自开局启动。4 台 控制棒功率中，每局随机 1~3 台「可控制」（默认 65%，
     可拉杆调节，下限 20%），其余「失联锁死」在 65% 不可调。
  2. 玩家的抵抗手段：2 台 冷却回路（拉杆拉高即降温）+ 控制室冷却液×2 路（须解谜恢复
     冷却通道）+ **冷却液室泵×2**（默认全关，须去冷却液室手动开启，独立于控制室冷却液）。
  3. **温度永远上涨**：开场 300°C 起，没有上限。冷却（冷却 / 风扇 / 冷却液 / 泵 / 降 PL）
     只能把上涨速度压下来，压不到 0 —— 净率下限是 `thermal.rise_floor`。
  4. 温度 > `shield_damage_temp` 后护盾持续掉落；**护盾归零**（不管怎么掉的）那一刻
     进入 **紧急关机窗口**（`emergency_window.duration`，默认 320 秒）——此时**不会**
     自动引爆，堆芯仍在升温，玩家必须赶回控制台**手动启动引爆手续**。
  5. **引爆手续**（`try_emergency_shutdown`，控制台按钮 / E 键）：4 组控制棒 过载引爆、
     热源清零；成功率 95% 起步、随窗口耗时递减（下限 5%），失败则温度 +400°C 惩罚。
     引爆后温度**不瞬间赋值**：先一次短促热冲击，随后交给散热自然回落。
  6. 温度降到**正常关机温度额定值**（`thermal.shutdown_temp`，默认 400°C）→
     系统自动完成关机 → 播 `SHUTDOWN_CINEMATIC`（两侧绿色 冷却回路对射 →
     5 秒后核心小爆炸 → 关机成功）→ phase = resolved。**全程无需再按任何键**。
  7. 窗口耗尽还没降到额定值 → **临界阶段**（120 秒）：核心膨胀演出 + 跑到下水道逃生点；
     跑掉即存活，没跑掉 → 熔毁演出 + 熔毁结局。

**手动 6 阶段关机序列已经删掉了**：引爆之后没有任何要按的「6 个阶段」，
唯一的操作是把温度压下来（拉高 冷却 / 风扇 / 冷却液、去冷却液室开泵）。

净变化率 = 升温（控制棒，含锁死台）− 降温（冷却 + 风扇 + 控制室冷却液 + 冷却液室泵 + 基础散热），
且结果恒 > 0（至少 `rise_floor`）；PL 引爆后热源归零，此时净率为负，温度自然回落。
"""

import random


class ReactorSystem:
    def __init__(self, config):
        self.config = config
        self.load(config)
        self.reset()

    # ------------------------------------------------------ 配置
    def load(self, config):
        self.cfg = config.get("reactor.json") or {}
        self.thermal = self.cfg.get("thermal", {})
        lz = self.cfg.get("lasers", {})
        # 控制棒功率：每局随机若干台可控制，其余锁死
        self.pl_count = int(lz.get("pl_count", 4))
        self.pl_default = float(lz.get("pl_default", 0.65))
        self.pl_full_heat = float(lz.get("pl_full_heat", 15.4))
        self.pl_min = float(lz.get("pl_min", 0.20))
        self.pl_step = float(lz.get("pl_step", 0.05))
        self.pl_controllable_min = int(lz.get("pl_controllable_min", 1))
        self.pl_controllable_max = int(lz.get("pl_controllable_max", 3))
        self.pl_failure_level = float(lz.get("pl_failure_level", 0.65))
        # 冷却回路：拉杆可调，拉高即降温
        self.sl_count = int(lz.get("sl_count", 2))
        self.sl_default = float(lz.get("sl_default", 0.0))
        self.sl_full_cool = float(lz.get("sl_full_cool", 6.0))
        self.sl_step = float(lz.get("sl_step", 0.05))
        # 风扇 ×3：拉杆可调
        self.fan_count = int(lz.get("fan_count", 3))
        self.fan_default = float(lz.get("fan_default", 0.0))
        self.fan_full_cool = float(lz.get("fan_full_cool", 3.5))
        self.fan_step = float(lz.get("fan_step", 0.05))
        # 冷却液 ×2 路：每路独立开关 + 大小拉杆（须先解谜恢复冷却通道）
        self.coolant_loops_count = int(lz.get("coolant_loops", 2))
        self.coolant_loop_full_cool = float(lz.get("coolant_loop_full_cool", 3.5))
        self.coolant_step = float(lz.get("coolant_step", 0.05))
        self.coolant_restore_level = float(lz.get("coolant_restore_level", 0.5))
        # 冷却液室泵 ×2：每台独立开关 + 流量拉杆（默认全关，须去冷却液室手动开启）
        self.pump_count = int(lz.get("pump_count", 2))
        self.pump_full_cool = float(lz.get("pump_full_cool", 3.0))
        self.pump_step = float(lz.get("pump_step", 0.05))
        self.pump_default_level = float(lz.get("pump_default_level", 1.0))
        self.base_cool = float(lz.get("base_cool", 1.0))

        # 引爆手续（紧急关机）：成功率随窗口耗时递减 + 冷却 + 失败惩罚
        em = self.cfg.get("emergency_shutdown", {})
        self.em_base_chance = float(em.get("base_chance", 0.95))
        self.em_decay = float(em.get("decay_per_second", 0.003))
        self.em_min_chance = float(em.get("min_chance", 0.05))
        self.em_cooldown_max = float(em.get("cooldown", 4.0))
        self.em_fail_heat = float(em.get("fail_heat", 400.0))
        # 引爆特效参数（过渡时长 / 起爆冲击 / 特效尾巴 / 连爆节拍）
        self.blast_duration = max(0.2, float(em.get("blast_duration", 4.5)))
        self.blast_spike = max(0.0, float(em.get("blast_spike", 320.0)))
        self.blast_fx_tail = max(0.0, float(em.get("blast_fx_tail", 2.0)))
        self.blast_beat_interval = max(0.02, float(em.get("blast_beat_interval", 0.11)))

        # 熔毁（临界）倒计时：降温窗口耗尽后开始，默认 2 分钟
        self.meltdown_duration = float(self.cfg.get("meltdown", {}).get("duration", 120.0))
        # 降温窗口：引爆后要把温度压到 shutdown_temp 的时间，默认 320 秒
        self.emergency_window = float(
            self.cfg.get("emergency_window", {}).get("duration", 320.0))
        self.critical_cfg = self.cfg.get("critical", {}) or {}
        self.escape_cfg = self.cfg.get("escape", {}) or {}
        # 正常关机温度额定值（保留给旧存档 / 文案引用，不再作为解除阈值）
        self.shutdown_temp = float(self.thermal.get("shutdown_temp", 400.0))
        # **解除阈值**：温度降到该值（含）以下 → 关闭 / 熔毁状态直接解除。
        # 主控规则：关闭阶段与熔毁阶段只要温度 < 6000 就不再算危机。
        self.recover_temp = float(self.thermal.get("recover_temp", 6000.0))
        # **温度永远上涨**：冷却再强也压不住这条下限（0 = 允许净率转负）
        self.rise_floor = max(0.0, float(self.thermal.get("rise_floor", 5.0)))
        # PL 引爆后自动化协议接管 SL：过载充能（锁定），温度按固定速率往下拉
        self.sl_overload_mult = max(1.0, float(lz.get("sl_overload_mult", 2.0)))
        # 过载接管后不再按拉杆逐项累加散热，直接给一条固定降温斜率（默认 -600°C/s）
        self.sl_overload_cool_rate = max(0.0, float(lz.get("sl_overload_cool_rate", 600.0)))

    def reload_config(self, config):
        self.load(config)

    def reset(self):
        t = self.thermal
        self.active = False
        self.temperature = float(t.get("initial_temp", 300.0))
        self.shield = float(t.get("shield_max", 100.0))
        self.meltdown = False
        self.meltdown_timer = 0.0
        self.meltdown_elapsed = 0.0
        # ---- 危机链：normal → emergency(320s 手动引爆窗口) → blast(降温) →
        #      shutdown(演出) → resolved；窗口耗尽 ↘ critical(120s 逃生) ↘ meltdown
        self.phase = "normal"
        self.phase_seq = 0          # 每次换阶段自增（音效 / 演出据此只触发一次）
        self.emergency_timer = 0.0  # 紧急关机窗口剩余秒数
        self.emergency_total = self.emergency_window
        self.emergency_elapsed = 0.0   # 窗口已耗秒（引爆成功率随它递减）
        self.emergency_cooldown = 0.0  # 引爆手续冷却
        self.emergency_used = False    # 是否已成功引爆过
        self.critical_timer = 0.0
        self.critical_total = self.meltdown_duration
        self.shield_broken = False  # 护盾是否已经破过
        self.escape_done = False    # 是否从下水道逃出去了
        self.shutdown_done = False  # 是否走完了自动关机演出
        self.sl_overloaded = False  # PL 引爆后 冷却 被自动化协议接管（过载、不可手动调）
        # 结局分支标记（由对话 / 任务 flag 设置，resolve_ending 读取）
        self.rebirth_choice = False
        self.chose_sacrifice = False
        # 激光阵列 / 风扇 / 冷却液 / 冷却液室泵
        self.pl_controllable = self._roll_pl_controllable()   # 每局随机：哪些 控制棒可控制
        self.pls = [self.pl_default] * self.pl_count          # PL：默认 65%（锁死台恒为此值）
        self.sls = [self.sl_default] * self.sl_count          # SL：开局熄灭
        self.fans = [self.fan_default] * self.fan_count       # 风扇 ×3：开局全停
        self.coolant_loops = [{"on": False, "level": self.coolant_restore_level}
                              for _ in range(self.coolant_loops_count)]  # 冷却液 ×2 路
        self.pumps = [{"on": False, "level": self.pump_default_level}
                      for _ in range(self.pump_count)]        # 冷却液室泵 ×2：默认全关
        self.coolant_available = False                    # 冷却通道是否已修复
        self.pl_destroyed = False                         # 引爆后为 True（热源清零）
        self.sel_row = 0          # UI 当前选中行
        self.process_msg = ""     # 最近一次操作反馈
        # 引爆瞬态（爆炸演出 + 起爆冲击）；blast_seq 每次引爆自增，UI/音效据此触发
        self.blast_active = False
        self.blast_time = 0.0
        self.blast_from = 0.0
        self.blast_to = 0.0
        self.blast_seq = 0
        self.blast_fx_total = 0.0

    def _roll_pl_controllable(self):
        """随机决定哪些 控制棒可控制：数量落在 [pl_controllable_min, pl_controllable_max]。"""
        n = self.pl_count
        lo = max(0, min(self.pl_controllable_min, n))
        hi = max(lo, min(self.pl_controllable_max, n))
        count = random.randint(lo, hi) if hi > lo else lo
        idxs = random.sample(range(n), count)
        return [i in idxs for i in range(n)]

    def pl_controllable_count(self):
        return sum(1 for c in self.pl_controllable if c)

    def pl_locked_count(self):
        return self.pl_count - self.pl_controllable_count()

    def start(self):
        """启动热工模拟（开局 / 进入反应堆核心区域）。"""
        self.active = True

    # ------------------------------------------------------ 温度学
    def heat_rate(self):
        """当前每秒发热量（每台 PL 功率 × 单台满功率发热；PL 引爆后热源清零）。"""
        if self.pl_destroyed:
            return 0.0
        return sum(self.pls) * self.pl_full_heat

    def cooling_rate(self):
        """当前每秒散热量（基础散热 + 冷却 + 风扇 + 控制室冷却液回路 + 冷却液室泵）。

        冷却过载接管后是唯一例外：不再按各设备功率逐项累加，直接返回
        `sl_overload_cool_rate`（默认 600°C/s）—— 那是「自动化协议把整座堆芯
        的余热一次性抽走」的档位，也是玩家等的那段快速回落。
        """
        if self.sl_overloaded:
            return self.sl_overload_cool_rate
        loops = sum(l["level"] * self.coolant_loop_full_cool
                    for l in self.coolant_loops if l["on"])
        pumps = sum(p["level"] * self.pump_full_cool
                    for p in self.pumps if p["on"])
        return (self.base_cool
                + sum(self.sls) * self.sl_full_cool
                + sum(self.fans) * self.fan_full_cool
                + loops + pumps)

    def net_rate(self):
        """净变化率：正 = 升温，负 = 降温。

        **温度必须无休止地上涨**（主控的硬要求）：冷却只减速、不逆转。
        做法是把冷却量夹在 `heat - rise_floor` 以内 —— 冷却 / 风扇 / 冷却液 / 泵
        全部拉满时，温度仍以 `rise_floor` 的速度往上爬。
        （控制棒 被引爆、热源清零时是唯一例外：那时 heat = 0，堆芯按散热量自然降温。）
        """
        heat = self.heat_rate()
        cool = self.cooling_rate()
        if heat <= 0.0:
            return -cool
        floor = min(self.rise_floor, heat)
        return heat - min(cool, heat - floor)

    def temp_state(self):
        """返回 (状态键, 中文描述)。"""
        t = self.thermal
        if self.temperature > float(t.get("shield_damage_temp", 7000)):
            return "critical", "失控"
        if self.temperature > float(t.get("alarm_temp", 6200)):
            return "alarm", "过热警报"
        if self.temperature > float(t.get("overheat_temp", 6000)):
            return "overheat", "过热"
        if self.temperature < float(t.get("stable_min", 200)):
            return "cold", "低温"
        return "stable", "稳定"

    # ------------------------------------------------------ 控制台操作
    def adjust_pl(self, index, delta):
        """调节可控制 PL 的功率拉杆。锁死台与已引爆时无效。返回是否发生改变。"""
        if self.pl_destroyed:
            return False
        i = int(index) % max(1, self.pl_count)
        if not self.pl_controllable[i]:
            return False
        self.pls[i] = max(self.pl_min, min(1.0, self.pls[i] + delta))
        return True

    def adjust_sl(self, index, delta):
        """调节 冷却回路拉杆（0~1）。引爆后自动化协议接管，冷却拉杆失效。"""
        if self.sl_overloaded:
            return
        i = int(index) % max(1, self.sl_count)
        self.sls[i] = max(0.0, min(1.0, self.sls[i] + delta))

    def adjust_fan(self, index, delta):
        """调节风扇拉杆（0~1）。"""
        i = int(index) % max(1, self.fan_count)
        self.fans[i] = max(0.0, min(1.0, self.fans[i] + delta))

    def toggle_coolant(self, index):
        """切换某路冷却液开关（须已恢复冷却通道）。返回是否发生改变。"""
        if not self.coolant_available:
            return False
        i = int(index) % max(1, self.coolant_loops_count)
        self.coolant_loops[i]["on"] = not self.coolant_loops[i]["on"]
        return True

    def adjust_coolant(self, index, delta):
        """调节某路冷却液流量拉杆（0~1）。"""
        if not self.coolant_available:
            return
        i = int(index) % max(1, self.coolant_loops_count)
        lv = self.coolant_loops[i]
        lv["level"] = max(0.0, min(1.0, lv["level"] + delta))

    def restore_coolant(self):
        """解谜恢复冷却通道 → 解锁两路冷却液并默认开启至 50%。返回是否发生改变。"""
        if self.coolant_available:
            return False
        self.coolant_available = True
        for loop in self.coolant_loops:
            loop["on"] = True
            loop["level"] = float(self.coolant_restore_level)
        return True

    # ------------------------------------------------------ 冷却液室泵
    def toggle_pump(self, index):
        """切换某台冷却液泵的开关。返回切换后是否处于开启状态。"""
        i = int(index) % max(1, self.pump_count)
        self.pumps[i]["on"] = not self.pumps[i]["on"]
        return self.pumps[i]["on"]

    def adjust_pump(self, index, delta):
        """调节某台冷却液泵的流量拉杆（0~1）。"""
        i = int(index) % max(1, self.pump_count)
        p = self.pumps[i]
        p["level"] = max(0.0, min(1.0, p["level"] + delta))

    def pump_output(self):
        """冷却液室当前总输出百分比（已开启泵的流量和 / 泵数）。"""
        if not self.pumps:
            return 0.0
        return sum(p["level"] for p in self.pumps if p["on"]) / len(self.pumps) * 100

    def emergency_chance(self):
        """引爆手续当前成功率：95% 起步，随窗口耗时递减（下限 5%）。"""
        return max(self.em_min_chance,
                   self.em_base_chance - self.em_decay * self.emergency_elapsed)

    # ------------------------------------------------------ 引爆瞬态
    @property
    def blast_progress(self):
        """引爆特效进度 0~1（供 UI 显示）。"""
        if not self.blast_active:
            return 1.0
        return min(1.0, self.blast_time / max(0.05, self.blast_duration))

    def _update_blast(self):
        """推进引爆瞬态：起爆瞬间的温度冲击（先微升再回落），之后交还给温度积分。

        注意这里**不再把温度强行拉到某个值**：PL 引爆后热源为 0，温度要靠散热
        一点点降下来 —— 这正是「等温度下来」那段玩法。
        """
        p = min(1.0, self.blast_time / max(0.05, self.blast_duration))
        ease = 1.0 - (1.0 - p) ** 3
        temp = self.blast_from + (self.blast_to - self.blast_from) * ease
        if self.blast_spike > 0.0 and self.blast_time < 0.9:
            rise = min(1.0, self.blast_time / 0.15)
            fall = max(0.0, 1.0 - self.blast_time / 0.9)
            temp += self.blast_spike * rise * fall
        self.temperature = max(0.0, temp)
        if p >= 1.0:
            self.blast_active = False
            self.temperature = self.blast_to

    # ------------------------------------------------------ 阶段推进
    @property
    def phase_label(self):
        return {
            "normal": "正常",
            "emergency": "紧急关机",
            "blast": "引爆降温",
            "shutdown": "关机中",
            "critical": "临界",
            "resolved": "已解除",
        }.get(self.phase, self.phase)

    def _enter_emergency(self, game=None):
        """护盾归零 → 紧急关机窗口（**不自动引爆**）：堆芯继续升温，
        玩家必须赶回控制台手动启动引爆手续，然后把温度压到额定值。"""
        if self.phase != "normal":
            return False
        self.phase = "emergency"
        self.phase_seq += 1
        self.shield_broken = True
        self.shield = 0.0
        self.emergency_total = self.emergency_window
        self.emergency_timer = self.emergency_total
        self.emergency_elapsed = 0.0
        self.emergency_cooldown = 0.0
        self.emergency_used = False
        if game is not None:
            game.on_shield_broken()
        return True

    def try_emergency_shutdown(self, game=None):
        """引爆手续（仅紧急关机窗口内可用）——紧急停堆 阵列强行切断热源。
        返回 (是否成功, 提示文本)。

        成功后热源立即清零，温度**不瞬间赋值**：起爆瞬间先有一次短促热冲击，
        随后交给散热自然回落（一直降到额定值 → 自动关机演出）。
        """
        if self.phase == "normal":
            return False, "护盾尚未破裂 —— 紧急关机窗口还没打开。"
        if self.phase == "critical":
            return False, "临界状态：控制棒阵列已经熔穿，引爆毫无意义 —— 立刻前往下水道逃生点！"
        if self.phase != "emergency":
            return False, "控制棒阵列已经引爆，热源已切断。"
        if self.emergency_cooldown > 0:
            return False, f"引爆手续冷却中（{self.emergency_cooldown:.1f}s）"
        self.emergency_cooldown = self.em_cooldown_max
        if random.random() <= self.emergency_chance():
            self.emergency_used = True
            self.phase = "blast"
            self.phase_seq += 1
            self.pl_destroyed = True
            self.pls = [0.0] * self.pl_count
            # 自动化协议接管 SL：过载充能至满并锁定（玩家无法再调），散热翻倍
            self.sl_overloaded = True
            self.sls = [1.0] * self.sl_count
            # ---- 引爆瞬态：记录起点/终点，交给 update() 平滑推进（不强行降温）----
            self.blast_from = self.temperature
            self.blast_to = self.temperature
            self.blast_active = True
            self.blast_time = 0.0
            self.blast_fx_total = self.blast_duration + self.blast_fx_tail
            self.blast_seq += 1
            return True, "引爆手续完成——控制棒阵列过载引爆！自动化协议已接管 冷却回路（过载充能），温度正在快速回落。"
        self.temperature += self.em_fail_heat
        return False, "引爆手续失败！PL 反冲，堆芯温度飙升。"

    def _enter_shutdown(self, game=None):
        """温度回到安全线 → 自动关机演出（两侧绿色 冷却回路对射 → 小爆炸 → 关机成功）。

        blast（已引爆降温）与 critical（熔毁倒计时中又把温度压回来）都允许进入，
        后者视为「化险为夷」：熔毁标记立即清除。
        """
        if self.phase not in ("blast", "critical"):
            return False
        self.phase = "shutdown"
        self.phase_seq += 1
        self.emergency_timer = 0.0
        self.meltdown = False
        self.meltdown_timer = 0.0
        self.critical_timer = 0.0
        if game is not None:
            game.start_shutdown_cinematic()
        return True

    def resolve_shutdown(self):
        """关机演出播完 → 危机解除，温度封存不再上涨。"""
        if self.phase not in ("shutdown", "blast", "critical"):
            return False
        self.phase = "resolved"
        self.phase_seq += 1
        self.shutdown_done = True
        self.meltdown = False
        self.meltdown_timer = 0.0
        self.critical_timer = 0.0
        self.emergency_timer = 0.0
        return True

    def _enter_critical(self, game=None):
        """紧急窗口耗尽（无论是否已引爆）→ 临界阶段（默认 120 秒逃生）。"""
        if self.phase not in ("emergency", "blast"):
            return False
        self.phase = "critical"
        self.phase_seq += 1
        self.meltdown = True
        self.critical_total = self.meltdown_duration
        self.critical_timer = self.critical_total
        self.meltdown_timer = self.critical_timer
        self.meltdown_elapsed = 0.0
        if game is not None:
            game.on_reactor_critical()
        return True

    def resolve_escape(self):
        """在下水道逃生点逃出 → 存活，危机链终止。"""
        if self.phase != "critical":
            return False
        self.phase = "resolved"
        self.phase_seq += 1
        self.escape_done = True
        self.meltdown = False
        self.meltdown_timer = 0.0
        self.critical_timer = 0.0
        return True

    @property
    def finished(self):
        """危机是否已经结束（自动关机完成 / 逃生成功）。"""
        return self.phase == "resolved"

    # ------------------------------------------------------ 每帧更新
    def update(self, dt, game=None):
        if not self.active:
            return
        t = self.thermal

        # 引爆特效计时推进（特效比温度回落长一点，留尾巴）
        if self.blast_seq and self.blast_time < self.blast_fx_total:
            self.blast_time = min(self.blast_fx_total, self.blast_time + dt)
        if self.blast_active:
            self._update_blast()
            self._sync_audio(game)
            return

        # 危机已解除：温度封存，不再上涨
        if self.phase == "resolved":
            self._sync_audio(game)
            return

        # 关机演出中：温度冻结（等 GameManager 演完调 resolve_shutdown）
        if self.phase == "shutdown":
            self._sync_audio(game)
            return

        # 紧急窗口 / 引爆降温：同一个 320 秒倒计时 + 引爆手续冷却
        if self.phase in ("emergency", "blast"):
            self.emergency_elapsed += dt
            self.emergency_cooldown = max(0.0, self.emergency_cooldown - dt)
            self.emergency_timer = max(0.0, self.emergency_timer - dt)

        # ---- 温度积分：没有上限，永远上涨（冷却只减速；PL 引爆后转为自然降温）----
        self.temperature = max(0.0, self.temperature + self.net_rate() * dt)

        if self.phase == "normal":
            # ---- 护盾：底层规则保持原样（超过阈值后持续掉落）----
            if (self.shield > 0
                    and self.temperature > float(t.get("shield_damage_temp", 7000))):
                self.shield -= float(t.get("shield_damage_per_second", 0.5)) * dt
            # 「不管护盾怎么掉的」：只要归零就进入紧急关机窗口（不自动引爆）
            if self.shield <= 0.0:
                self.shield = 0.0
                self._enter_emergency(game)
        elif self.phase == "emergency":
            if self.emergency_timer <= 0.0:
                self._enter_critical(game)          # 没来得及引爆 → 临界
        elif self.phase == "blast":
            if self.temperature <= self.recover_temp:
                self._enter_shutdown(game)          # 温度回到安全线 → 自动关机
            elif self.emergency_timer <= 0.0:
                self._enter_critical(game)          # 窗口耗尽 → 临界
        elif self.phase == "critical":
            self.meltdown_elapsed += dt
            self.critical_timer = max(0.0, self.critical_timer - dt)
            self.meltdown_timer = self.critical_timer
            # 熔毁阶段温度重新压回安全线 → 解除熔毁、转入关机流程（不必再逃）
            if self.temperature <= self.recover_temp:
                self._enter_shutdown(game)
                self._sync_audio(game)
                return
            if self.critical_timer <= 0.0:
                self._sync_audio(game)
                if game is not None and not getattr(game, "_meltdown_done", False):
                    game._meltdown_done = True
                    game.on_reactor_meltdown()
                return

        self._sync_audio(game)

    def _sync_audio(self, game):
        """反应堆警报循环（优先级：熔毁 > 护盾掉落 > 过热，同一时刻只循环一个）。"""
        if game is None or not hasattr(game, "audio"):
            return
        th = self.thermal
        overheat_th = float(self.cfg.get("overheat_alarm", {}).get("temp",
                               th.get("alarm_temp", 6200.0)))
        shield_th = float(th.get("shield_damage_temp", 7000.0))
        try:
            if self.meltdown:
                game.audio.set_meltdown_alarm(True)
                game.audio.set_shield_alarm(False)
                game.audio.set_overheat(False)
                # 核心熔毁阶段：主题曲接管 BGM（一直播到演出结束 / 结局）
                game.audio.set_special_music("meltdown", True)
            elif self.phase in ("emergency", "blast", "shutdown") or (
                    self.temperature > shield_th and self.shield > 0):
                # 护盾破过（紧急窗口 / 引爆降温 / 关机演出）或护盾正在掉 → 护盾警报
                game.audio.set_meltdown_alarm(False)
                game.audio.set_shield_alarm(True)
                game.audio.set_overheat(False)
                game.audio.set_special_music(
                    "meltdown", self.phase in ("emergency", "blast", "critical"))
            else:
                game.audio.set_meltdown_alarm(False)
                game.audio.set_shield_alarm(False)
                game.audio.set_overheat(self.temperature >= overheat_th)
                game.audio.set_special_music("meltdown", False)
        except Exception:  # 音频不可用时静默
            pass

    # ------------------------------------------------------ 存档
    def to_save(self):
        return {
            "active": self.active,
            "temperature": self.temperature,
            "shield": self.shield,
            "meltdown": self.meltdown,
            "meltdown_timer": self.meltdown_timer,
            "meltdown_elapsed": self.meltdown_elapsed,
            "pls": list(self.pls),
            "pl_controllable": list(self.pl_controllable),
            "sls": list(self.sls),
            "fans": list(self.fans),
            "coolant_loops": [dict(l) for l in self.coolant_loops],
            "pumps": [dict(p) for p in self.pumps],
            "coolant_available": self.coolant_available,
            "pl_destroyed": self.pl_destroyed,
            "blast_active": self.blast_active,
            "blast_time": self.blast_time,
            "blast_from": self.blast_from,
            "blast_to": self.blast_to,
            "blast_seq": self.blast_seq,
            "blast_fx_total": self.blast_fx_total,
            "phase": self.phase,
            "emergency_timer": self.emergency_timer,
            "emergency_total": self.emergency_total,
            "emergency_elapsed": self.emergency_elapsed,
            "emergency_cooldown": self.emergency_cooldown,
            "emergency_used": self.emergency_used,
            "critical_timer": self.critical_timer,
            "critical_total": self.critical_total,
            "shield_broken": self.shield_broken,
            "escape_done": self.escape_done,
            "shutdown_done": self.shutdown_done,
            "sl_overloaded": self.sl_overloaded,
        }

    def from_save(self, d):
        if not d:
            return
        self.active = bool(d.get("active", False))
        self.temperature = float(d.get("temperature", self.temperature))
        self.shield = float(d.get("shield", self.shield))
        self.meltdown = bool(d.get("meltdown", False))
        self.meltdown_timer = float(d.get("meltdown_timer", 0.0))
        self.meltdown_elapsed = float(d.get("meltdown_elapsed", 0.0))
        # ---- 危机链阶段（v7 旧档：blast = 已引爆；v6 旧档：emergency = 护盾破窗）----
        self.phase = str(d.get("phase") or ("critical" if self.meltdown else "normal"))
        if self.phase == "emergency" and bool(d.get("pl_destroyed", False)):
            self.phase = "blast"      # v7 过渡档：emergency 里已经引爆过
        self.emergency_total = float(d.get("emergency_total", self.emergency_window))
        self.emergency_timer = float(d.get("emergency_timer", 0.0))
        if self.phase == "blast" and self.emergency_timer <= 0.0:
            self.emergency_timer = self.emergency_total
        self.emergency_elapsed = float(d.get("emergency_elapsed", 0.0))
        self.emergency_cooldown = float(d.get("emergency_cooldown", 0.0))
        self.emergency_used = bool(d.get("emergency_used", self.phase == "blast"))
        self.critical_total = float(d.get("critical_total", self.meltdown_duration))
        self.critical_timer = float(d.get("critical_timer", self.meltdown_timer))
        if self.phase == "critical":
            self.meltdown = True
            self.meltdown_timer = self.critical_timer
        elif self.phase == "resolved":
            self.meltdown = False
        self.shield_broken = bool(d.get("shield_broken", self.phase != "normal"))
        self.escape_done = bool(d.get("escape_done", False))
        self.shutdown_done = bool(d.get("shutdown_done", self.phase == "resolved"))
        # 旧档没有 sl_overloaded：只要已引爆就按新规则补上（冷却 满功率、锁定）
        self.sl_overloaded = bool(d.get("sl_overloaded", d.get("pl_destroyed", False)))
        # 引爆瞬态：读档时直接收敛到终点（避免旧档卡在回落半途或重复播放爆炸）
        self.blast_seq = int(d.get("blast_seq", 0))
        self.blast_from = float(d.get("blast_from", 0.0))
        self.blast_to = float(d.get("blast_to", 0.0))
        self.blast_fx_total = float(d.get("blast_fx_total", 0.0))
        self.blast_time = self.blast_fx_total       # 表演已结束，不再重播
        self.blast_active = False
        if d.get("blast_active") and self.blast_to > 0:
            self.temperature = self.blast_to
        # PL / 冷却 / 风扇 / 冷却液 / 泵
        pls = d.get("pls")
        if isinstance(pls, list) and pls:
            self.pls = [float(x) for x in pls[:self.pl_count]]
            while len(self.pls) < self.pl_count:
                self.pls.append(self.pl_default)
        ctrl = d.get("pl_controllable")
        if isinstance(ctrl, list) and len(ctrl) == self.pl_count:
            self.pl_controllable = [bool(x) for x in ctrl]
        # 锁死台功率强制回归 failure_level（防止旧存档/异常值破坏契约）
        for i, c in enumerate(self.pl_controllable):
            if not c:
                self.pls[i] = self.pl_failure_level
        sls = d.get("sls")
        if isinstance(sls, list) and sls:
            self.sls = [float(x) for x in sls[:self.sl_count]]
            while len(self.sls) < self.sl_count:
                self.sls.append(self.sl_default)
        if self.sl_overloaded:
            self.sls = [1.0] * self.sl_count       # 过载协议：冷却 恒为满功率
        fans = d.get("fans")
        if isinstance(fans, list) and len(fans) == self.fan_count:
            self.fans = [max(0.0, min(1.0, float(x))) for x in fans]
        loops = d.get("coolant_loops")
        if isinstance(loops, list) and loops:
            self.coolant_loops = []
            for i in range(self.coolant_loops_count):
                src = loops[i] if i < len(loops) and isinstance(loops[i], dict) else {}
                self.coolant_loops.append({
                    "on": bool(src.get("on", False)),
                    "level": max(0.0, min(1.0, float(src.get("level", self.coolant_restore_level)))),
                })
        pumps = d.get("pumps")
        if isinstance(pumps, list) and pumps:
            self.pumps = []
            for i in range(self.pump_count):
                src = pumps[i] if i < len(pumps) and isinstance(pumps[i], dict) else {}
                self.pumps.append({
                    "on": bool(src.get("on", False)),
                    "level": max(0.0, min(1.0, float(src.get("level", self.pump_default_level)))),
                })
        self.coolant_available = bool(d.get("coolant_available", False))
        self.pl_destroyed = bool(d.get("pl_destroyed", False))

    # ------------------------------------------------------ 联机同步
    def net_state(self):
        """房主 → 客户端的紧凑状态包（快照里每帧带一份，字段名尽量短）。"""
        return {
            "ph": self.phase,
            "t": round(self.temperature, 1),
            "sh": round(self.shield, 1),
            "em": round(self.emergency_timer, 1),
            "emt": round(self.emergency_total, 1),
            "ct": round(self.critical_timer, 1),
            "ctt": round(self.critical_total, 1),
            "el": round(self.emergency_elapsed, 1),
            "sb": 1 if self.shield_broken else 0,
            "ed": 1 if self.escape_done else 0,
            "sd": 1 if self.shutdown_done else 0,
            "so": 1 if self.sl_overloaded else 0,
            "md": 1 if self.meltdown else 0,
            "pd": 1 if self.pl_destroyed else 0,
            "ca": 1 if self.coolant_available else 0,
            "ba": 1 if self.blast_active else 0,
            "bt": round(self.blast_time, 2),
            "bf": round(self.blast_from, 1),
            "b2": round(self.blast_to, 1),
            "bs": self.blast_seq,
            "bfx": round(self.blast_fx_total, 2),
            "pc": [1 if c else 0 for c in self.pl_controllable],
            "pls": [round(p, 2) for p in self.pls],
            "sls": [round(s, 2) for s in self.sls],
            "fs": [round(f, 2) for f in self.fans],
            "cl": [[1 if l["on"] else 0, round(l["level"], 2)]
                   for l in self.coolant_loops],
            "pm": [[1 if p["on"] else 0, round(p["level"], 2)]
                   for p in self.pumps],
        }

    def apply_net(self, d):
        """客户端：吃房主快照（只写字段，不做任何积分/判定）。"""
        if not isinstance(d, dict):
            return
        self.phase = str(d.get("ph", self.phase))
        self.temperature = max(0.0, float(d.get("t", self.temperature)))
        self.shield = max(0.0, float(d.get("sh", self.shield)))
        self.emergency_timer = max(0.0, float(d.get("em", self.emergency_timer)))
        self.emergency_total = max(1.0, float(d.get("emt", self.emergency_total)))
        self.critical_timer = max(0.0, float(d.get("ct", self.critical_timer)))
        self.critical_total = max(1.0, float(d.get("ctt", self.critical_total)))
        self.emergency_elapsed = max(0.0, float(d.get("el", self.emergency_elapsed)))
        self.shield_broken = bool(d.get("sb"))
        self.escape_done = bool(d.get("ed"))
        self.shutdown_done = bool(d.get("sd"))
        self.sl_overloaded = bool(d.get("so", self.sl_overloaded))
        self.meltdown = bool(d.get("md"))
        self.meltdown_timer = self.critical_timer
        self.pl_destroyed = bool(d.get("pd"))
        self.coolant_available = bool(d.get("ca"))
        self.blast_active = bool(d.get("ba"))
        self.blast_time = max(0.0, float(d.get("bt", self.blast_time)))
        self.blast_from = float(d.get("bf", self.blast_from))
        self.blast_to = float(d.get("b2", self.blast_to))
        self.blast_seq = int(d.get("bs", self.blast_seq))
        self.blast_fx_total = max(0.0, float(d.get("bfx", self.blast_fx_total)))
        pc = d.get("pc")
        if isinstance(pc, list) and len(pc) == self.pl_count:
            self.pl_controllable = [bool(x) for x in pc]
        pls = d.get("pls")
        if isinstance(pls, list) and len(pls) == self.pl_count:
            # 只做 0~1 钳制：引爆后的 0 是合法值，不能被"锁死台回归 65%"抬回去
            self.pls = [max(0.0, min(1.0, float(x))) for x in pls]
        sls = d.get("sls")
        if isinstance(sls, list) and len(sls) == self.sl_count:
            self.sls = [max(0.0, min(1.0, float(x))) for x in sls]
        fs = d.get("fs")
        if isinstance(fs, list) and len(fs) == self.fan_count:
            self.fans = [max(0.0, min(1.0, float(x))) for x in fs]
        cl = d.get("cl")
        if isinstance(cl, list) and len(cl) == self.coolant_loops_count:
            for i, row in enumerate(cl):
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    self.coolant_loops[i]["on"] = bool(row[0])
                    self.coolant_loops[i]["level"] = max(0.0, min(1.0, float(row[1])))
        pm = d.get("pm")
        if isinstance(pm, list) and len(pm) == self.pump_count:
            for i, row in enumerate(pm):
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    self.pumps[i]["on"] = bool(row[0])
                    self.pumps[i]["level"] = max(0.0, min(1.0, float(row[1])))

    # ------------------------------------------------------ 结局判定
    def resolve_ending(self, flags):
        """优先级：熔毁 > 牺牲 > 下水道逃生 > 重生 > 完美关机 > 关机 > 逃离。"""
        if self.meltdown:
            return "meltdown"
        if self.chose_sacrifice:
            return "sacrifice"
        if self.escape_done:
            return "escape"
        if self.finished:
            if self.rebirth_choice and "knows_true_ending" in flags and "knows_sabotage" in flags:
                return "rebirth"
            if "knows_rod_sequence" in flags:
                return "perfect"
            return "emergency"
        return "escape"

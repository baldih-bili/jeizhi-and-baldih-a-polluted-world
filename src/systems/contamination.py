import random


class ContaminationSystem:
    """污染值系统：0-2000 阈值逻辑（1000 禁跑、1500 掉血、2000 晕厥）。

    数值来源为**连续辐射率**（含环境辐射），不存在断崖式突变。提供战斗命中增污接口。
    """

    def __init__(self, config):
        self.config = config
        # 净化点内：污染值不增长，反而缓慢回落（由 radiation 层把 rate 归零 + decay 处理）
        self.reload_config(config)

    def reload_config(self, config):
        self.config = config
        rc = config.get("radiation_config.json")
        self.protection = rc.get("protection_factor", 1.0)
        self.decay = rc.get("decay_per_second", 15.0)
        cc = config.get("contamination_config.json")
        self.max_contamination = cc.get("max_contamination", 2000)
        t = cc.get("thresholds", {})
        self.no_sprint_from = t.get("no_sprint_from", 1000)
        self.no_sprint_multiplier = t.get("no_sprint_move_speed_multiplier", 0.5)
        self.drain_from = t.get("health_drain_from", 1500)
        self.drain_base = t.get("health_drain_base_dps", 2.0)
        self.drain_scaling = t.get("health_drain_scaling", 0.004)
        self.faint_at = t.get("faint_at", 2000)
        self.faint_min = t.get("faint_duration_min", 1.0)
        self.faint_max = t.get("faint_duration_max", 3.0)
        self.faint_drain_mult = t.get("faint_drain_multiplier", 1.5)
        self.faint_recovery = t.get("faint_recovery_to", 1900)
        # 战斗联动：命中增污
        bc = config.get("balance.json").get("combat", {})
        self.hit_contamination = bc.get("contamination_on_hit", {})
        self.hit_variance = bc.get("contamination_on_hit_variance", 0.25)

    def add_contamination(self, player, amount):
        """外部系统（如战斗）直接增加污染值。"""
        player.contamination = min(float(self.max_contamination), player.contamination + amount)

    def contamination_from_hit(self, enemy_type="default", boss_phase=1):
        """按敌人类型换算一次命中带来的污染值增量（含 ±variance 浮动）。"""
        base = self.hit_contamination.get(enemy_type, self.hit_contamination.get("default", 15))
        if enemy_type == "boss" and boss_phase > 1:
            base = base * self.hit_contamination.get("boss_phase_bonus", 1.5)
        lo = 1.0 - self.hit_variance
        hi = 1.0 + self.hit_variance
        return base * random.uniform(lo, hi)

    def apply_hit(self, player, enemy_type="default", boss_phase=1):
        """被变异生物命中：扣血由战斗系统负责，这里只负责增污。返回本次增量。"""
        amount = self.contamination_from_hit(enemy_type, boss_phase)
        self.add_contamination(player, amount)
        return amount

    def update(self, player, exposure, dt):
        rate = exposure.get("rate", exposure.get("contamination_per_second", 0.0))
        in_purifier = exposure.get("in_purifier", False)
        if in_purifier:
            # 净化装置/存档点内部：不增长，缓慢净化
            player.contamination = max(0.0, player.contamination - self.decay * dt)
        else:
            player.contamination += rate * dt
        player.contamination = min(player.contamination, float(self.max_contamination))

        c = player.contamination
        player.sprint_allowed = c < self.no_sprint_from
        player.move_multiplier = 1.0 if player.sprint_allowed else self.no_sprint_multiplier

        if player.faint_timer > 0:
            player.faint_timer -= dt
            if player.faint_timer <= 0:
                player.faint_timer = 0.0
                player.contamination = min(player.contamination, float(self.faint_recovery))
            self._drain(player, dt, self.faint_drain_mult)
        else:
            if c >= self.faint_at:
                player.faint_timer = random.uniform(self.faint_min, self.faint_max)
            if c >= self.drain_from:
                self._drain(player, dt, 1.0)

    def _drain(self, player, dt, mult):
        c = player.contamination
        if c < self.drain_from:
            return
        dps = self.drain_base + (c - self.drain_from) * self.drain_scaling
        player.health = max(0.0, player.health - dps * mult * dt)

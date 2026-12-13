import math
import random

from src.entities.bullet import Bullet


class WeaponState:
    """单把武器的运行时状态与参数。"""

    def __init__(self, data, defaults):
        self.id = data.get("id", "unknown")
        self.name = data.get("name", "武器")
        self.kind = data.get("kind", "pistol")
        self.color = tuple(data.get("color", [255, 255, 255]))
        self.damage = data.get("damage", defaults.get("damage", 20))
        self.spread_degrees = data.get("spread_degrees", defaults.get("spread_degrees", 3.0))
        self.magazine_size = data.get("magazine_size", defaults.get("magazine_size", 12))
        self.reload_time = data.get("reload_time", defaults.get("reload_time", 1.5))
        self.fire_rate = data.get("fire_rate", defaults.get("fire_rate", 0.24))
        self.bullet_speed = data.get("bullet_speed", defaults.get("bullet_speed", 1200.0))
        self.recoil = data.get("recoil", 1.0)
        self.bullet_radius = data.get("bullet_radius", 3)
        self.bullet_length = data.get("bullet_length", 16)
        self.pellets = data.get("pellets", 1)
        self.trail = data.get("trail", True)
        self.auto = data.get("auto", False)
        # 视觉：独立武器精灵 key（assets/sprites/weapons/），sprite_scale 为其额外缩放
        self.sprite = data.get("sprite", self.id)
        self.sprite_scale = float(data.get("sprite_scale", 1.0) or 1.0)
        # 改装相关基础值（M10 扩充）：有效射程 / 开火噪音半径 / 过热累积系数
        self.range = float(data.get("range", 1500.0))
        self.noise_radius = float(data.get("noise_radius", 430.0))
        self.heat_gain = float(data.get("heat_gain", 1.0))
        # 备弹 = 弹匣 × reserve_mult（重机枪 100×3=300；扩容弹匣仍在其上叠加）
        # 注意：0 是合法值（能量武器没有备弹），不能写成 `x or 6.0`
        _rm = data.get("reserve_mult", 6.0)
        self.reserve_mult = float(6.0 if _rm is None else _rm)
        # 持枪移速系数：重武器减重（0.8 = 少走 20%）
        self.move_mult = float(data.get("move_mult", 1.0) or 1.0)
        # 每颗弹丸的独立散布（霰弹枪靠它把 8 颗弹丸撒开，整束偏移仍走 spread_degrees）
        self.pellet_spread = float(data.get("pellet_spread",
                                            data.get("spread_degrees", 3.0)) or 0.0)
        # 维度四：穿透 / 撞墙反弹 / 命中后跳电
        self.pierce = int(data.get("pierce", 0) or 0)
        self.bounces = int(data.get("bounces", 0) or 0)
        self.chain = int(data.get("chain", 0) or 0)
        self.chain_falloff = float(data.get("chain_falloff", 0.6) or 0.0)
        self.chain_radius = float(data.get("chain_radius", 170.0) or 0.0)
        # 能量武器：没有弹匣，靠过热限制持续输出（换弹被散热取代）
        self.heat_only = bool(data.get("heat_only", False))
        # 蓄力（电磁狙击枪「长钉」）：按住左键 charge_time 秒才开火
        self.charge_time = float(data.get("charge_time", 0.0) or 0.0)
        # 泵动（等离子霰弹「裂变」）：每发之后要拉一次护木，这段时间不能再开火
        self.pump_time = float(data.get("pump_time", 0.0) or 0.0)
        # 距离衰减：命中点的伤害 = damage × lerp(1, falloff_far, 距离/falloff_range)
        self.falloff_far = float(data.get("falloff_far_mult", 1.0)
                                 if data.get("falloff_far_mult") is not None else 1.0)
        self.falloff_range = float(data.get("falloff_range", 0.0) or 0.0)
        # 命中减速（低温喷射器「霜牙」）：移速 × slow_mult，持续 slow_time 秒
        self.slow_mult = float(data.get("slow_mult", 1.0) or 1.0)
        # 爆炸弹（榴弹控制棒驱动机构「崩解」）：撞到障碍物时以命中点为中心做范围伤害。
        # 半径与倍率直接读配置，不进 stat()（不是可改装属性）。
        self.explode_radius = float(data.get("explode_radius", 0.0) or 0.0)
        self.explode_damage_mult = float(data.get("explode_damage_mult", 0.0) or 0.0)
        self.slow_time = float(data.get("slow_time", 0.0) or 0.0)
        # 开火瞬间的整屏闪光（颜色），空表示不要
        self.screen_flash = data.get("screen_flash")
        # 枪感覆盖段（data/gunfeel.json 的 kinds 之上再盖一层）
        self.feel = data.get("feel", {}) or {}
        self.mods = {}  # 改装加成（M10）
        # 废料数值优化：{属性名: 累计增量} + {属性名: 已优化次数}（不可撤回，独立于改装件）
        self.upgrades = {}
        self.upgrade_levels = {}
        self.ammo = int(self.magazine_size)
        self.reserve = int(self.magazine_size * self.reserve_mult)

    # 属性下限：改装件叠加后不允许跌破这些值（避免负射速/零射程等崩坏）
    CLAMPS = {
        "damage": 1.0, "bullet_speed": 200.0, "spread_degrees": 0.0, "recoil": 0.0,
        "fire_rate": 0.04, "reload_time": 0.25, "magazine_size": 1, "range": 240.0,
        "noise_radius": 80.0, "pellets": 1, "heat_gain": 0.0, "reserve_bonus": 0.0,
        "pellet_spread": 0.0, "pierce": 0, "bounces": 0, "chain": 0,
    }

    def stat(self, name):
        """读取属性并叠加改装加成（M10）与废料优化成长，带下限保护。"""
        base = getattr(self, name, 0)
        v = base + self.mods.get("bonus", {}).get(name, 0)
        v += (self.upgrades or {}).get(name, 0)
        lo = self.CLAMPS.get(name)
        if lo is not None:
            v = max(lo, v)
        if name in ("magazine_size", "pellets", "reserve_bonus",
                    "pierce", "bounces", "chain"):
            return int(round(v))
        return v

    @property
    def magazine(self):
        """当前弹匣容量（含改装加成）。"""
        return self.stat("magazine_size")

    @property
    def reserve_cap(self):
        """备弹上限（弹匣 × reserve_mult + 扩容弹匣加成）。"""
        return max(0, int(self.stat("magazine_size") * self.reserve_mult
                          + self.stat("reserve_bonus")))

    def effects(self):
        """已安装改装件提供的特殊效果（lifesteal / cleanse / rad_to_damage ...）。"""
        return self.mods.get("effects", {})


class WeaponSystem:
    """武器系统：切枪、射击、换弹、后坐力、散布、弹道视觉。子弹走对象池。"""

    def __init__(self, config, player):
        self.player = player
        self.config = config
        self.current = 0
        self.pool = []
        self.bullets = []
        self.bloom = 0.0            # 连射造成的额外散布（度），停火后自动收回
        self._bloom_id = None
        self._bloom_cfg = {}
        # 调试指令 /wuxian：不耗弹、无需换弹（只影响本机；联机仅房主可开）
        self.infinite_ammo = False
        self.reload_config(config)

    def reload_config(self, config):
        self.config = config
        self.feel = config.get("player_config.json").get("weapon", {})
        from src.systems.gunfeel import GunFeel
        self.gunfeel = GunFeel(config)
        data = config.get("weapons.json").get("weapons", [])
        old = {w.id: (w.ammo, w.reserve, w.mods, w.upgrades, w.upgrade_levels)
               for w in getattr(self, "weapon_states", [])}
        self.weapon_states = [WeaponState(d, self.feel) for d in data]
        for w in self.weapon_states:
            if w.id in old:
                (w.ammo, w.reserve, w.mods,
                 w.upgrades, w.upgrade_levels) = old[w.id]
        if not hasattr(self, "current"):
            self.current = 0
        self.current = min(self.current, max(0, len(self.weapon_states) - 1))
        self.cooldown = 0.0
        self.reloading = 0.0
        self.recoil_offset = 0.0
        self.heat = 0.0            # 0~100 枪管热量（过载核心会加速累积）
        self.jam_timer = 0.0       # 过热强制冷却
        self.charge = 0.0          # 当前蓄力秒数（蓄满才允许开火）
        self.charging = False
        self.pump = 0.0            # 泵动/回膛剩余时间（>0 不能开火）
        self.last_noise_radius = 0.0  # 上一次开火的噪音半径（供敌人警觉使用）
        self.bloom = 0.0
        self._bloom_id = None

    # 过热参数（可被 data/balance.json 覆盖）
    HEAT_PER_SHOT = 6.0
    HEAT_DECAY = 26.0
    OVERHEAT_AT = 70.0
    OVERHEAT_SLOW = 1.8
    JAM_AT = 100.0
    JAM_TIME = 0.8

    # ------------------------------------------------------ 散布膨胀
    def _bloom_cfg_for(self, w):
        if w is None:
            return {}
        if self._bloom_id != w.id:
            self._bloom_id = w.id
            self._bloom_cfg = self.gunfeel.for_weapon(w).get("bloom", {}) or {}
        return self._bloom_cfg

    def current_spread(self, w=None):
        """当前实际散布（度）= 基础散布 + 连射膨胀。准星按这个张开。"""
        w = w or self.current_weapon()
        if not w:
            return 0.0
        return max(0.0, w.stat("spread_degrees") + self.bloom)

    def add_bloom(self, w=None):
        w = w or self.current_weapon()
        cfg = self._bloom_cfg_for(w)
        cap = float(cfg.get("max", 8.0))
        cap = self.gunfeel.limit("max_bloom", cap, cap)
        self.bloom = min(cap, self.bloom + float(cfg.get("per_shot", 1.0)))

    # ------------------------------------------------------ 查询
    def current_weapon(self):
        if not self.weapon_states:
            return None
        return self.weapon_states[self.current]

    @property
    def ammo(self):
        w = self.current_weapon()
        return w.ammo if w else 0

    @property
    def magazine(self):
        w = self.current_weapon()
        return w.magazine if w else 0

    @property
    def overheated(self):
        return self.heat >= self.OVERHEAT_AT

    @property
    def is_reloading(self):
        return self.reloading > 0

    @property
    def reload_progress(self):
        w = self.current_weapon()
        if not w:
            return 0.0
        total = w.stat("reload_time")
        if total <= 0:
            return 0.0
        return 1.0 - max(0.0, self.reloading) / total

    # ------------------------------------------------------ 切换
    def set_index(self, i):
        if self.weapon_states and 0 <= i < len(self.weapon_states) and i != self.current:
            self.current = i
            self.cooldown = max(self.cooldown, 0.18)
            self.reloading = 0.0

    def switch(self, direction):
        if self.weapon_states:
            self.current = (self.current + direction) % len(self.weapon_states)
            self.cooldown = max(self.cooldown, 0.18)
            self.reloading = 0.0

    def next_weapon(self):
        """滚轮向下：切到下一把武器。"""
        self.switch(1)

    def prev_weapon(self):
        """滚轮向上：切到上一把武器。"""
        self.switch(-1)

    # ------------------------------------------------------ 换弹
    def start_reload(self):
        w = self.current_weapon()
        if not w or self.is_reloading or self.jam_timer > 0:
            return False
        if w.heat_only:
            return False        # 能量武器没有弹匣，等散热就行
        if w.ammo >= w.magazine or w.reserve <= 0:
            return False
        self.reloading = w.stat("reload_time")
        return True

    def _finish_reload(self):
        w = self.current_weapon()
        if not w:
            return
        need = w.magazine - w.ammo
        take = min(need, w.reserve)
        w.ammo += take
        w.reserve -= take

    # ------------------------------------------------------ 更新
    def update(self, dt):
        if self.cooldown > 0:
            self.cooldown -= dt
        if self.pump > 0:
            self.pump = max(0.0, self.pump - dt)
        if self.jam_timer > 0:
            self.jam_timer = max(0.0, self.jam_timer - dt)
        # 枪管散热：换弹时散热更快（有额外时间）
        cool = self.HEAT_DECAY * (2.2 if self.is_reloading else 1.0)
        self.heat = max(0.0, self.heat - cool * dt)
        # 散布回收：停火后按 decay 度/秒收回，换弹时收得更快
        if self.bloom > 0.0:
            cfg = self._bloom_cfg_for(self.current_weapon())
            decay = float(cfg.get("decay", 6.5))
            if self.is_reloading:
                decay *= 1.8
            self.bloom = max(0.0, self.bloom - decay * dt)
        if self.reloading > 0:
            self.reloading -= dt
            if self.reloading <= 0:
                self.reloading = 0.0
                self._finish_reload()
        self.recoil_offset *= max(0.0, 1.0 - dt * 12.0)
        if abs(self.recoil_offset) < 0.05:
            self.recoil_offset = 0.0

        alive = []
        for b in self.bullets:
            b.update(dt)
            if b.active:
                alive.append(b)
            else:
                self.pool.append(b)
        self.bullets = alive

    # ------------------------------------------------------ 蓄力（狙击）
    def needs_charge(self, w=None):
        w = w or self.current_weapon()
        return bool(w and w.charge_time > 0.0)

    @property
    def charge_progress(self):
        w = self.current_weapon()
        if not w or w.charge_time <= 0:
            return 0.0
        return max(0.0, min(1.0, self.charge / w.charge_time))

    @property
    def charge_ready(self):
        w = self.current_weapon()
        return bool(w and w.charge_time > 0 and self.charge >= w.charge_time - 1e-6)

    def update_charge(self, dt, holding):
        """推进蓄力，返回 True 表示「蓄满了，这一帧该开火」。

        规则：按住才蓄，松开清零；换弹 / 泵动 / 冷却期间不能蓄。
        """
        w = self.current_weapon()
        if not w or w.charge_time <= 0.0:
            return False
        blocked = (self.pump > 0 or self.cooldown > 0 or self.is_reloading
                   or self.jam_timer > 0)
        if not w.heat_only and w.ammo <= 0:
            blocked = True
        if blocked or not holding:
            self.charging = False
            self.charge = 0.0
            return False
        self.charging = True
        self.charge = min(w.charge_time, self.charge + dt)
        return self.charge >= w.charge_time - 1e-6

    # ------------------------------------------------------ 射击
    def try_fire(self, aim_angle, damage_mult=1.0):
        """开火。子弹从【枪口世界坐标】生成，方向 = 枪管方向 = 瞄准方向。

        枪口 = 握把（含后坐力位移）+ 枪口长度 × 瞄准方向，由 PlayerController 提供，
        与屏幕上画出的枪完全一致（不再从角色中心/屁股发射）。

        damage_mult：外部伤害系数（如「辐射转化器」把污染转成的增伤）。
        """
        w = self.current_weapon()
        if not w or self.cooldown > 0 or self.is_reloading or self.jam_timer > 0:
            return False
        if self.pump > 0:                     # 护木还没拉回来
            return False
        if w.charge_time > 0.0 and not self.charge_ready:
            return False                      # 蓄力没满，不点火
        if not w.heat_only and w.ammo <= 0 and not self.infinite_ammo:
            self.start_reload()
            return False

        # 整束偏移（散布 + bloom）与每颗弹丸的独立散布分开算：
        # 霰弹枪的 8 颗弹丸靠 pellet_spread 撒开，而不是把整束往一边吹。
        spread_base = math.radians(self.current_spread(w))
        pellet_base = math.radians(w.stat("pellet_spread"))
        pellets = max(1, w.stat("pellets"))
        grip = self.player.gun_pose(w)[0]
        muzzle_len = self.player.muzzle_len(w)
        speed = w.stat("bullet_speed")
        # 子弹寿命按「有效射程 / 弹速」换算：加长枪管打得更远，散射枪管更近
        life = max(0.15, min(4.0, w.stat("range") / max(200.0, speed)))
        damage = w.stat("damage") * max(0.1, damage_mult)
        blast = aim_angle + random.uniform(-spread_base, spread_base)
        for _ in range(pellets):
            angle = blast + random.uniform(-pellet_base, pellet_base)
            mx = grip[0] + math.cos(angle) * muzzle_len
            my = grip[1] + math.sin(angle) * muzzle_len
            b = self.pool.pop() if self.pool else Bullet()
            b.spawn(mx, my, angle, speed, damage, w.color,
                    w.bullet_radius, w.bullet_length, w.trail, life=life,
                    pierce=w.stat("pierce"), bounces=w.stat("bounces"),
                    chain=w.stat("chain"),
                    chain_falloff=w.chain_falloff,
                    chain_radius=w.chain_radius,
                    falloff_far=w.falloff_far,
                    falloff_range=w.falloff_range,
                    slow_mult=w.slow_mult, slow_time=w.slow_time,
                    explode_radius=w.explode_radius,
                    explode_damage=(damage * w.explode_damage_mult
                                    if w.explode_radius > 0 else 0.0))
            self.bullets.append(b)

        if not w.heat_only and not self.infinite_ammo:
            w.ammo -= 1
        rate = w.stat("fire_rate")
        if self.overheated:
            rate *= self.OVERHEAT_SLOW          # 过热 → 射速下降
        self.cooldown = max(0.03, rate)
        self.recoil_offset = max(0.0, w.stat("recoil"))
        self.add_bloom(w)
        self.charge = 0.0                     # 蓄力已释放
        self.charging = False
        if w.pump_time > 0.0:
            self.pump = w.pump_time           # 拉护木：这段时间打不出第二发
        # 枪管热量：过载核心等改装件提高 heat_gain
        self.heat = min(100.0, self.heat + self.HEAT_PER_SHOT * w.stat("heat_gain"))
        if self.heat >= self.JAM_AT:
            self.jam_timer = self.JAM_TIME
            self.heat = self.OVERHEAT_AT
        self.last_noise_radius = w.stat("noise_radius")
        return True

    def spawn_remote_tracers(self, x, y, angle, w):
        """队友子弹轨迹：按那把武器的弹道参数生成**纯视觉**子弹。

        不做任何伤害判定（伤害由房主权威裁定），只飞行 + 撞墙出火花 +
        到射程自然消失。霰弹枪会像本地开火一样把弹丸撒开。
        """
        if w is None:
            return
        pellets = max(1, int(w.stat("pellets")))
        speed = max(200.0, float(w.stat("bullet_speed")))
        life = max(0.15, min(4.0, float(w.stat("range")) / speed))
        pellet_base = math.radians(float(w.stat("pellet_spread")))
        for _ in range(pellets):
            a = angle + (random.uniform(-pellet_base, pellet_base)
                         if pellet_base > 0 else 0.0)
            b = self.pool.pop() if self.pool else Bullet()
            b.spawn(x, y, a, speed, 0.0, w.color,
                    w.bullet_radius, w.bullet_length, w.trail, life=life,
                    cosmetic=True)
            self.bullets.append(b)

    def add_ammo(self, amount):
        """拾取弹药：补充当前武器备弹（不超过备弹上限）。"""
        w = self.current_weapon()
        if w:
            w.reserve = min(w.reserve_cap, w.reserve + max(0, int(amount)))

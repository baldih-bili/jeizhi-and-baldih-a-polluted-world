"""RBMK-1000 堆芯深度模拟 —— 忠实移植 HBM's Nuclear Tech Mod 的核心物理。

来源（LGPL-3.0，见 HBM_LICENSE.txt / HBM_LICENSE.LESSER.txt；上游
 https://github.com/HbmMods/Hbm-s-Nuclear-Tech-GIT）：

  ItemRBMKRod.java
    - burn()             : 氙毒 → 热系数 → 反应性曲线 → 燃耗 → 芯温
    - updateHeat()       : diffusion 芯→壳热传导
    - provideHeat()      : 壳→柱体 热传递（熔毁时芯壳均分）
    - reactivityFunc()   : 9 条反应性曲线（LOG_TEN/PLATEU/ARCH/SIGMOID/...）
    - reactivityModByEnrichment(): 5 条富集度曲线
    - xenonGenFunc()/xenonBurnFunc(): 氙毒线性生成 / 二次方燃烧
    - getEnrichment()    : yield/总yield
  TileEntityRBMKRod.java
    - receiveFlux()      : 累积通量 + 快中子比例加权
    - fluxFromType()     : SLOW=slow+fast*0.5, FAST=fast+slow*0.3, ANY=all
    - updateEntity()     : burn → updateHeat → provideHeat → spreadFlux
  RBMKNeutronHandler.java
    - 中子流沿4方向逐格走 fluxRange=5
    - MODERATOR: fluxRatio *= (1-moderatorEfficiency)  [默认eff=1 → 完全慢化]
    - CONTROL_ROD: flux *= level; level=0 直接吸收  [level: 1=抽出透过,0=插入吸收]
    - REFLECTOR: 反射回源燃料; ABSORBER: 产热后 flux*=eff
    - ROD: receiveFlux() 累积
  TileEntityRBMKBase.java
    - moveHeat(): 与相邻柱体热量取均值靠拢 (stepSize=0.2)
    - coolPassively(): 被动冷却，最低 20°C
  RBMKDials 默认值: fluxRange=5, columnHeatFlow=0.2, passiveCooling=2.5/0.1,
    heatProvision=0.2, diffusionMod=1.0, reactivityMod=1.0, absorberHeatConversion=0.05,
    moderator/reflector/absorber efficiency=1.0, controlSpeed=0.00277

网格 15×15（HBM TileEntityRBMKConsole: new RBMKColumn[15*15]；
网传"14×14"是以中心为原点的跨度，实际 15 列）。
"""
from __future__ import annotations
import math

GRID = 15
CENTER = GRID // 2  # 7

# ---- ColumnType（HBM TileEntityRBMKConsole.ColumnType 的 offset）----
BLANK, FUEL, CONTROL, CONTROL_AUTO, BOILER, MODERATOR, ABSORBER, REFLECTOR, OUTGASSER, FUEL_SIM, BREEDER, STORAGE, COOLER, HEATEX = range(14)
TYPE_OFFSET = {
    BLANK: 0, FUEL: 10, CONTROL: 20, CONTROL_AUTO: 30, BOILER: 40,
    MODERATOR: 50, ABSORBER: 60, REFLECTOR: 70, OUTGASSER: 80,
    FUEL_SIM: 90, BREEDER: 100, STORAGE: 110, COOLER: 120, HEATEX: 130,
}
TYPE_NAME = {
    BLANK: "空柱", FUEL: "燃料通道", CONTROL: "控制棒", CONTROL_AUTO: "自动控制棒",
    BOILER: "锅炉", MODERATOR: "石墨慢化", ABSORBER: "硼吸收体", REFLECTOR: "反射层",
    OUTGASSER: "排气", FUEL_SIM: "燃料(模拟)", BREEDER: "增殖", STORAGE: "存储",
    COOLER: "冷却器", HEATEX: "换热器",
}

# ---- NType（HBM IRBMKFluxReceiver.NType）----
FAST, SLOW, ANY = "FAST", "SLOW", "ANY"

# ---- HBM RBMKDials 默认值 ----
DIALS = {
    "flux_range": 5,
    "column_heat_flow": 0.35,
    "passive_cooling": 2.5,
    "passive_cooling_inner": 0.1,
    "fuel_diffusion_mod": 1.0,
    "heat_provision": 0.2,
    "reactivity_mod": 1.0,
    "absorber_heat_conversion": 0.05,
    "moderator_efficiency": 1.0,
    "reflector_efficiency": 1.0,
    "absorber_efficiency": 1.0,
    "control_speed": 0.03,      # HBM 默认 0.00277/20ticks(约18秒)，游戏加速为 0.03/tick（约33tick全行程）
    # HBM 堆芯不会自发点火（燃料 selfRate=0，需 RaBe 等外部中子源）。
    # 本作给中心通道一个持续中子源作点火，模拟玩家已放入中子源。
    "neutron_source": 40.0,
}
AMBIENT = 20.0
MELT_HULL = 1500.0              # HBM invalidate(): hull>=1500 熔毁
MAX_HEAT = 1_000_000.0          # HBM rectify() 上限

BURN_FUNCS = ("PASSIVE", "LOG_TEN", "PLATEU", "ARCH", "SIGMOID",
              "SQUARE_ROOT", "LINEAR", "QUADRATIC", "EXPERIMENTAL")
DEPLETE_FUNCS = ("LINEAR", "STATIC", "BOOSTED_SLOPE", "RAISING_SLOPE", "GENTLE_SLOPE")

# ---- 真实燃料参数（HBM ModItems.java rbmk_fuel_* 的 setStats/Yield/Function/Heat/Melting）----
FUELS = {
    "UEU":    {"reactivity": 15.0, "yield": 100_000_000.0, "func": "LOG_TEN",     "dep": "RAISING_SLOPE",  "heat": 0.65, "melting": 2865.0},
    "MEU":    {"reactivity": 20.0, "yield": 100_000_000.0, "func": "LOG_TEN",     "dep": "RAISING_SLOPE",  "heat": 0.65, "melting": 2865.0},
    "HEU233": {"reactivity": 27.5, "yield": 100_000_000.0, "func": "LINEAR",      "dep": "LINEAR",         "heat": 1.25, "melting": 2865.0},
    "HEU235": {"reactivity": 50.0, "yield": 100_000_000.0, "func": "SQUARE_ROOT", "dep": "LINEAR",         "heat": 1.0,  "melting": 2865.0},
    "UZH":    {"reactivity": 30.0, "yield": 50_000_000.0,  "func": "LOG_TEN",     "dep": "GENTLE_SLOPE",   "heat": 0.75, "melting": 1845.0, "diffusion": 0.1, "heatCoeff": (1000.0, 500.0)},
    "ThMEU":  {"reactivity": 20.0, "yield": 100_000_000.0, "func": "PLATEU",      "dep": "BOOSTED_SLOPE",  "heat": 0.65, "melting": 3350.0},
    "MOX":    {"reactivity": 40.0, "yield": 100_000_000.0, "func": "LOG_TEN",     "dep": "RAISING_SLOPE",  "heat": 1.0,  "melting": 2815.0},
    "LES":    {"reactivity": 15.0, "yield": 100_000_000.0, "func": "PLATEU",      "dep": "GENTLE_SLOPE",   "heat": 0.8,  "melting": 1200.0},
    "MES":    {"reactivity": 25.0, "yield": 100_000_000.0, "func": "PLATEU",      "dep": "GENTLE_SLOPE",   "heat": 0.9,  "melting": 1200.0},
    "HES":    {"reactivity": 45.0, "yield": 100_000_000.0, "func": "SIGMOID",     "dep": "GENTLE_SLOPE",   "heat": 1.1,  "melting": 1200.0},
}


def _rectify(num):
    """HBM ItemRBMKRod.rectify(): [20, 1e6]，NaN→20。"""
    if num > MAX_HEAT:
        return MAX_HEAT
    if num < AMBIENT or math.isnan(num):
        return AMBIENT
    return num


def reactivity_mod_by_enrichment(enrichment, dep_func):
    """HBM reactivityModByEnrichment()：5条富集度曲线。"""
    if dep_func == "STATIC":
        return 1.0
    if dep_func == "BOOSTED_SLOPE":
        return enrichment + math.sin((enrichment - 1.0) ** 2 * math.pi)
    if dep_func == "RAISING_SLOPE":
        return enrichment + math.sin(enrichment * math.pi) / 2.0
    if dep_func == "GENTLE_SLOPE":
        return enrichment + math.sin(enrichment * math.pi) / 3.0
    return enrichment  # LINEAR


def reactivity_func(func, flux, enrichment, reactivity, self_rate):
    """HBM ItemRBMKRod.reactivityFunc()：9条反应性曲线。"""
    if func == "PASSIVE":
        return self_rate * enrichment
    if func == "LOG_TEN":
        return math.log10(flux + 1.0) * 0.5 * reactivity
    if func == "PLATEU":
        return (1.0 - math.exp(-flux / 25.0)) * reactivity
    if func == "ARCH":
        return max((flux - flux * flux / 10000.0) / 100.0 * reactivity, 0.0)
    if func == "SIGMOID":
        return reactivity / (1.0 + math.exp(-(flux - 50.0) / 10.0))
    if func == "SQUARE_ROOT":
        return math.sqrt(max(0.0, flux)) * reactivity / 10.0
    if func == "LINEAR":
        return flux / 100.0 * reactivity
    if func == "QUADRATIC":
        return flux * flux / 10000.0 * reactivity
    if func == "EXPERIMENTAL":
        return flux * (math.sin(flux) + 1.0) * reactivity
    return 0.0


class FuelRod:
    """HBM ItemRBMKRod 燃料棒实例（NBT 字段：yield/poison/coreHeat/hullHeat）。"""

    def __init__(self, fuel="MEU"):
        p = FUELS.get(fuel, FUELS["MEU"])
        self.fuel = fuel
        self.reactivity = p["reactivity"]
        self.total_yield = p["yield"]
        self.burn_func = p["func"]
        self.dep_func = p["dep"]
        self.heat_coeff = p.get("heat", 1.0)
        self.melting_point = p.get("melting", 1000.0)
        self.diffusion = p.get("diffusion", 0.02)
        self.heat_coeff_start, self.heat_coeff_length = p.get("heatCoeff", (0.0, 0.0))
        self.x_gen = 0.5        # HBM 默认 xGen
        self.x_burn = 50.0      # HBM 默认 xBurn
        self.self_rate = 0.0
        self.n_type = SLOW      # 燃料最高效吸收慢中子
        self.r_type = FAST      # 释放快中子
        # NBT 状态
        self.fuel_yield = self.total_yield
        self.poison = 0.0
        self.core_heat = AMBIENT
        self.hull_heat = AMBIENT
        # 本 tick 接收的中子流
        self.flux_quantity = 0.0
        self.flux_ratio = 0.0
        self.last_flux_quantity = 0.0
        self.last_flux_ratio = 0.0
        self.out_flux = 0.0

    def get_enrichment(self):
        return self.fuel_yield / self.total_yield if self.total_yield else 0.0

    def get_poison_level(self):
        return self.poison / 100.0

    def receive_flux(self, quantity, ratio):
        """HBM receiveFlux()：加权快中子比例。"""
        if quantity <= 0:
            return
        fast = self.flux_quantity * self.flux_ratio + quantity * ratio
        self.flux_quantity += quantity
        self.flux_ratio = fast / self.flux_quantity if self.flux_quantity > 0 else 0.0

    def flux_from_type(self, n_type):
        """HBM fluxFromType()：按燃料中子类型筛选有效通量。"""
        fast = self.flux_quantity * self.flux_ratio
        slow = self.flux_quantity * (1.0 - self.flux_ratio)
        if n_type == SLOW:
            return slow + fast * 0.5
        if n_type == FAST:
            return fast + slow * 0.3
        return self.flux_quantity

    def burn(self, in_flux):
        """HBM burn() 完整流程，返回输出通量。"""
        in_flux += self.self_rate
        self.poison -= (in_flux * in_flux) / self.x_burn     # xenonBurnFunc (二次方)
        in_flux *= (1.0 - self.get_poison_level())
        self.poison += in_flux * self.x_gen                  # xenonGenFunc (线性)
        self.poison = min(100.0, max(0.0, self.poison))
        mult = 1.0
        if self.heat_coeff_start != 0 and self.core_heat >= self.heat_coeff_start:
            prog = min(1.0, (self.core_heat - self.heat_coeff_start) / self.heat_coeff_length)
            mult = math.sin((prog * math.pi + math.pi) / 2.0)
        enrich = self.get_enrichment() * mult
        f = in_flux * reactivity_mod_by_enrichment(enrich, self.dep_func)
        out = reactivity_func(self.burn_func, f, enrich, self.reactivity, self.self_rate)
        out *= DIALS["reactivity_mod"]
        self.fuel_yield = max(0.0, self.fuel_yield - in_flux)
        self.core_heat = _rectify(self.core_heat + out * self.heat_coeff)
        self.out_flux = out
        return out

    def update_heat(self):
        """HBM updateHeat()：芯→壳，diffusion 系数。"""
        if self.core_heat > self.hull_heat:
            mid = (self.core_heat - self.hull_heat) / 2.0
            d = mid * self.diffusion * DIALS["fuel_diffusion_mod"]
            self.core_heat = _rectify(self.core_heat - d)
            self.hull_heat = _rectify(self.hull_heat + d)

    def provide_heat(self, hull_heat):
        """HBM provideHeat()：壳→柱体。熔毁时芯壳均分。"""
        if self.hull_heat > self.melting_point:
            avg = (hull_heat + self.hull_heat + self.core_heat) / 3.0
            self.core_heat = _rectify(avg)
            self.hull_heat = _rectify(avg)
            return avg - hull_heat
        if self.hull_heat <= hull_heat:
            return 0.0
        ret = (self.hull_heat - hull_heat) / 2.0 * DIALS["heat_provision"]
        self.hull_heat = _rectify(self.hull_heat - ret)
        return ret


# ---- HBM 蒸汽等级（TileEntityRBMKBoiler.getHeatFromSteam/getFactorFromSteam）----
# (高温阈值°C, 蒸汽倍率factor)：STEAM=100/1, HOT=300/10, SUPER=450/100, ULTRA=600/1000
STEAM_GRADES = ((100.0, 1.0, "蒸汽"), (300.0, 10.0, "热蒸汽"),
                (450.0, 100.0, "过热蒸汽"), (600.0, 1000.0, "超热蒸汽"))
BOILER_HEAT_CONSUMPTION = 0.1   # HBM RBMKDials KEY_BOILER_HEAT_CONSUMPTION=0.1 (HEAT_PER_MB_WATER)


class Column:
    """RBMK 网格柱体（HBM TileEntityRBMKBase）。"""
    __slots__ = ("ctype", "heat", "rod", "level", "target_level", "moderated",
                 "feed_water", "steam_amount", "steam_grade", "steam_rate")

    def __init__(self, ctype, fuel="MEU"):
        self.ctype = ctype
        self.heat = AMBIENT
        self.rod = FuelRod(fuel) if ctype in (FUEL, FUEL_SIM, BREEDER) else None
        # HBM 控制棒 level = 抽出度：1=全抽出(中子透过)，0=全插入(吸收)
        self.level = 1.0 if ctype in (CONTROL, CONTROL_AUTO) else 0.0
        self.target_level = self.level
        self.moderated = (ctype == MODERATOR)
        # 蒸汽通道水/汽罐（HBM TileEntityRBMKBoiler: feed=10000, steam=1000000）
        self.feed_water = 10000.0 if ctype in (BOILER, HEATEX) else 0.0
        self.steam_amount = 0.0
        self.steam_grade = 0          # 0..3 对应 STEAM_GRADES
        self.steam_rate = 0.0         # 本 tick 产汽量（统计用）

    def produce_steam(self):
        """HBM TileEntityRBMKBoiler.updateEntity() 蒸汽生产，返回本 tick 产汽量。"""
        if self.ctype not in (BOILER, HEATEX) or self.feed_water <= 0:
            return 0.0
        heat_cap, factor, _ = STEAM_GRADES[min(self.steam_grade, 3)]
        heat_provided = self.heat - heat_cap
        if heat_provided <= 0:
            return 0.0
        # HBM: waterUsed = floor(heatProvided / HEAT_PER_MB_WATER)
        water_used = min(self.feed_water, heat_provided / BOILER_HEAT_CONSUMPTION)
        if water_used <= 0:
            return 0.0
        # HBM: steamProduced = floor(waterUsed * 100 / steamFactor)
        steam_produced = water_used * 100.0 / factor
        self.feed_water -= water_used
        self.steam_amount = min(1_000_000.0, self.steam_amount + steam_produced)
        self.heat -= water_used * BOILER_HEAT_CONSUMPTION   # 产汽带走热量（冷却堆芯）
        self.steam_rate = steam_produced
        return steam_produced

    def move_toward_target(self):
        """HBM TileEntityRBMKControl：level 以 speed=0.00277/tick 向 target 移动。"""
        if self.ctype not in (CONTROL, CONTROL_AUTO):
            return
        sp = DIALS["control_speed"]
        if self.level < self.target_level:
            self.level = min(self.target_level, self.level + sp)
        elif self.level > self.target_level:
            self.level = max(self.target_level, self.level - sp)


class RBMKCore:
    """15×15 RBMK 堆芯深度模拟（HBM 方程逐条实现）。"""

    GRID = GRID
    CENTER = CENTER

    def __init__(self, fuel="MEU"):
        self.fuel = fuel
        self.grid = [[None] * GRID for _ in range(GRID)]
        self._default_layout(fuel)
        self.time = 0.0
        self.step_count = 0
        self.total_flux = 0.0
        self.steam_total = 0.0
        self.max_heat = AMBIENT
        self.melted = False
        self.az5 = False

    def _default_layout(self, fuel):
        """通用 RBMK：外圈反射层 → 硼吸收体 → 控制棒/石墨 → 燃料通道。"""
        for i in range(GRID):
            for j in range(GRID):
                d = max(abs(i - CENTER), abs(j - CENTER))
                if d >= 7:
                    t = REFLECTOR
                elif d == 6:
                    t = ABSORBER
                elif d == 5:
                    # 蒸汽通道环（HBM Boiler）：燃料区外围一圈锅炉，把热量变成蒸汽
                    if (i + j) % 3 == 0:
                        t = BOILER
                    else:
                        t = CONTROL if (i + j) % 2 == 0 else MODERATOR
                else:
                    if (i == CENTER and j == CENTER):
                        t = FUEL               # 中心点火通道（放 RaBe 中子源）
                    elif (i + j) % 2 == 0:
                        t = CONTROL          # 控制棒密集穿插燃料区（真实 RBMK 控制棒格栅）
                    elif (i + j) % 5 == 0:
                        t = MODERATOR
                    else:
                        t = FUEL
                self.grid[i][j] = Column(t, fuel)

    def set_control(self, i, j, level):
        """设置控制棒目标抽出度：0=全插入(吸收)，1=全抽出(透过)。"""
        c = self.grid[i][j]
        if c and c.ctype in (CONTROL, CONTROL_AUTO):
            c.target_level = min(1.0, max(0.0, level))

    def set_all_control(self, level):
        for i in range(GRID):
            for j in range(GRID):
                self.set_control(i, j, level)

    def az5_scram(self):
        """AЗ-5：所有控制棒全插入（level→0），链式反应中断。"""
        self.az5 = True
        self.set_all_control(0.0)

    def _neighbors(self, i, j):
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ni, nj = i + di, j + dj
            if 0 <= ni < GRID and 0 <= nj < GRID:
                yield ni, nj

    def _launch_stream(self, si, sj, di, dj, quantity, ratio):
        """HBM RBMKNeutronStream：中子流沿方向逐格走 fluxRange 格。"""
        fr = DIALS["flux_range"]
        moderated = 0
        q, r = quantity, ratio
        for step in range(1, fr + 1):
            if q <= 0:
                return
            ni, nj = si + di * step, sj + dj * step
            if not (0 <= ni < GRID and 0 <= nj < GRID):
                return
            col = self.grid[ni][nj]
            if col is None:
                continue
            # 石墨慢化（HBM: ratio *= (1-eff)，默认eff=1 → 完全慢化）
            if col.ctype == MODERATOR:
                moderated += 1
                r *= (1.0 - DIALS["moderator_efficiency"])
            if col.rod is not None:
                col.rod.receive_flux(q, r)   # 燃料柱接收中子
                return
            if col.ctype in (CONTROL, CONTROL_AUTO):
                if col.level > 0.0:
                    q *= col.level           # HBM: flux *= level
                    continue
                return                       # level=0 完全吸收
            if col.ctype == REFLECTOR:
                if r > 0 and moderated > 0:
                    for _ in range(moderated):
                        r *= (1.0 - DIALS["moderator_efficiency"])
                eff = DIALS["reflector_efficiency"]
                if eff != 1.0:
                    q *= eff
                    continue
                src = self.grid[si][sj]
                if src and src.rod:
                    src.rod.receive_flux(q, r)
                return
            if col.ctype == ABSORBER:
                col.heat += DIALS["absorber_heat_conversion"] * q
                if DIALS["absorber_efficiency"] == 1.0:
                    return
                q *= DIALS["absorber_efficiency"]

    def step(self, dt=1.0):
        """推进 tick：控制棒移动 → burn/产热 → 中子4方向传播 → 热扩散/冷却。"""
        if self.melted:
            return
        self.step_count += 1
        self.time += dt

        # 0) 控制棒向目标移动
        for i in range(GRID):
            for j in range(GRID):
                if self.grid[i][j]:
                    self.grid[i][j].move_toward_target()

        # 1) 燃料柱：fluxFromType → burn → updateHeat → provideHeat → 记录待传播中子
        to_launch = []
        total = 0.0
        for i in range(GRID):
            for j in range(GRID):
                col = self.grid[i][j]
                if col is None or col.rod is None:
                    continue
                rod = col.rod
                # 中心点火中子源（模拟 HBM RaBe 外部源）；AZ-5 后切断
                if i == CENTER and j == CENTER and not self.az5:
                    rod.receive_flux(DIALS["neutron_source"], 1.0)
                flux_in = rod.flux_from_type(rod.n_type)
                out = rod.burn(flux_in)
                rod.update_heat()
                col.heat += rod.provide_heat(col.heat)
                # 游戏化：燃料芯直接向柱体传热（真实堆中燃料棒热量经包壳→冷却剂，
                # HBM 用 diffusion 很慢；这里加速让锅炉能实际产汽）
                col.heat += rod.core_heat * 0.08
                rod.last_flux_quantity = rod.flux_quantity
                rod.last_flux_ratio = rod.flux_ratio
                rod.flux_quantity = 0.0
                rod.flux_ratio = 0.0
                total += rod.out_flux
                if out > 0:
                    ratio_out = 1.0 if rod.r_type == FAST else 0.0
                    to_launch.append((i, j, out, ratio_out))
        self.total_flux = total

        # 1b) 蒸汽通道产汽（HBM Boiler）：热量→蒸汽，消耗水并带走堆芯热量
        self.steam_total = 0.0
        for i in range(GRID):
            for j in range(GRID):
                col = self.grid[i][j]
                if col and col.ctype in (BOILER, HEATEX):
                    self.steam_total += col.produce_steam()

        # 2) 中子四方向传播
        for si, sj, q, r in to_launch:
            share = q / 4.0
            self._launch_stream(si, sj, 1, 0, share, r)
            self._launch_stream(si, sj, -1, 0, share, r)
            self._launch_stream(si, sj, 0, 1, share, r)
            self._launch_stream(si, sj, 0, -1, share, r)

        # 3) 热扩散 + 被动冷却
        step = DIALS["column_heat_flow"]
        for i in range(GRID):
            for j in range(GRID):
                col = self.grid[i][j]
                if col is None:
                    continue
                nb = [self.grid[ni][nj] for ni, nj in self._neighbors(i, j) if self.grid[ni][nj]]
                if nb:
                    avg = (col.heat + sum(x.heat for x in nb)) / (len(nb) + 1)
                    col.heat += (avg - col.heat) * step
                # 被动冷却：HBM 按数量和位置分级，极小；游戏化取 0.15/tick
                col.heat = max(AMBIENT, col.heat - 0.15)
                if col.rod:
                    if col.rod.hull_heat >= col.rod.melting_point:
                        self.melted = True
                    mx = max(col.heat, col.rod.core_heat, col.rod.hull_heat)
                else:
                    mx = col.heat
                if mx > self.max_heat:
                    self.max_heat = mx

    def avg_temp(self):
        vals = [self.grid[i][j].rod.core_heat for i in range(GRID) for j in range(GRID)
                if self.grid[i][j] and self.grid[i][j].rod]
        return sum(vals) / len(vals) if vals else AMBIENT

    def avg_hull_temp(self):
        vals = [self.grid[i][j].rod.hull_heat for i in range(GRID) for j in range(GRID)
                if self.grid[i][j] and self.grid[i][j].rod]
        return sum(vals) / len(vals) if vals else AMBIENT

    def avg_xenon(self):
        vals = [self.grid[i][j].rod.poison for i in range(GRID) for j in range(GRID)
                if self.grid[i][j] and self.grid[i][j].rod]
        return sum(vals) / len(vals) if vals else 0.0

    def avg_enrichment(self):
        vals = [self.grid[i][j].rod.get_enrichment() for i in range(GRID) for j in range(GRID)
                if self.grid[i][j] and self.grid[i][j].rod]
        return sum(vals) / len(vals) if vals else 0.0

    def fuel_count(self):
        return sum(1 for i in range(GRID) for j in range(GRID)
                   if self.grid[i][j] and self.grid[i][j].rod)

    def control_count(self):
        return sum(1 for i in range(GRID) for j in range(GRID)
                   if self.grid[i][j] and self.grid[i][j].ctype in (CONTROL, CONTROL_AUTO))

    def avg_control_level(self):
        vals = [self.grid[i][j].level for i in range(GRID) for j in range(GRID)
                if self.grid[i][j] and self.grid[i][j].ctype in (CONTROL, CONTROL_AUTO)]
        return sum(vals) / len(vals) if vals else 0.0

    def boiler_count(self):
        return sum(1 for i in range(GRID) for j in range(GRID)
                   if self.grid[i][j] and self.grid[i][j].ctype in (BOILER, HEATEX))

    def total_steam(self):
        return sum(self.grid[i][j].steam_amount for i in range(GRID) for j in range(GRID)
                   if self.grid[i][j] and self.grid[i][j].ctype in (BOILER, HEATEX))

    def steam_grade_name(self):
        # 取产量最高的锅炉的蒸汽等级名
        best, name = -1.0, "—"
        for i in range(GRID):
            for j in range(GRID):
                col = self.grid[i][j]
                if col and col.ctype in (BOILER, HEATEX) and col.steam_amount > best:
                    best = col.steam_amount
                    name = STEAM_GRADES[min(col.steam_grade, 3)][2]
        return name if best > 0 else "—"

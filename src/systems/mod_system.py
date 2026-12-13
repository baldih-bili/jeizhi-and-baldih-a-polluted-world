"""武器改装系统（M10）：改装件按槽位安装，提供属性加成。"""


class ModSystem:
    """管理改装件定义与安装状态。改装加成写入 WeaponState.mods。"""

    def __init__(self, config):
        self.config = config
        self.load(config)

    def load(self, config):
        data = config.get("mods.json")
        self.mods = {m["id"]: m for m in data.get("mods", [])}
        self.slots = data.get("slots", ["barrel", "core", "sight", "grip", "special"])

    def reload_config(self, config):
        self.load(config)

    def get_mod(self, mod_id):
        return self.mods.get(mod_id)

    def install(self, weapon_state, mod_id):
        """安装改装件到武器。返回 (成功, 消息)。"""
        mod = self.mods.get(mod_id)
        if not mod:
            return False, "未知改装件"
        slot = mod["slot"]
        old = weapon_state.mods.get(slot)
        weapon_state.mods[slot] = mod_id
        # 重算属性加成
        self._recompute(weapon_state)
        if old:
            return True, f"{mod['name']} 已替换旧{slot}改装"
        return True, f"已安装 {mod['name']}"

    def uninstall(self, weapon_state, slot):
        if slot in weapon_state.mods:
            del weapon_state.mods[slot]
            self._recompute(weapon_state)
            return True
        return False

    def _recompute(self, weapon_state):
        """根据已安装改装件重新计算属性加成。

        加成写入 weapon_state.mods 的 'bonus' 子字典（由 WeaponState.stat 读取）；
        特殊效果合并进 'effects'（布尔取或、数值累加）。
        """
        bonus = {}
        effects = {}
        for slot, mod_id in list(weapon_state.mods.items()):
            if slot in ("bonus", "effects"):
                continue
            mod = self.mods.get(mod_id)
            if not mod:
                continue
            for k, v in mod.get("stats", {}).items():
                bonus[k] = bonus.get(k, 0) + v
            for k, v in (mod.get("effects") or {}).items():
                if isinstance(v, bool):
                    effects[k] = effects.get(k, False) or v
                elif isinstance(v, (int, float)):
                    effects[k] = max(effects.get(k, 0), v) if k in ("reveal_sources",) \
                        else effects.get(k, 0) + v
                else:
                    effects[k] = v
        weapon_state.mods["bonus"] = bonus
        weapon_state.mods["effects"] = effects

    def effects_of(self, weapon_state):
        return weapon_state.mods.get("effects", {})

    def bonus_of(self, weapon_state):
        return weapon_state.mods.get("bonus", {})

    def restore(self, weapon_state, mod_map):
        """读档恢复：用 {槽位: 改装件id} 覆盖武器改装并重算加成。"""
        weapon_state.mods = {}
        for slot, mod_id in (mod_map or {}).items():
            if mod_id in self.mods:
                weapon_state.mods[slot] = mod_id
        self._recompute(weapon_state)

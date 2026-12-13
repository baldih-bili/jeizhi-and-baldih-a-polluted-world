"""存档系统（M7）。

- **多存档槽**：save_0 / save_1 / save_2（手动）+ save_auto（自动存档）。
- **自动存档**：进入区域、击败 Boss、解谜成功时自动写入 AUTO 槽。
- 存档内容：玩家状态、背包、武器（含改装）、当前区域、迷雾探索、已清 Boss、
  已解锁区域、机关解谜状态、剧情 flags —— 读档后世界状态可完整恢复。
"""

import json
import os
import time

from src.core.paths import saves_dir


class SaveSystem:
    AUTO_SLOT = "auto"

    def __init__(self, config, slots=3):
        self.config = config
        self.slots = slots
        os.makedirs(self.dir, exist_ok=True)

    # -------------------------------------------------- 路径
    @property
    def dir(self):
        return saves_dir()

    def path(self, slot):
        return os.path.join(self.dir, f"save_{slot}.json")

    def slot_ids(self):
        return [str(i) for i in range(self.slots)] + [self.AUTO_SLOT]

    # -------------------------------------------------- 查询
    def has_any_save(self):
        return any(os.path.exists(self.path(s)) for s in self.slot_ids())

    def info(self, slot):
        """返回槽位摘要（不存在返回 None）。"""
        p = self.path(slot)
        if not os.path.exists(p):
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
        return {
            "slot": slot,
            "label": d.get("label", ""),
            "region": d.get("region_name", "?"),
            "timestamp": d.get("timestamp", 0),
            "time_str": time.strftime("%m-%d %H:%M", time.localtime(d.get("timestamp", 0))),
            "health": d.get("player", {}).get("health", 0),
            "contamination": d.get("player", {}).get("contamination", 0),
        }

    def list_saves(self):
        return [(s, self.info(s)) for s in self.slot_ids()]

    def latest_slot(self):
        """时间最新的槽位 id（用于「继续游戏」）。"""
        best, best_t = None, -1
        for s in self.slot_ids():
            i = self.info(s)
            if i and i["timestamp"] > best_t:
                best, best_t = s, i["timestamp"]
        return best

    # -------------------------------------------------- 保存
    def save(self, game, slot=0, label="手动存档"):
        rm = game.region_mgr
        data = {
            "version": 3,
            "timestamp": time.time(),
            "label": label,
            "region_id": rm.current_id,
            "region_name": (rm.current or {}).get("name", ""),
            "player": {
                "x": game.player.x,
                "y": game.player.y,
                "health": game.player.health,
                "contamination": game.player.contamination,
            },
            "inventory": [
                {"id": s.item.id, "amount": s.amount}
                for s in game.inventory.slots if s is not None
            ],
            "weapon": {
                "current": game.weapon.current,
                "ammo": [w.ammo for w in game.weapon.weapon_states],
                "reserve": [w.reserve for w in game.weapon.weapon_states],
                "mods": [
                    {k: v for k, v in (getattr(ws, "mods", {}) or {}).items()
                     if k not in ("bonus", "effects")}
                    for ws in game.weapon.weapon_states
                ],
                # 废料数值优化：累计增量 + 已优化次数（不可撤回，必须入档）
                "upgrades": [dict(getattr(ws, "upgrades", {}) or {})
                             for ws in game.weapon.weapon_states],
                "upgrade_levels": [dict(getattr(ws, "upgrade_levels", {}) or {})
                                   for ws in game.weapon.weapon_states],
            },
            # 世界状态
            "explored": {rid: sorted(list(cells)) for rid, cells in rm.explored.items()},
            "cleared_bosses": sorted(rm.cleared_bosses),
            "unlocked": sorted(rm.unlocked),
            "solved_puzzles": sorted(getattr(rm, "solved_puzzles", set()) or []),
            # 已刷出「改装配件箱」的区域（避免往返刷件）
            "mod_caches": sorted(getattr(game, "mod_cache_regions", set()) or []),
            "flags": sorted(getattr(game.dialogs, "flags", set()) or []),
            "quests": game.quests.to_save() if hasattr(game, "quests") else {},
            "shop_sold": [g["sold"] for g in getattr(game.shop, "goods", [])],
            # 反应堆热工 + 关闭序列状态（温度 / 护盾 / 熔毁倒计时 / 控制台 / 阶段）
            "reactor": (game.reactor.to_save() if hasattr(game.reactor, "to_save")
                        else {}),
            # NPC 交谈状态（跨区域持久）—— 任务书要求恢复「NPC 状态」
            "npcs_talked": sorted(getattr(game, "npc_talked", set()) or []),
            # 卡关提示进度（停留时长 / 已给提示等级）
            "hint": {
                "stuck_time": getattr(game, "stuck_time", 0.0),
                "level": getattr(game, "hint_level", 0),
            },
            # 各区域存活敌人快照（区域往返 / 读档后不重复刷新）
            "region_enemies": (game.serialize_enemies()
                               if hasattr(game, "serialize_enemies") else {}),
        }
        try:
            with open(self.path(slot), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return True
        except OSError as e:
            print(f"[Save] 保存失败: {e}")
            return False

    def auto_save(self, game, reason="自动存档"):
        """自动存档（进区域 / 击败 Boss / 解谜成功）。联机对局跳过。"""
        lan = getattr(game, "lan", None)
        if lan is not None and getattr(lan, "mode", "off") in ("host", "client"):
            return False
        ok = self.save(game, self.AUTO_SLOT, label=reason)
        if ok:
            print(f"[Save] 自动存档触发：{reason}")
        return ok

    # -------------------------------------------------- 读取
    def load(self, game, slot=0):
        p = self.path(slot)
        if not os.path.exists(p):
            return False
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"[Save] 读取失败: {e}")
            return False

        rm = game.region_mgr
        # 1) 世界状态先恢复（区域解锁 / 迷雾 / Boss 清除）
        rid = data.get("region_id") or rm.region_defs[0]["id"]
        rm.explored = {k: set(tuple(c) for c in v) for k, v in (data.get("explored") or {}).items()}
        rm.cleared_bosses = set(data.get("cleared_bosses") or [])
        rm.unlocked = set(data.get("unlocked") or [rid])
        rm.solved_puzzles = set(data.get("solved_puzzles") or [])
        if hasattr(game, "mod_cache_regions"):
            game.mod_cache_regions = set(data.get("mod_caches") or [])
        if hasattr(game.dialogs, "flags"):
            game.dialogs.flags = set(data.get("flags") or [])
        # NPC 交谈状态：必须在 _load_region 之前恢复（_spawn_npcs 会据其还原 talked）
        if hasattr(game, "npc_talked"):
            game.npc_talked = set(data.get("npcs_talked") or [])
        # 各区域敌人快照：同样须在 _load_region 之前恢复（_spawn_enemies 取用当前区域）
        if hasattr(game, "restore_enemy_snapshot"):
            game.restore_enemy_snapshot(data.get("region_enemies"))
        # 任务与商店库存
        if hasattr(game, "quests"):
            game.quests.from_save(data.get("quests"))
        if hasattr(game, "shop"):
            for i, g in enumerate(game.shop.goods):
                sold = data.get("shop_sold") or []
                g["sold"] = sold[i] if i < len(sold) else 0

        # 2) 载入区域（会重建敌人/NPC；Boss 已在 cleared 中则不再刷；已解机关保持已解）
        game._load_region(rid)

        # 3) 玩家
        pl = data.get("player", {})
        game.player.x = pl.get("x", game.player.x)
        game.player.y = pl.get("y", game.player.y)
        game.player.health = pl.get("health", game.player.max_health)
        game.player.contamination = pl.get("contamination", 0.0)

        # 4) 背包
        game.inventory.slots = [None] * game.inventory.capacity
        for entry in data.get("inventory", []):
            game.inventory.add(entry["id"], entry.get("amount", 1))

        # 5) 武器 + 改装
        w = data.get("weapon", {})
        game.weapon.current = min(w.get("current", 0), len(game.weapon.weapon_states) - 1)
        for i, ws in enumerate(game.weapon.weapon_states):
            if i < len(w.get("ammo", [])):
                ws.ammo = w["ammo"][i]
            if i < len(w.get("reserve", [])):
                ws.reserve = w["reserve"][i]
        mods = w.get("mods") or []
        for idx, mod_map in enumerate(mods):
            if idx < len(game.weapon.weapon_states) and isinstance(mod_map, dict):
                game.mods.restore(game.weapon.weapon_states[idx], mod_map)

        # 5b) 废料数值优化（旧档没有这两段 → 视为从未优化）
        ups = w.get("upgrades") or []
        lvs = w.get("upgrade_levels") or []
        for idx, ws in enumerate(game.weapon.weapon_states):
            ws.upgrades, ws.upgrade_levels = {}, {}
            if idx < len(ups) and isinstance(ups[idx], dict):
                ws.upgrades = {k: float(v) for k, v in ups[idx].items()
                               if isinstance(v, (int, float))}
            if idx < len(lvs) and isinstance(lvs[idx], dict):
                ws.upgrade_levels = {k: int(v) for k, v in lvs[idx].items()
                                     if isinstance(v, (int, float))}

        # 6) 反应堆状态（温度 / 护盾 / 危机链阶段 / 控制台）
        rstate = data.get("reactor")
        if rstate and hasattr(game, "reactor"):
            if hasattr(game.reactor, "from_save"):
                game.reactor.from_save(rstate)
            else:
                rc = game.reactor
                rc.meltdown = bool(rstate.get("meltdown", False))

        # 7) 卡关提示进度（停留时长 / 已给提示等级）
        hs = data.get("hint") or {}
        if hasattr(game, "stuck_time"):
            game.stuck_time = float(hs.get("stuck_time", 0.0))
            game.hint_level = int(hs.get("level", 0))
            game.hint_text = ""
            if game.hint_level > 0:
                pz = game._unsolved_puzzle() if hasattr(game, "_unsolved_puzzle") else None
                hints = (pz.data.get("hints") or []) if pz else []
                if hints:
                    game.hint_text = hints[min(game.hint_level, len(hints)) - 1]

        game.camera.snap(game.player.x, game.player.y)
        game._death_handled = False
        return True

    def delete(self, slot):
        p = self.path(slot)
        if os.path.exists(p):
            os.remove(p)
            return True
        return False

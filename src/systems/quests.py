"""任务日志系统（M11）。

主线任务开局激活，支线在满足 `activate_on`（region / flag）后激活。
目标完成由游戏事件信号驱动（进入区域 / 击败 Boss / 解开机关 / 获得剧情 flag /
完成反应堆关闭）。全部定义在 data/quests.json，代码零硬编码。
"""


class QuestSystem:
    def __init__(self, config):
        self.config = config
        self.load(config)
        self.reset()

    # -------------------------------------------------- 载入
    def load(self, config):
        data = config.get("quests.json")
        self.defs = {q["id"]: q for q in data.get("quests", [])}
        self.order = [q["id"] for q in data.get("quests", [])]

    def reload_config(self, config):
        self.load(config)

    def reset(self):
        self.active = set()
        self.done = set()
        self.objectives = {}          # quest_id -> {obj_id: bool}
        for q in self.defs.values():
            if q.get("active_from_start"):
                self.active.add(q["id"])
                self.objectives[q["id"]] = {o["id"]: False for o in q.get("objectives", [])}

    # -------------------------------------------------- 事件信号
    def on_region(self, region_id, on_complete=None):
        self._check(on_complete, region=region_id)

    def on_boss(self, boss_id, on_complete=None):
        self._check(on_complete, boss=boss_id)

    def on_puzzle(self, puzzle_type, on_complete=None):
        self._check(on_complete, puzzle_type=puzzle_type)

    def on_flag(self, flag, on_complete=None):
        # flag 既可能激活支线，也可能完成任务目标
        self._activate_by({"flag": flag})
        self._check(on_complete, flag=flag)

    def on_reactor(self, finished, on_complete=None):
        if finished:
            self._check(on_complete, reactor=True)

    # -------------------------------------------------- 内部
    def _activate_by(self, cond):
        for qid, q in self.defs.items():
            if qid in self.active:
                continue
            act = q.get("activate_on") or {}
            if act and self._match(act, cond):
                self.active.add(qid)
                self.objectives[qid] = {o["id"]: False for o in q.get("objectives", [])}

    @staticmethod
    def _match(cond, signal):
        """cond（定义条件）与 signal（事件）是否有共同键且值相等。"""
        for k, v in cond.items():
            if k in signal and signal[k] == v:
                return True
        return False

    def _check(self, on_complete, **signal):
        # 先尝试激活支线
        self._activate_by({k: signal[k] for k in signal if k in ("region", "flag")})
        for qid in list(self.active):
            if qid in self.done:
                continue
            q = self.defs[qid]
            for obj in q.get("objectives", []):
                if self.objectives[qid].get(obj["id"]):
                    continue
                if self._match(obj, signal):
                    self.objectives[qid][obj["id"]] = True
                    if on_complete:
                        on_complete(q, obj)
            if all(self.objectives[qid].values()):
                self.done.add(qid)
                if on_complete:
                    on_complete(q, None)

    # -------------------------------------------------- 查询
    def active_quests(self):
        return [self.defs[qid] for qid in self.order if qid in self.active and qid not in self.done]

    def all_visible_quests(self):
        """日志界面用：激活中 + 已完成。"""
        out = []
        for qid in self.order:
            if qid in self.active:
                out.append(self.defs[qid])
        return out

    def objective_state(self, qid):
        return self.objectives.get(qid, {})

    def completed_count(self):
        return len(self.done)

    def total_count(self):
        return len(self.defs)

    def current_hint(self):
        """HUD 显示：当前任务的第一条未完成目标。"""
        for qid in self.order:
            if qid in self.active and qid not in self.done:
                q = self.defs[qid]
                for obj in q.get("objectives", []):
                    if not self.objectives[qid].get(obj["id"]):
                        return q["name"], obj["text"]
        return None, None

    # -------------------------------------------------- 存档
    def to_save(self):
        return {
            "active": sorted(self.active),
            "done": sorted(self.done),
            "objectives": {k: {o: bool(v) for o, v in d.items()}
                           for k, d in self.objectives.items()},
        }

    def from_save(self, data):
        self.reset()
        if not data:
            return
        self.active = set(data.get("active") or []) | {
            qid for qid, q in self.defs.items() if q.get("active_from_start")}
        self.done = set(data.get("done") or [])
        self.objectives = {k: {o: bool(v) for o, v in d.items()}
                           for k, d in (data.get("objectives") or {}).items()}
        for qid in self.active:
            self.objectives.setdefault(
                qid, {o["id"]: False for o in self.defs[qid].get("objectives", [])})

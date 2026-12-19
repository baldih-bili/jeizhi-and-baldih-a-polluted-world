"""新手教学系统：训练模拟舱的步骤推进与动作检测。

步骤来自 `data/tutorial.json`：
- `mode = "card"`：说明卡 / 剧情，由 `TutorialCardState` 全屏显示并暂停世界；
- `mode = "act"` ：世界继续运行，HUD 显示提示条，完成 goal 后自动推进。

动作计数：射击 / 换弹 / 拾取 / 击杀 / Boss 伤害 / 出口交互 由 GameManager
在各事件点调用 `notify(kind)` 累加；移动距离与辐射暴露由本系统每帧采样。
"""

import math


class TutorialSystem:
    def __init__(self, config=None):
        self.steps = []
        self.index = 0
        self.active = False
        self.skip_hint = "Esc 跳过教学"
        self.region = "training_sim"
        self.stats = {}
        self.last_pos = None
        self.load(config)

    # ------------------------------------------------------ 配置
    def load(self, config):
        if config is None:
            return
        raw = config.get("tutorial.json") or {}
        self.steps = raw.get("steps") or []
        self.skip_hint = raw.get("skip_hint", self.skip_hint)
        self.region = raw.get("region", self.region)

    def reload_config(self, config):
        self.load(config)

    # ------------------------------------------------------ 生命周期
    def start(self):
        self.active = bool(self.steps)
        self.index = 0
        self.stats = {}
        self.last_pos = None

    def stop(self):
        self.active = False
        self.stats = {}
        self.last_pos = None

    @property
    def step(self):
        if 0 <= self.index < len(self.steps):
            return self.steps[self.index]
        return None

    @property
    def mode(self):
        s = self.step
        return s.get("mode") if s else None

    @property
    def finished(self):
        return self.index >= len(self.steps)

    def progress(self):
        return self.index, len(self.steps)

    # ------------------------------------------------------ 事件计数
    def notify(self, kind, amount=1):
        if not self.active:
            return
        self.stats[kind] = self.stats.get(kind, 0) + amount

    def goal_progress(self):
        """当前 act 步骤的 (已完成, 需要)，用于 HUD 进度显示。"""
        s = self.step
        if not s:
            return 0.0, 1.0
        goal = s.get("goal") or {}
        return float(self.stats.get(goal.get("type"), 0)), float(goal.get("value", 1))

    # ------------------------------------------------------ 每帧
    def update(self, dt, game):
        if not self.active:
            return
        s = self.step
        if s is None:
            return
        if s.get("mode") != "act":
            # 卡片模式：不采样移动，避免"暂停时偷偷累计"
            self.last_pos = None
            return
        goal = s.get("goal") or {}
        kind = goal.get("type")
        if kind == "move":
            self._track_move(game)
        elif kind == "radiation":
            rate = float(getattr(game.radiation, "current_rate", 0.0))
            if rate >= float(goal.get("threshold", 4.0)):
                self.stats["radiation"] = max(self.stats.get("radiation", 0), 1)
        if self._goal_met(goal):
            self.advance(game)

    def _track_move(self, game):
        p = game.player
        pos = (p.x, p.y)
        if self.last_pos is not None:
            dist = math.hypot(pos[0] - self.last_pos[0], pos[1] - self.last_pos[1])
            if dist < 120:      # 过滤区域切换 / 传送造成的大跳变
                self.stats["move"] = self.stats.get("move", 0.0) + dist
        self.last_pos = pos

    def _goal_met(self, goal):
        kind = goal.get("type")
        need = float(goal.get("value", 1))
        return float(self.stats.get(kind, 0)) >= need

    # ------------------------------------------------------ 推进
    def advance(self, game):
        """推进到下一步。

        关键修复：头顶提示必须随步骤切换而清除。此前只 show 不 hide，
        旧提示（move/shoot/boss_hit...）会一直堆在角色头顶不消失。
        """
        # 完成当前步骤 → 立刻隐藏它对应的头顶提示（若有）
        prev = self.step
        if prev is not None:
            hide = getattr(game, "player_tip", None)
            if hide is not None:
                pid = str(prev.get("id", ""))
                for cand in (pid, "tut_" + pid):
                    hide.hide(cand)
        self.index += 1
        self.last_pos = None
        s = self.step
        if s is None:
            self._finish(game)
            return
        # 进入新步骤前再清一次，避免卡片步骤残留的提示跨步显示
        hide = getattr(game, "player_tip", None)
        if hide is not None:
            hide.hide_all()
        if s.get("mode") == "card":
            game.open_tutorial_card()
        else:
            game.close_tutorial_card()

    def _finish(self, game):
        self.active = False
        game.finish_tutorial()

    def skip(self, game):
        """跳过剩余教学（直接结算进入实战）。"""
        self.index = len(self.steps)
        self._finish(game)

"""游戏状态：枚举与状态基类。

状态机负责拦截输入、控制游戏逻辑更新是否进行、负责 UI 渲染。
GameManager 只维护当前状态与切换，不承载各界面具体逻辑。
"""

from enum import Enum, auto


class GameState(Enum):
    BOOT = auto()        # 启动自检 / 资源校验下载（全屏，不可退出，v7.20）
    MENU = auto()        # 主菜单
    PLAYING = auto()     # 游戏中（世界推进）
    PAUSED = auto()      # 暂停
    INVENTORY = auto()   # 背包 / 物品
    JOURNAL = auto()     # 任务日志（M11）
    MAP = auto()         # 大地图（M 键）
    DIALOG = auto()      # NPC 对话
    PDA = auto()         # 改装工作台 / PDA
    PUZZLE = auto()      # 机关解谜交互
    TUTORIAL = auto()    # 新手教学说明卡 / 序章剧情
    TUTORIAL_CHOICE = auto()  # 开局选择：进入引导关卡 / 跳过引导直接正式关卡
    SETTINGS = auto()    # 设置界面（第三组）
    DEAD = auto()        # 死亡 / 晕厥倒地
    ENDING = auto()      # 结局
    LAN = auto()         # 局域网联机大厅（M15）
    ROOM = auto()        # 联机房间准备界面（M15）
    LOADING = auto()     # 联机开局加载场景（M15 第三阶段）
    MELTDOWN_CINEMATIC = auto()   # 反应堆熔毁专属演出（M12）
    INTRO_CINEMATIC = auto()      # 开场入场演出（反应堆启动 → 玩家舱投放 → 入图）
    VIDEO = auto()                # 联机视频演出（启动动画 / 护盾破裂，v7.8）
    CRITICAL_CINEMATIC = auto()   # 降温窗口耗尽 → 核心膨胀 + 小范围爆炸（临界阶段起手）
    SHUTDOWN_CINEMATIC = auto()   # 温度压到阈值 → 两侧绿色 冷却 对射 → 核心小爆炸 → 关机成功
    MATCH_MENU = auto()           # 联机对局菜单（不暂停世界，M15 第五阶段）


class State:
    """状态基类。

    update_world: 是否推进游戏世界（时间、敌人、辐射等）。
    update_world_in_lan: 联机对局里是否**仍然**推进世界。
        单机进背包/机关界面要暂停，这没问题；但联机里你一暂停，
        队友和怪物还在跑，一抬头世界已经变了样（甚至已经被打死了）。
        所以覆盖式界面在联机中一律「世界照跑、只冻本地输入」。
    """

    update_world = False
    update_world_in_lan = False

    def __init__(self, game):
        self.game = game

    def on_enter(self, prev_state=None):
        pass

    def on_exit(self, next_state=None):
        pass

    def handle_event(self, event):
        """处理输入事件。返回 True 表示事件已被消费。"""
        return False

    def update(self, dt):
        """状态自身的逻辑更新（UI 动画、输入轮询等）。"""
        pass

    def draw(self, surface):
        """绘制该状态自己的 UI。"""
        pass


class StateMachine:
    """轻量状态机：管理当前状态、切换与委托。"""

    def __init__(self, game):
        self.game = game
        self.states = {}
        self.current = None
        self.current_name = None

    def register(self, state_name, state):
        self.states[state_name] = state

    def change(self, state_name, **kwargs):
        if state_name not in self.states:
            print(f"[StateMachine] 未注册状态: {state_name}")
            return
        prev = self.current
        prev_name = self.current_name
        if prev is not None:
            prev.on_exit(state_name)
        self.current = self.states[state_name]
        self.current_name = state_name
        self.current.on_enter(prev_name)
        if kwargs:
            for k, v in kwargs.items():
                setattr(self.current, k, v)

    def handle_event(self, event):
        if self.current is not None:
            return self.current.handle_event(event)
        return False

    def update(self, dt):
        if self.current is not None:
            self.current.update(dt)

    def draw(self, surface):
        if self.current is not None:
            self.current.draw(surface)

    @property
    def update_world(self):
        cur = self.current
        if cur is None:
            return False
        if cur.update_world:
            return True
        if not getattr(cur, "update_world_in_lan", False):
            return False
        lan = getattr(self.game, "lan", None)
        return bool(lan is not None and getattr(lan, "in_game", False))

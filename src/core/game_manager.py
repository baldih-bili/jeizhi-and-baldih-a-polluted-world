import math
import random
import sys

import pygame

from src.audio.audio_manager import AudioManager
from src.core.assets import AssetManager
from src.core.camera import Camera
from src.core.config import Config
from src.net.lan_manager import LanSession  # noqa: E402
from src.core.game_state import GameState, StateMachine
from src.core.keys import Keymap
from src.core.quadtree import build_quadtree
from src.core.save_system import SaveSystem
from src.core.scene import Scene
from src.core.updater import Updater
from src.core.downloader import Downloader
from src.core.video_assets import VideoAssets
from src.core.version import VERSION
from src.core.states.menu import MenuState
from src.core.states.boot import BootState
from src.core.states.paused import PausedState
from src.core.states.playing import PlayingState
from src.core.states.inventory import InventoryState
from src.core.states.pda import PDAState
from src.core.states.puzzle import PuzzleState
from src.core.states.quest_log import JournalState
from src.core.states.settings_menu import SettingsState
from src.core.states.lan import LanState
from src.core.states.room import RoomState
from src.core.states.loading import LoadingState
from src.core.states.match_menu import MatchMenuState
from src.core.states.meltdown import MeltdownCinematicState
from src.core.states.intro import IntroCinematicState
from src.core.states.video import VideoState
from src.core.states.critical import CriticalCinematicState
from src.core.states.shutdown import ShutdownCinematicState
from src.core.states.tutorial_card import TutorialCardState
from src.core.states.tutorial_choice import TutorialChoiceState
from src.core.states.screens import (
    DeadState, DialogState, EndingState, MapState,
)
from src.entities.enemy import Enemy, EnemyProjectile
from src.entities.boss import Boss
from src.entities.drop import Drop
from src.entities.npc import NPC
from src.entities.player import PlayerController
from src.systems.contamination import ContaminationSystem
from src.systems.dialog_system import DialogSystem
from src.systems.inventory import Inventory
from src.systems.mod_system import ModSystem
from src.systems.particles import ParticleSystem
from src.systems.gunfeel import GunFeel, Shaker
from src.systems.decals import Decals
from src.systems.puzzle import PuzzleSystem
from src.systems.quests import QuestSystem
from src.systems.shop import ShopSystem
from src.systems.upgrade_system import UpgradeSystem
from src.systems.radiation import RadiationSystem
from src.systems.reactor_system import ReactorSystem
from src.systems.tutorial import TutorialSystem
from src.systems.weapon import WeaponSystem
from src.core.debuglog import DebugLog
from src.ui.debug_panel import DebugPanel
from src.ui.hud import UIManager
from src.ui.thought_bubble import ThoughtBubble
from src.ui.player_tip import PlayerTipSystem
from src.ui.lan_hud import LanHUD
from src.ui.chat_overlay import ChatOverlay
from src.ui.debug_console import DebugConsole, OK, ERR, WARN
from src.ui.text_input import TextInput
from src.ui.minimap import Minimap, WorldMap
from src.world.region_manager import RegionManager
from src.core.mobile_input import TouchControls, is_touch_platform

# 联机里**不暂停世界**的覆盖式界面：打开它们时队友、怪物、反应堆都照常跑，
# 只冻结本地输入。单机下这些界面依然是「暂停」的（update_world=False）。
LAN_LIVE_STATES = (GameState.INVENTORY, GameState.JOURNAL, GameState.MAP,
                   GameState.PDA, GameState.PUZZLE, GameState.DIALOG,
                   GameState.SETTINGS)


class GameManager:
    """游戏主管理器：只负责状态机管理、世界更新驱动与资源持有。

    各界面（菜单/暂停/背包/地图/对话/结局）逻辑分散在 src/core/states/。
    """

    def __init__(self):
        pygame.mixer.pre_init(22050, -16, 1, 512)
        pygame.init()

        self.config = Config()
        self.config.load_all()
        self.settings = self.config.get("settings.json")
        self.keys = Keymap(self.config)

        win = self.settings.get("window", {})
        self.sw = win.get("width", 1280)
        self.sh = win.get("height", 720)
        self.fps_target = win.get("fps", 60)
        # 移动端强制逻辑分辨率 1280x720 + SCALED/FULLSCREEN：所有 UI 都按 g.sw/g.sh 布局，
        # 缩放交给 SDL；桌面保持原样，避免改变开发时的窗口行为。
        if is_touch_platform():
            self.sw, self.sh = 1280, 720
        flags = 0
        if is_touch_platform() or win.get("fullscreen", False):
            flags |= pygame.FULLSCREEN
        if is_touch_platform() or win.get("scaled", False):
            flags |= pygame.SCALED
        self.screen = pygame.display.set_mode((self.sw, self.sh), flags)
        pygame.display.set_caption(win.get("title", "RBMK显示屏 · 原型"))
        self.touch = TouchControls((self.sw, self.sh), keymap=self.keys,
                                   force=bool((win.get("touch") or {}).get("force", False)))

        self.clock = pygame.time.Clock()
        self.running = True
        self.fps = 60.0
        self.time = 0.0
        self.mouse_screen = (self.sw // 2, self.sh // 2)
        self.mouse_held = False
        self.toast_text = ""
        self.toast_timer = 0.0
        self.quit_after = 0.0          # >0：倒计时结束后体面退出（更新装完后用）

        # 资源与系统
        self.audio = AudioManager(self.config)
        self.assets = AssetManager(self.config)
        self.camera = Camera(self.config, (self.sw, self.sh))
        # 视口离屏表面（camera.zoom 变化时由 _ensure_view 重建）
        self._view = None
        self._scaled = None
        self.scene = Scene(self.config)
        self.scene.assets = self.assets
        self.player = PlayerController(self.config, self.scene)
        self.radiation = RadiationSystem(self.config)
        self.contamination = ContaminationSystem(self.config)
        self.weapon = WeaponSystem(self.config, self.player)
        self.inventory = Inventory(self.config)
        self.puzzles = PuzzleSystem(self.config)
        self.mods = ModSystem(self.config)
        # 废料数值优化（改装台「数值优化」面板）：累积成长，独立于改装件
        self.upgrades = UpgradeSystem(self.config)
        self.particles = ParticleSystem(self.config)
        # 枪感：参数解析 / 屏幕震动 / 世界层短特效（弹孔、暴击字、枪口焰）
        self.gunfeel = GunFeel(self.config)
        self.shaker = Shaker(self.gunfeel)
        self.decals = Decals(self.config)
        self._gf_cache = (None, {})
        self._last_dt = 1.0 / 60.0
        self.dialogs = DialogSystem(self.config)
        self.dialogs.on_flag = self._on_dialog_flag
        self.dialogs.on_item = self._on_dialog_item
        self.reactor = ReactorSystem(self.config)
        self.quests = QuestSystem(self.config)
        self.shop = ShopSystem(self.config)
        self.tutorial = TutorialSystem(self.config)
        self.thought_bubble = ThoughtBubble()   # 旧气泡（保留兼容，不再作为主引导）
        self.player_tip = PlayerTipSystem(self.config)  # 《余影》式角色头顶提示系统
        self.tutorial_mode = False      # 训练模拟舱：无敌 + 污染不累积
        self.save_system = SaveSystem(self.config)
        self.lan = LanSession(self.config, self)   # 局域网联机会话（发现/房主/客户端）
        self.hud = UIManager(self.config, (self.sw, self.sh))
        self.lan_hud = LanHUD(self.config, (self.sw, self.sh))
        # 联机聊天：左侧消息列表 + 底部输入框（T 打开，世界不暂停）
        self.chat_overlay = ChatOverlay(self.config, (self.sw, self.sh))
        chat_cfg = (self.config.get("net.json") or {}).get("chat", {}) or {}
        self.chat_open = False
        self.chat_input = TextInput(int(chat_cfg.get("max_chars", 60)),
                                    placeholder="输入消息…（回车发送）")
        # 调试控制台（/ 弹出）：/temp /wuxian /dun /tp /lh —— 单人可用，联机仅房主
        self.debug_open = False
        self.debug_input = TextInput(64, placeholder="/temp 3000 · /wuxian · /dun 80 · /tp · /lh")
        self.debug_console = DebugConsole((self.sw, self.sh))
        self.cheat_god = False       # /lh 锁血无敌
        self._god_hp = None          # 锁血时记录的「应保持」血量
        self.debug = DebugPanel(self.config)
        # 运行日志（F8 / 设置里的「显示运行日志」）：持续滚动，排查相机与联机问题
        self.log = DebugLog()
        self.log.info("游戏启动 · v%s · %s" % (
            VERSION, "冻结包" if getattr(sys, "frozen", False) else "源码运行"))
        # 自动更新：清理上次留下的 .old / .part；检查动作在菜单里延迟触发
        self.updater = Updater(self.config, self)
        self.updater.cleanup()
        # 视频素材（v7.8）：两段联机过场体积太大，首次进主菜单时后台补齐
        # v7.22 起走「分片并发」：源站按连接限速 1.95MB/s，多连接才吃满带宽
        self.video_assets = VideoAssets(self.config, self)
        # 外部下载器（aria2）引导器：先取二进制、重启后接管下载，失败就回退
        self.downloader = Downloader(self)
        self.region_mgr = RegionManager(self.config)
        self.minimap = Minimap(self)
        self.world_map = WorldMap(self)

        # 辐射扫描（Q）：扫描后污染区显形 duration 秒，再 fade 秒褪色；有冷却
        self.scan_cfg = self.settings.get("scan", {})
        self.scan_timer = 0.0
        self.scan_cooldown = 0.0
        self._audio_level = "low"     # 当前区域辐射等级（供环境音调度）
        self._suppress_autosave = False   # 读档期间禁止自动存档覆盖

        # 区域过渡淡入淡出（M8）
        self.trans_cfg = self.settings.get("transition", {})
        self._fade_alpha = 0.0        # 0 透明 → 1 全黑
        self._fade_phase = None       # None / 'out' / 'hold' / 'in'
        self._fade_t = 0.0
        self._trans_target = None     # 过渡目标区域 id
        self._trans_via = "forward"   # forward=前进 / back=返回上一区域
        self.settings_prev = GameState.PLAYING   # 设置界面返回目标

        # 涉水增污（核污染水）
        wcfg = self.config.get("water.json") or {}
        self.water_rate = float(wcfg.get("contamination_per_second", 14.0))
        self.in_water = False
        self._water_sfx_t = 0.0

        # 性能：四叉树（M14）
        perf = self.settings.get("performance", {})
        self.qt_enabled = perf.get("quadtree_enabled", True)
        self.qt_work_threshold = perf.get("quadtree_work_threshold", 2500)
        self.qt_capacity = perf.get("quadtree_capacity", 8)
        self.qt_max_depth = perf.get("quadtree_max_depth", 6)

        # 世界实体
        self.enemies = []
        self.remote_players = []      # 联机队友（远端玩家，只渲染不模拟）
        self._pick_request_t = 0.0    # 客户端拾取请求节流
        self._pick_full_t = 0.0       # 「背包已满」提示节流（脚下有掉落物时每帧都会撞上）
        self.npcs = []
        self.items = []
        self.enemy_projectiles = []
        self._proj_pool = []          # 敌人投射物对象池（M14）
        self.region_enemies = {}      # region_id -> [Enemy]：离开区域时暂存，回来时恢复（不重复刷新）
        self.lost_items = {}       # 死亡掉落在其它区域的物品 {region_id: [Drop]}
        self._death_handled = False
        # 集结区（联机准备阶段）：倒地倒计时 + 复活后的短无敌
        self.downed_timer = 0.0
        self.pvp_invuln = 0.0
        # 正式推进阶段阵亡（联机）：等待复活期间冻结本地输入，复活走 lan.death_policy
        self.lan_downed = False
        self.hurt_flash = 0.0      # 覆盖式界面里的受击红框计时
        # 联机对局菜单（Esc）：**不暂停世界**，只冻结本地输入
        self.match_menu_open = False
        self.npc_talked = set()    # 已交谈过的 NPC id（跨区域持久，随存档恢复）
        self.mod_cache_regions = set()   # 已刷出改装配件箱的区域（防往返刷件）
        self.alarm_timer = 0.0     # 警报剩余时间（机关错误触发，HUD 显示）
        self.fled = False          # 是否已撤离设施（逃离结局）
        self._meltdown_done = False  # 熔毁结局只触发一次
        self._intro_after = None     # 入场演出结束后要做的事（'tutorial' / None）
        self._sfx_queue = []         # 延迟音效 [(剩余秒, 名字, pan)]（泵动护木等）
        self._flash_t = 0.0          # 整屏闪光剩余时间（狙击的蓝光）
        self._flash_dur = 0.0
        self._flash_col = None
        self._blast_seq_seen = 0     # 紧急停堆 的连爆音效节拍游标
        self._blast_beats = 0
        # 辐射转化器：吸收的污染转成的伤害加成（0~0.6，随时间衰减）
        self.rad_charge = 0.0
        self.rad_charge_cap = 0.6
        # 卡关提示：当前区域存在未解机关时累计停留时间，超时逐级给提示
        hcfg = (self.config.get("puzzles.json") or {}).get("hint", {})
        self.hint_delay = float(hcfg.get("delay", 180.0))
        self.hint_interval = float(hcfg.get("interval", 90.0))
        self.stuck_time = 0.0      # 本区域累计卡关时间（秒）
        self.hint_level = 0        # 已给出的提示条数（0 = 尚未提示）
        self.hint_text = ""        # 当前应显示的提示文本
        # 交互提示（HUD 读取）
        self.interact_prompt = ""

        # 状态机
        self.pending_lan_room = None   # 主菜单点房间 → 联机大厅接手
        self.machine = StateMachine(self)
        self._register_states()

        self._place_player_at_spawn()
        self._spawn_enemies()
        self._give_starting_items()
        self.apply_options()          # 应用设置（音量/灵敏度/画质）

        self.machine.change(GameState.MENU)
    # ---------------------------------------------------------- 初始化辅助
    def _register_states(self):
        m = self.machine
        m.register(GameState.BOOT, BootState(self))
        m.register(GameState.MENU, MenuState(self))
        m.register(GameState.PLAYING, PlayingState(self))
        m.register(GameState.PAUSED, PausedState(self))
        m.register(GameState.INVENTORY, InventoryState(self))
        m.register(GameState.JOURNAL, JournalState(self))
        m.register(GameState.MAP, MapState(self))
        m.register(GameState.PDA, PDAState(self))
        m.register(GameState.DIALOG, DialogState(self))
        m.register(GameState.DEAD, DeadState(self))
        m.register(GameState.ENDING, EndingState(self))
        m.register(GameState.PUZZLE, PuzzleState(self))
        m.register(GameState.TUTORIAL, TutorialCardState(self))
        m.register(GameState.TUTORIAL_CHOICE, TutorialChoiceState(self))
        m.register(GameState.SETTINGS, SettingsState(self))
        m.register(GameState.LAN, LanState(self))
        m.register(GameState.ROOM, RoomState(self))
        m.register(GameState.LOADING, LoadingState(self))
        m.register(GameState.MATCH_MENU, MatchMenuState(self))
        m.register(GameState.MELTDOWN_CINEMATIC, MeltdownCinematicState(self))
        m.register(GameState.INTRO_CINEMATIC, IntroCinematicState(self))
        m.register(GameState.VIDEO, VideoState(self))
        m.register(GameState.CRITICAL_CINEMATIC, CriticalCinematicState(self))
        m.register(GameState.SHUTDOWN_CINEMATIC, ShutdownCinematicState(self))

    def _place_player_at_spawn(self):
        if self.region_mgr.current is not None:
            x, y = self.region_mgr.entry_pixel()
            self.player.x, self.player.y = float(x), float(y)
            self.camera.snap(self.player.x, self.player.y)
            return
        spawn = self.scene.player_spawn
        self.player.x, self.player.y = float(spawn[0]), float(spawn[1])
        self.camera.snap(self.player.x, self.player.y)

    @property
    def local_authority(self):
        """本端是否该**自己模拟**当前地图。

        - 单机 / 房主：永远是自己；
        - 客户端：只有和房主不在同一张图时才是自己（分图探索）。

        地图状态是「谁在那张图，谁就在本机算」。分图时如果还等房主算，
        客户端既收不到敌人也打不死怪（房主的坐标是另一张图的）。
        """
        return (not self.lan.is_client_match()) or self.lan.split_world

    def _load_region(self, region_id, side="left", already_loaded=False,
                     place_player=False):
        """加载区域并同步场景/辐射源/敌人/谜题。

        参数：
        - `side`：玩家落点，'left' 左侧入口 / 'right' 右侧出口内侧（往回走时用）；
        - `already_loaded`：`region_mgr` 已经切好区域了（走门换区的路径），不再重复 load；
        - `place_player`：是否顺便把玩家挪到入口。

        **这里是唯一允许改相机边界的地方。** 曾经有一条独立的
        `_transition_to_region` 自己拼了一套加载流程、漏掉了 `camera.set_bounds`，
        结果换到第二张图后摄像机还夹在上一张图的尺寸里 —— 玩家走几步镜头就再也不动。
        现在所有换区路径都必须走这个函数。
        """
        rm = self.region_mgr
        if not already_loaded:
            # 离开前暂存本区域存活敌人 → 回头时恢复，不再重新刷
            if rm.current_id and rm.current_id != region_id:
                self.region_enemies[rm.current_id] = [e for e in self.enemies
                                                      if not e.dead]
            if not rm.load(region_id):
                self.log.err(f"区域不存在：{region_id}（保持当前区域 {rm.current_id}）")
                return False
        # 训练模拟舱：始终暂停堆芯危机（教学期间不给压力，也不显示状态条）
        if region_id == (self.tutorial.region or "training_sim"):
            self.reactor.active = False
        self.scene.load_region_tilemap(rm.current)
        # 防辐射钢门：每进入区域重置为关闭（tilemap 刚加载，门格子的碰撞是初始值）
        self._steel_door = None
        sd = rm.current.get("steel_door")
        if sd:
            self._steel_door = dict(sd)
            self._steel_door["open"] = False
        # 相机边界随地图尺寸更新（小地图居中，大地图贴边不越界）
        ts = int(rm.current.get("tile_size", 32) or 32)
        self.camera.set_bounds(self.scene.cols * ts, self.scene.rows * ts)
        # 日志：切区时把「世界尺寸 / 视口 / 相机可动范围」一次写清，
        # 相机再出现「不跟人」时能直接从日志判断是不是被夹住了。
        (cx0, cx1), (cy0, cy1) = self.camera.clamp_range()
        self.log.add("REG",
                     f"{region_id} {self.camera.bounds[0]:.0f}x{self.camera.bounds[1]:.0f} "
                     f"vp={self.camera.vw}x{self.camera.vh} "
                     f"x=[{cx0:.0f},{cx1:.0f}] y=[{cy0:.0f},{cy1:.0f}] "
                     f"z={self.camera.zoom:.1f}")
        # 落点必须在 set_bounds 之后：否则 snap 会被上一张图的边界夹住
        if place_player:
            px, py = rm.entry_pixel(side)
            self.player.x, self.player.y = float(px), float(py)
            self.camera.snap(self.player.x, self.player.y)
        # 同步辐射区到辐射系统
        self.radiation.sources = (rm.current.get("radiation_zones")
                                  or rm.current.get("sources") or [])
        # 谜题（当前区域）
        self._load_region_puzzles()
        # 换区：重置卡关计时与提示
        self.reset_stuck_hint()
        # 反应堆危机：按配置在进入指定区域时启动
        if (self.reactor.cfg.get("activate_on") == "enter_region"
                and region_id == self.reactor.cfg.get("activate_region")):
            self.reactor.start()
        # 先清理上一区域的残留（掉落 / 特效 / 子弹），**必须在 spawn 之前**：
        # `_spawn_mod_caches` 是往 self.items 里加箱子的，清晚了会把刚刷的箱子清掉
        self.items.clear()
        self.particles.clear()
        for b in self.weapon.bullets:
            self.weapon.pool.append(b)
        self.weapon.bullets = []
        self.enemy_projectiles.clear()
        # 敌人
        self._spawn_enemies()
        # 改装件箱（地图散落：每个区域 1~2 件，只刷一次）
        self._spawn_mod_caches()
        # NPC（M11）
        self._spawn_npcs()
        # 音频氛围（BGM + 环境音层）随区域/敌人变化
        self._sync_audio_mood()
        # 任务信号：抵达区域（M11）
        self.quests.on_region(region_id, self._on_quest_progress)
        # 头顶提示：切换场景组 + 触发 region 类提示（余影 UIPlayerTip 按场景分组）
        self.player_tip.set_group(region_id)
        for _t in (self.player_tip.groups.get(region_id) or []):
            if (_t.get("trigger") or {}).get("type") == "region":
                self.player_tip.show(str(_t.get("id", "")))
        # 自动存档（进入区域）
        self._auto_save(f"进入 · {rm.current.get('name', region_id)}", quiet=True)
        return True

    def _on_quest_progress(self, quest, objective):
        """任务目标推进回调：HUD 提示 + 音效。"""
        if objective is None:
            self.audio.play("quest_done")
            self.toast(f"任务完成：{quest['name']}", 2.6)
        else:
            self.audio.play("pickup")
            self.toast(f"任务进度 · {objective['text']}", 2.0)

    def _on_dialog_flag(self, flag):
        """对话产生剧情 flag → 推进/激活任务（M11）。"""
        self.quests.on_flag(flag, self._on_quest_progress)

    def _on_dialog_item(self, item_id):
        """对话授予物品（钥匙卡/道具）：入包 + 提示 + 音效。已持有则提示重复。"""
        item = self.inventory.item_defs.get(item_id)
        name = item.name if item else item_id
        if self.inventory.has(item_id):
            self.toast(f"{name} 已在背包中", 1.6)
            return
        added = self.inventory.add(item_id, 1)
        if added > 0:
            self.audio.play("pickup")
            self.toast(f"获得物品 · {name}", 2.2)
        else:
            self.toast("背包已满，无法放入 " + name, 2.0)

    def _sync_audio_mood(self):
        """按当前区域辐射等级与「Boss 是否在场」同步 BGM 与环境音层。"""
        rm = self.region_mgr
        if rm.current is None:
            return
        level = rm.current.get("radiation", "low")
        boss_active = any(e.type == "boss" and not e.dead for e in self.enemies)
        self.audio.set_mood(self.audio.mood_for_region(level, boss_active))
        self.audio.set_ambient(self.audio.ambient_for_level(level))
        self._audio_level = level

    def _load_region_puzzles(self):
        """为当前区域生成机关实例（基于 region 的 puzzle_spawns）。已解机关保持已解。"""
        from src.systems.puzzle import Puzzle
        rm = self.region_mgr
        self.puzzles.puzzles = []
        templates = {t["type"]: t for t in self.config.get("puzzles.json").get("puzzles", [])}
        for i, sp in enumerate(rm.current.get("puzzle_spawns", [])):
            tpl = templates.get(sp["type"])
            if not tpl:
                continue
            pid = f"{rm.current_id}_{sp['type']}_{i}"
            data = {**tpl, "id": pid, "x": sp["x"], "y": sp["y"]}
            # 区域布点可覆盖名称 / 难度 / 解法 / 解后效果（同名机关在不同区域解法不同）
            for k in ("name", "difficulty", "solution", "on_solve"):
                if sp.get(k) is not None:
                    data[k] = sp[k]
            data["hints"] = self._format_puzzle_hints(data)
            pz = Puzzle(data)
            # 已解过的机关不回退（本地记录 ∪ 房主广播的联机状态）
            pz.solved = (pid in rm.solved_puzzles) or (pid in self.lan.pz_solved)
            self.puzzles.puzzles.append(pz)

    def sync_puzzles_from_net(self):
        """把房主广播的机关状态套到本地（幂等）。

        只标 solved、顺手补进 `region_mgr.solved_puzzles`；**不**重放
        `on_puzzle_solved` 的提示与存档，否则每个人都会收到一遍「机关已解开」。
        """
        lan = self.lan
        if not lan.in_game:
            return
        changed = False
        for p in self.puzzles.puzzles:
            if p.id in lan.pz_solved and not p.solved:
                p.solved = True
                self.region_mgr.solved_puzzles.add(p.id)
                changed = True
        if changed:
            self.reset_stuck_hint()

    def _format_puzzle_hints(self, data):
        """把提示里的 {target_angle} / {switches_text} 等占位符按本区解法填好，
        这样同一个机关模板在不同区域用不同解法时，提示不会给错答案。"""
        sol = data.get("solution") or {}
        fmt = dict(sol)
        sw = sol.get("switches")
        if isinstance(sw, list):
            fmt["switches_text"] = "-".join("通" if v else "断" for v in sw)
        code = sol.get("code")
        if isinstance(code, list):
            fmt["code_text"] = "".join(str(c) for c in code)
        out = []
        for h in (data.get("hints") or []):
            try:
                out.append(h.format(**fmt))
            except (KeyError, IndexError, ValueError):
                out.append(h)
        return out

    def on_puzzle_solved(self, puzzle, opened_region=None):
        """机关解谜成功回调（M6）：记录进度 + 特效 + 自动存档。"""
        if puzzle.id in self.region_mgr.solved_puzzles:
            return                      # 幂等：联机里房主与本地可能各走一次
        self.region_mgr.solved_puzzles.add(puzzle.id)
        self.reset_stuck_hint()          # 解开机关 → 卡关计时清零
        self.particles.emit("debris", puzzle.x, puzzle.y)
        self.audio.play("pickup")
        msg = f"机关已解开：{puzzle.name}"
        if opened_region:
            info = next((r for r in self.region_mgr.region_defs
                         if r["id"] == opened_region), {})
            msg += f" · 通往 {info.get('name', opened_region)}"
        self.toast(msg, 2.0)
        self.puzzles.messages.append(msg)
        # 反应堆联动：恢复冷却通道 → 冷却液自动注入 50%（温度上升减缓）
        if (getattr(puzzle, "on_solve", {}) or {}).get("restore_coolant") \
                and self.reactor.restore_coolant():
            m2 = "冷却通道已恢复 —— 冷却液自动注入 50%，堆芯温度上升减缓"
            self.toast(m2, 3.0)
            self.puzzles.messages.append(m2)
        # 任务信号：解开机关（按类型）
        self.quests.on_puzzle(getattr(puzzle, "type", ""), self._on_quest_progress)
        self._auto_save(f"解谜成功 · {puzzle.name}")

    def trigger_alarm(self, duration=8.0, spawn=2, enemy_id=None, reason="机关错误"):
        """触发警报（M6）：立即刷新增援 + 警报音效，HUD 显示警报倒计时。"""
        self.alarm_timer = max(self.alarm_timer, float(duration))
        self.audio.play("alarm")
        n = max(0, int(spawn))
        for i in range(n):
            data = self.enemy_defs.get(enemy_id or "mutant_rat")
            if not data:
                break
            a = math.tau * i / max(1, n) + self.time * 1.7
            ex = self.player.x + math.cos(a) * 150.0
            ey = self.player.y + math.sin(a) * 150.0
            self.enemies.append(Enemy(data, ex, ey, self.assets))
        self.toast(f"{reason} · 警报！变异体正在靠近", 2.2)

    def _auto_save(self, reason, quiet=False):
        """自动存档（进区域 / 击败 Boss / 解谜成功）。"""
        if getattr(self, "_suppress_autosave", False):
            return False
        ok = self.save_system.auto_save(self, reason)
        if ok and not quiet:
            self.toast(f"自动存档 · {reason}", 1.4)
        return ok

    def _spawn_mod_caches(self):
        """在地图上散落 1~2 个「改装件箱」：每个区域只刷一次（防往返刷件）。"""
        rid = self.region_mgr.current_id
        if rid in self.mod_cache_regions:
            return
        region = self.region_mgr.current or {}
        coll = region.get("collision")
        if not coll or rid == (self.tutorial.region or "training_sim"):
            return
        from src.world.region_builder import TILE
        rng = random.Random(sum(ord(c) for c in rid) * 7919)
        cols, rows = region["cols"], region["rows"]
        cells = [(x, y) for y in range(2, rows - 2) for x in range(2, cols - 2)
                 if not coll[y][x]]
        if not cells:
            return
        self.mod_cache_regions.add(rid)
        pool = list(self.mods.mods.keys())
        for _ in range(rng.randint(1, 2)):
            cx, cy = rng.choice(cells)
            mid = rng.choice(pool)
            item = self.inventory.item_defs.get(mid)
            if item is None:
                continue
            self.items.append(Drop(mid, 1, (cx + 0.5) * TILE, (cy + 0.5) * TILE,
                                   item.color, item.name, item.category))

    def _spawn_enemies(self):
        rm = self.region_mgr
        self.enemy_projectiles.clear()
        # 来过的区域：恢复上次的存活敌人（已击杀的不再刷新）
        if rm.current_id in self.region_enemies:
            self.enemies = [e for e in self.region_enemies.pop(rm.current_id) if not e.dead]
            return
        self.enemies = []
        for e in self.scene.enemy_spawns:
            data = self.enemy_defs.get(e["type"])
            if data:
                self.enemies.append(Enemy(data, e["x"], e["y"], self.assets))
        # Boss（每区域一个，未击败才刷）
        boss_id = rm.current.get("boss") if rm.current else None
        if boss_id and boss_id not in rm.cleared_bosses:
            bdata = self.boss_defs.get(boss_id)
            if bdata:
                bx, by = self._find_boss_spawn()
                self.enemies.append(Boss(bdata, bx, by, self.assets))

    # ---------------------------------------------------------- 敌人状态快照（区域往返 / 存档）
    def _make_enemy(self, etype, eid, x, y):
        if etype == "boss":
            bd = self.boss_defs.get(eid)
            return Boss(bd, x, y, self.assets) if bd else None
        d = self.enemy_defs.get(eid)
        return Enemy(d, x, y, self.assets) if d else None

    def enemy_snapshot(self):
        """{region_id: [存活敌人]}（含当前区域），用于区域往返与存档。"""
        snap = {rid: [e for e in lst if not e.dead]
                for rid, lst in self.region_enemies.items()}
        snap[self.region_mgr.current_id] = [e for e in self.enemies if not e.dead]
        return snap

    def serialize_enemies(self):
        out = {}
        for rid, lst in self.enemy_snapshot().items():
            out[rid] = [{"type": e.type, "id": e.id, "x": round(e.x, 1),
                         "y": round(e.y, 1), "health": round(e.health, 1)} for e in lst]
        return out

    def restore_enemy_snapshot(self, data):
        """从存档恢复各区域敌人（须在 _load_region 之前调用，供 _spawn_enemies 取用）。"""
        self.region_enemies = {}
        if not data:
            return
        for rid, lst in data.items():
            rebuilt = []
            for d in lst or []:
                e = self._make_enemy(d.get("type"), d.get("id"),
                                     d.get("x", 0.0), d.get("y", 0.0))
                if e is not None:
                    e.health = float(d.get("health", e.health))
                    rebuilt.append(e)
            self.region_enemies[rid] = rebuilt

    def _find_boss_spawn(self):
        """Boss 出生点：优先用布局指定点（反应堆核心室的 Boss 固定在核心室），
        否则取区域右下区域的一个可通行格。"""
        from src.world.region_builder import TILE
        rm = self.region_mgr
        fixed = rm.current.get("boss_spawn") if rm.current else None
        if fixed:
            return float(fixed[0]), float(fixed[1])
        coll = rm.current["collision"]
        rows, cols = rm.current["rows"], rm.current["cols"]
        for ry in range(rows - 3, 2, -1):
            for rx in range(cols - 3, 2, -1):
                if not coll[ry][rx]:
                    return rx * TILE + TILE // 2, ry * TILE + TILE // 2
        return cols * TILE // 2, rows * TILE // 2

    # ---------------------------------------------------------- 防辐射钢门
    def _steel_door_in_range(self, max_dist=150.0):
        """玩家是否靠近防辐射钢门（观察窗中段）。"""
        sd = getattr(self, "_steel_door", None)
        if not sd:
            return False
        return math.hypot(sd["cx"] - self.player.x,
                          sd["cy"] - self.player.y) <= max_dist

    def toggle_steel_door(self):
        """按 E 开关防辐射钢门：开→门格子可通行且子弹可穿，关→挡住。"""
        sd = getattr(self, "_steel_door", None)
        if not sd:
            return
        sd["open"] = not sd["open"]
        # 改 scene 的碰撞层（子弹与玩家共用这一层，一处改动两处生效）
        coll = self.scene.collision_layer
        for (x, y) in sd["cells"]:
            if 0 <= y < len(coll) and 0 <= x < len(coll[y]):
                coll[y][x] = not sd["open"]
        self.audio.play("ui_confirm")
        self.toast("防辐射钢门已" + ("开启 · 可通行" if sd["open"] else "关闭"), 2.0)

    @property
    def boss_defs(self):
        return self.config.get("bosses.json").get("bosses", {})

    def _spawn_npcs(self):
        """按 npcs.json 的 region 字段，为本区域放置 NPC。"""
        self.npcs = []
        rm = self.region_mgr
        if rm.current is None:
            return
        spawns = rm.current.get("npc_spawns", [])
        if not spawns:
            return
        data = self.config.get("npcs.json")
        for n in data.get("npcs", []):
            if n.get("region") == rm.current_id:
                sp = spawns[0]
                npc = NPC(n, sp["x"], sp["y"])
                npc.talked = n["id"] in self.npc_talked   # 恢复已交谈状态
                self.npcs.append(npc)
                break  # 每区域最多 1 个 NPC

    def boss_area_attack(self, boss, player, radius):
        """Boss 范围攻击。"""
        import math
        if math.hypot(player.x - boss.x, player.y - boss.y) <= radius:
            self.damage_player(boss._attack_damage(), "boss", boss.boss_phase)

    def boss_ranged_attack(self, boss, player):
        """Boss 远程攻击：按阶段发射弹幕。"""
        import math
        atk = boss.current_attack
        base_angle = math.atan2(player.y - boss.y, player.x - boss.x)
        counts = {"burst": 1, "spread3": 3, "spread5": 5, "spread5_ring": 5,
                  "suppress": 4, "mixed": 3}.get(atk, 1)
        ring = atk == "spread5_ring"
        for i in range(counts):
            if ring:
                ang = base_angle + i * (math.tau / counts)
            else:
                spread = 0.18
                off = (i - (counts - 1) / 2) * spread
                ang = base_angle + off
            self.enemy_projectiles.append(
                self._new_projectile(boss.x, boss.y, ang, boss.projectile_speed,
                                     boss._attack_damage(), boss.color)
            )

    def _new_projectile(self, x, y, ang, speed, dmg, color):
        """从对象池取（或新建）一个敌人投射物并发射。"""
        p = self._proj_pool.pop() if self._proj_pool else EnemyProjectile()
        p.spawn(x, y, ang, speed, dmg, color)
        return p

    def _transition_to_region(self, target, via="forward"):
        """切换到目标区域（via: forward=前进 / back=返回）。

        所有实际加载都交给 `_load_region`：以前这里另抄了一份加载流程，
        漏了 `camera.set_bounds` 与掉落清理，导致换图后摄像机被上一张图的
        边界锁死（第二张图"镜头走两步就不动"就是这么来的）。
        """
        rm = self.region_mgr
        # 离开前暂存存活敌人（`_load_region` 在 already_loaded 分支里不会再存）
        if rm.current_id:
            self.region_enemies[rm.current_id] = [e for e in self.enemies if not e.dead]
        if not target or not rm.go_to_region(target):
            self.log.warn(f"换区失败：{target}（当前 {rm.current_id}）")
            return
        self._load_region(target, side=("right" if via == "back" else "left"),
                          already_loaded=True, place_player=True)
        # 记一笔地图历史（返回门的栈 / 联机归队都要用）
        self.lan.note_zone(target)
        self.toast(f"进入 · {rm.region_name(target)}")

    # ---------------------------------------------------------- 区域过渡淡入淡出（M8）
    def start_region_transition(self, target=None, via="forward"):
        """通过出入口：启动淡出 → 加载目标区域 → 淡入。过渡期间冻结输入。"""
        if self._fade_phase is not None:
            return
        if target is None:
            target = self.region_mgr.next_region_id()
        if not target:
            return
        self._trans_target = target
        self._trans_via = via
        self._fade_phase = "out"
        self._fade_t = 0.0

    def fading(self):
        return self._fade_phase is not None

    def _update_fade(self, dt):
        if self._fade_phase is None:
            return
        fo = max(0.001, self.trans_cfg.get("fade_out", 0.35))
        hold = max(0.0, self.trans_cfg.get("hold", 0.18))
        fi = max(0.001, self.trans_cfg.get("fade_in", 0.40))
        self._fade_t += dt
        if self._fade_phase == "out":
            self._fade_alpha = min(1.0, self._fade_t / fo)
            if self._fade_t >= fo:
                self._fade_phase = "hold"
                self._fade_t = 0.0
                self._fade_alpha = 1.0
                self._transition_to_region(self._trans_target, self._trans_via)   # 全黑时切换
        elif self._fade_phase == "hold":
            self._fade_alpha = 1.0
            if self._fade_t >= hold:
                self._fade_phase = "in"
                self._fade_t = 0.0
        elif self._fade_phase == "in":
            self._fade_alpha = max(0.0, 1.0 - self._fade_t / fi)
            if self._fade_t >= fi:
                self._fade_phase = None
                self._fade_alpha = 0.0

    def _draw_fade(self):
        if self._fade_alpha <= 0.001:
            return
        col = tuple(self.trans_cfg.get("color", [0, 0, 0]))
        surf = pygame.Surface((self.sw, self.sh))
        surf.fill(col)
        surf.set_alpha(int(self._fade_alpha * 255))
        self.screen.blit(surf, (0, 0))

    def _give_starting_items(self):
        self.inventory.add("radaway", 2)
        self.inventory.add("medkit", 1)
        # 入门改装件：避免工作台一开始空列表，也让玩家立刻理解「改装」这回事
        self.inventory.add("mod_red_dot", 1)

    @property
    def enemy_defs(self):
        return {d["id"]: d for d in self.config.get("enemies.json").get("enemies", [])}

    # ---------------------------------------------------------- 新游戏 / 读档
    def _reset_run_state(self):
        """开新游戏：清空所有跨区域 / 跨存档的运行时状态（避免上一局残留）。"""
        rm = self.region_mgr
        rm.explored = {}
        rm.cleared_bosses = set()
        rm.solved_puzzles = set()
        rm.unlocked = {r["id"] for r in rm.region_defs[:2]}   # 训练舱 + 实战首关
        self.dialogs.flags = set()
        self.npc_talked = set()
        self.mod_cache_regions = set()
        self.region_enemies = {}
        self.lost_items = {}
        self.alarm_timer = 0.0
        self.fled = False
        self._meltdown_done = False
        self.lan_downed = False
        self.hurt_flash = 0.0
        self.downed_timer = 0.0
        self._blast_seq_seen = 0        # 紧急停堆 的连爆音效节拍游标
        self._blast_beats = 0
        self.rad_charge = 0.0           # 辐射转化器积累的伤害加成
        self.reset_stuck_hint()
        self.tutorial.stop()
        self.tutorial_mode = False
        self.items.clear()
        self.enemy_projectiles.clear()
        self.reactor.reset()
        # 上一局可能还在放熔毁主题曲：新局/读档一律收掉
        try:
            self.audio.set_special_music("meltdown", False)
        except Exception:
            pass
        self.quests.reset()
        self.shop.refresh_stock()
        self.puzzles.puzzles = []
        self.inventory.slots = [None] * self.inventory.capacity
        for w in self.weapon.weapon_states:
            w.mods = {}
            # 数值优化是「上一局攒出来的成长」，重开必须清零，否则会跨局继承
            w.upgrades = {}
            w.upgrade_levels = {}
            w.ammo = w.magazine
            w.reserve = w.reserve_cap

    def start_new_game(self, tutorial=True, switch_state=True, warmup_region=None,
                       intro=False):
        """开新局。

        参数：
        - `switch_state=False`：联机加载场景由加载界面自己切状态；
        - `warmup_region`：联机准备阶段先加载的集结区（不启动反应堆倒计时，
          玩家可以在里面互相试枪，房主按 Enter 才真正开始）。
        - `intro=True`：开局先播开场演出（INTRO_CINEMATIC），演完再进游戏。
          联机不走这里（由加载场景在倒计时结束后切入场）。
        """
        self._reset_run_state()
        self.player.health = self.player.max_health
        self.player.contamination = 0.0
        self._death_handled = False
        if tutorial and self.tutorial.steps:
            # 新手教学关：训练模拟舱（敌人 / 辐射 / Boss 齐全，但无敌、污染不累积）
            self.tutorial_mode = True
            self._load_region(self.tutorial.region or "training_sim")
            self._place_player_at_spawn()
            self._give_starting_items()
            self._spawn_tutorial_props()
            self.reactor.active = False          # 训练期间不启动堆芯危机
            self.machine.change(GameState.PLAYING)
            self.tutorial.start()
            if intro:
                # 演出完再弹说明卡：先看大场面，再学操作
                self.start_intro(after="tutorial")
            else:
                self.open_tutorial_card()
            return
        if warmup_region:
            # 联机准备阶段：集结区。反应堆危机延后到 `begin_real_match()` 才启动，
            # 否则玩家在试枪的时候倒计时已经在烧了。
            self.tutorial_mode = False
            self._load_region(warmup_region)
            self._place_player_at_spawn()
            self._give_starting_items()
            self.reactor.active = False
            self._pending_toast = ("集结区 · 可自由试枪，房主按 Enter 开始对局", 4.0)
            if switch_state:
                self.machine.change(GameState.PLAYING)
                self.toast(*self._pending_toast)
                self._pending_toast = None
            return
        # 跳过教学（自动化测试 / 调试）：直接进入实战首关
        self._load_region("pipe_entrance")
        self._place_player_at_spawn()
        self._give_starting_items()
        if self.reactor.cfg.get("activate_on", "new_game") == "new_game":
            self.reactor.start()
        alert = "警报：控制棒阵列失联无法关闭，堆芯持续升温 —— 按 K 查看反应堆状态"
        if switch_state:
            self.machine.change(GameState.PLAYING)
            if intro:
                self._pending_toast = (alert, 4.0)
                self.start_intro()
            else:
                self.toast(alert, 4.0)
        else:
            # 联机：由加载场景在切进 PLAYING 后再弹，别盖在加载页上
            self._pending_toast = (alert, 4.0)

    # ---------------------------------------------------------- 新手教学
    def _spawn_tutorial_props(self):
        """训练舱：中央放一件可拾取物资，供拾取教学。"""
        cur = self.region_mgr.current
        if not cur:
            return
        item = (self.inventory.item_defs.get("medkit")
                or self.inventory.item_defs.get("radaway"))
        if item is None:
            return
        ts = cur.get("tile_size", 32)
        x = cur["cols"] * ts * 0.5
        y = cur["rows"] * ts * 0.42
        self.items.append(Drop(item.id, 1, x, y, item.color, item.name, item.category))

    def open_tutorial_card(self):
        if self.machine.current_name != GameState.TUTORIAL:
            self.machine.change(GameState.TUTORIAL)

    def close_tutorial_card(self):
        if self.machine.current_name == GameState.TUTORIAL:
            self.machine.change(GameState.PLAYING)

    def advance_tutorial_card(self):
        """说明卡按 Enter：推进到下一步（可能仍是卡，也可能回到游戏做动作）。"""
        self.tutorial.advance(self)

    def skip_tutorial(self):
        self.tutorial.skip(self)

    @staticmethod
    def _tip_key_for_step(step_id):
        """教学步骤 → 头顶提示的按键小框文字（对应余影 ButtonPrompt）。"""
        return {
            "move": "WASD", "shoot": "左键", "reload": "R", "pickup": "E",
            # 步骤 id 用 rad_go / boss_hit，旧键 rad / boss 保留兼容
            "rad": "Q", "rad_go": "Q", "kill": "左键",
            "boss": "左键", "boss_hit": "左键", "exit": "E",
        }.get(str(step_id), "")

    def finish_tutorial(self):
        """教学结束 → 清空背包、重置人物状态，正式进入管道入口。"""
        self.tutorial.stop()
        self.tutorial_mode = False
        # 修复：教学结束时清空所有头顶提示，避免 tut_move/tut_boss 残留到正式关卡
        if getattr(self, "player_tip", None) is not None:
            self.player_tip.hide_all()
        # 清空背包（模拟里拿到的装备不带走）
        self.inventory.slots = [None] * self.inventory.capacity
        # 重置人物状态与临时效果（受伤 / 晕厥 / 射击硬直）
        self.player.health = self.player.max_health
        self.player.contamination = 0.0
        self.player.faint_timer = 0.0
        self.player.hurt_timer = 0.0
        self.player.shoot_timer = 0.0
        # 武器弹药与改装回到初始
        for w in self.weapon.weapon_states:
            w.mods = {}
            # 数值优化是「上一局攒出来的成长」，重开必须清零，否则会跨局继承
            w.upgrades = {}
            w.upgrade_levels = {}
            w.ammo = w.magazine
            w.reserve = w.reserve_cap
        # 清理训练场残留
        self.items.clear()
        self.enemies.clear()
        self.enemy_projectiles.clear()
        self.region_enemies = {}
        # 正式进入首关
        self._load_region("pipe_entrance")
        self._place_player_at_spawn()
        self._give_starting_items()
        if self.reactor.cfg.get("activate_on", "new_game") == "new_game":
            self.reactor.reset()
            self.reactor.start()
        self.machine.change(GameState.PLAYING)
        self.toast("实战开始 —— 反应堆不会等你", 3.5)

    def load_game(self, slot=None):
        """读档（默认读取时间最新的槽位）。读档过程禁止自动存档覆盖。"""
        if slot is None:
            slot = self.save_system.latest_slot()
        if slot is None:
            return False
        self._suppress_autosave = True
        try:
            ok = self.save_system.load(self, slot)
        finally:
            self._suppress_autosave = False
        if ok:
            # 读档意味着已离开教学关（老存档同样兼容）
            self.tutorial.stop()
            self.tutorial_mode = False
            self._place_player_at_spawn_fallback()
            self.machine.change(GameState.PLAYING)
            self.toast("已读取存档")
            return True
        return False

    def _place_player_at_spawn_fallback(self):
        """读档后若玩家坐标缺失，回退到区域入口。"""
        if self.region_mgr.current is not None:
            x, y = self.region_mgr.entry_pixel()
            if not (0 < self.player.x < self.region_mgr.world_width):
                self.player.x, self.player.y = float(x), float(y)
        self.camera.snap(self.player.x, self.player.y)

    # ---------------------------------------------------------- 提示
    # ---------------------------------------------------------- 蓄力手感
    def flash_screen(self, color, duration=0.12, peak=110):
        """整屏闪光（狙击开火的蓝光）：一层纯色 Surface 按 alpha 衰减。"""
        try:
            self._flash_col = tuple(color)
        except TypeError:
            return
        self._flash_dur = max(0.01, float(duration))
        self._flash_t = self._flash_dur
        self._flash_peak = int(peak)

    def queue_sfx(self, name, delay, pan=0.0):
        """延迟播放一个音效（泵动护木要在枪响之后半拍）。"""
        self._sfx_queue.append([max(0.0, float(delay)), name, pan])

    def _update_sfx_queue(self, dt):
        if not self._sfx_queue:
            return
        keep = []
        for item in self._sfx_queue:
            item[0] -= dt
            if item[0] <= 0.0:
                try:
                    self.audio.play(item[1], pan=item[2])
                except Exception:
                    pass
            else:
                keep.append(item)
        self._sfx_queue = keep
        if self._flash_t > 0.0:
            self._flash_t = max(0.0, self._flash_t - dt)

    def _draw_screen_flash(self):
        # 闪光只在世界推进时衰减；非对局界面（菜单 / 设置 / 大厅）直接丢弃，
        # 免得「熔毁红光」这类长驻闪光被带到主菜单上（这里是最后一道保险）。
        if not self.machine.update_world:
            self._flash_t = 0.0
            return
        if self._flash_t <= 0.0 or not self._flash_col:
            return
        k = self._flash_t / max(0.001, self._flash_dur)
        a = int(getattr(self, "_flash_peak", 110) * (k ** 1.4))
        if a <= 0:
            return
        if getattr(self, "_flash_surf", None) is None:
            self._flash_surf = pygame.Surface((self.sw, self.sh))
        self._flash_surf.fill(self._flash_col)
        self._flash_surf.set_alpha(a)
        self.screen.blit(self._flash_surf, (0, 0))

    def _draw_charge_meter(self):
        """准星外圈的蓄力进度环（蓄满变白并加一圈光）。"""
        if self.machine.current_name != GameState.PLAYING:
            return
        w = self.weapon.current_weapon()
        if not w or not self.weapon.needs_charge(w):
            return
        p = self.weapon.charge_progress
        if p <= 0.0:
            return
        mx, my = int(self.mouse_screen[0]), int(self.mouse_screen[1])
        r = 24
        pygame.draw.circle(self.screen, (34, 42, 50), (mx, my), r, 2)
        steps = max(3, int(56 * p))
        pts = []
        for i in range(steps + 1):
            a = -math.pi / 2 + math.tau * p * (i / steps)
            pts.append((mx + math.cos(a) * r, my + math.sin(a) * r))
        col = (150, 226, 255) if p < 0.999 else (240, 252, 255)
        if len(pts) > 1:
            pygame.draw.lines(self.screen, col, False, pts, 3)
        if p >= 0.999:
            pygame.draw.circle(self.screen, (190, 240, 255), (mx, my), r + 4, 1)

    # ---------------------------------------------------------- 枪感辅助
    def _current_gunfeel(self):
        """当前武器的手感参数（按武器 id 缓存，避免每帧深拷贝）。"""
        w = self.weapon.current_weapon()
        wid = getattr(w, "id", None)
        if self._gf_cache[0] != wid:
            self._gf_cache = (wid, self.gunfeel.for_weapon(w) if w else {})
        return self._gf_cache[1]

    def _pan(self, wx):
        """世界 x → 声像 -1..1：屏幕左侧的声源左声道更响。"""
        left = self.camera.offset()[0]
        sx = (wx - left) / max(1.0, float(self.camera.vw))
        return max(-1.0, min(1.0, (sx - 0.5) * 2.0))

    def _on_shot_fired(self, w):
        """一次开火的全部表现：后坐、枪口焰、火花、抛壳、震动、枪声。"""
        gf = self._current_gunfeel()
        aim = self.player.aim_angle
        mx, my = self.player.muzzle_world(w)

        # 1) 后坐：枪身后退 + 枪口上抬（随后由 Player.update 平滑回弹）
        rc = gf.get("recoil", {}) or {}
        self.player.apply_recoil(
            w.stat("recoil") * float(rc.get("back_mult", 1.0)),
            self.gunfeel.limit("max_recoil_lift", float(rc.get("lift", 0.0))))

        # 2) 枪口焰：锥形亮斑按武器色，0.05~0.09 秒
        muz = gf.get("muzzle", {}) or {}
        self.decals.muzzle_flash(mx, my, aim, muz)
        self.particles.emit("muzzle", mx, my, angle=aim, spread=0.7)
        sparks = int(muz.get("sparks", 0) or 0)
        if sparks:
            self.particles.emit("spark", mx, my, angle=aim, spread=1.0, count=sparks)

        # 3) 抛壳：只有实弹武器抛，朝枪身右后方飞出并弹跳
        sh = gf.get("shell", {}) or {}
        if sh.get("enabled", True):
            (gx, gy), _ = self.player.gun_pose(w)
            right = aim + math.pi / 2
            self.particles.emit("shell", gx + math.cos(right) * 5.0,
                                gy + math.sin(right) * 5.0,
                                angle=right, spread=0.9)

        # 4) 屏幕震动（幅度已由 limits.max_shake_amp 夹住）
        sk = gf.get("shake", {}) or {}
        self.shaker.kick(float(sk.get("amp", 1.2)), float(sk.get("duration", 0.08)),
                         float(sk.get("freq", 46.0)))

        # 4.5) 蓄力武器的整屏蓝光（枪口焰之外再来一层，才有"狙击的冲击"）
        flash = getattr(w, "screen_flash", None)
        if flash:
            self.flash_screen(flash, 0.09, 46)

        # 5) 枪声：按声源屏幕位置分左右声道
        fire_sfx = (gf.get("sfx", {}) or {}).get("fire")
        if fire_sfx:
            self.audio.play(fire_sfx, pan=self._pan(mx))

        # 5.5) 泵动：霰弹每打一发都要拉护木，声音略晚于枪响
        if getattr(w, "pump_time", 0.0) > 0:
            self.queue_sfx("pump", w.pump_time * 0.5, self._pan(mx))

        # 6) 噪音惊动（消音器可显著缩小）
        self.alert_enemies(mx, my, self.weapon.last_noise_radius)

        # 7) 联机：房主自己开枪要让客户端看见；客户端开枪要上报房主做伤害判定。
        #    分图时房主不在本图，上报只会拿另一张图的坐标去做判定（打空气），
        #    所以分图一律本地结算。
        if self.lan.is_host_match():
            self.lan.broadcast_own_shot(mx, my, aim, getattr(w, "id", ""))
        elif self.lan.is_client_match() and self.local_authority is False:
            self.lan.client.send_shot(mx, my, aim, getattr(w, "id", ""))

    def play_remote_fire(self, x, y, angle, weapon):
        """联机兼容：远端玩家开火时只播**简化版**特效。

        第四阶段的网络同步包调这个入口：
        - 不放枪口焰、不推屏幕震动（那是开枪者自己的主观感受，远端不该被别人的后坐力抖屏）
        - 粒子数量按 quality 缩到 45%，避免满屏两人份特效
        本地自己开火仍然走 `_on_shot_fired`（全量特效）。
        """
        gf = self.gunfeel.for_weapon(weapon) if weapon else {}
        q = self.particles.quality_scale
        self.particles.set_quality(min(q, 0.45))
        try:
            self.particles.emit("muzzle", x, y, angle=angle, spread=0.8)
            sparks = int((gf.get("muzzle", {}) or {}).get("sparks", 0) or 0)
            if sparks:
                self.particles.emit("spark", x, y, angle=angle, spread=1.0,
                                    count=max(1, sparks // 2))
        finally:
            self.particles.set_quality(q)

    # ---------------------------------------------------------- 联机（第四阶段）
    def weapon_by_id(self, weapon_id):
        if weapon_id:
            for w in self.weapon.weapon_states:
                if getattr(w, "id", "") == weapon_id:
                    return w
        return self.weapon.weapon_states[0] if self.weapon.weapon_states else None

    def play_remote_shot(self, x, y, angle, weapon_id=""):
        """远端玩家开枪：简化特效（45% 粒子、不抖屏），但**声音要按武器区分**；
        同时生成纯视觉的队友子弹轨迹。"""
        w = self.weapon_by_id(weapon_id)
        self.play_remote_fire(x, y, angle, w)
        self.weapon.spawn_remote_tracers(x, y, angle, w)
        gf = self.gunfeel.for_weapon(w) if w else {}
        sfx = (gf.get("sfx", {}) or {}).get("fire")
        if sfx:
            self.audio.play(sfx, pan=self._pan(x))

    def make_net_enemy(self, etype, eid, x, y):
        """按房主快照在客户端重建一个敌人视图（不挂 AI）。"""
        e = self._make_enemy(etype, eid, x, y)
        if e is not None:
            e.is_remote = True
            e.net_target = (float(x), float(y))
        return e

    # ---------------------------------------------------------- PvP（集结区）
    def pvp_targets(self, exclude_pid=""):
        """集结区里可以被子弹打中的其他玩家：[(pid, x, y, radius)]。

        只在准备阶段生效 —— 正式推进阶段队友之间不能互相误伤，
        否则一个走火的霰弹就能把队友送走。
        """
        out = []
        if not self.lan.is_warmup():
            return out
        if exclude_pid != "p1" and self.player.health > 0:
            out.append(("p1", self.player.x, self.player.y,
                        float(self.player.radius) + 2.0))
        for tpid, n in self.lan.peers.items():
            if tpid == exclude_pid or not n.alive or n.hp <= 0:
                continue
            out.append((tpid, n.x, n.y, 16.0))
        return out

    def pvp_hit(self, target_pid, damage, x, y, shooter_pid=""):
        """房主裁定的一次 PvP 命中：扣血 / 转发 / 广播血花。"""
        lan = self.lan
        real = max(0.0, float(damage) * max(0.0, lan.pvp_scale))
        if real <= 0:
            return
        if target_pid == "p1":
            self.damage_player(real, enemy_type="default", pvp=True)
        else:
            lan.damage_peer(target_pid, real, "pvp")
        self.particles.emit("blood", x, y)
        self.audio.play("hit_flesh", pan=self._pan(x))
        if lan.host is not None:
            lan.host.broadcast_event("hit", hk="player", x=round(x, 1), y=round(y, 1),
                                     dmg=int(real), tgt=target_pid)

    def _update_pvp_timers(self, dt):
        self.pvp_invuln = max(0.0, self.pvp_invuln - dt)

    def respawn_self(self):
        """集结区复活：回到场地正中，满血清污染，短无敌。"""
        x, y = self.region_mgr.entry_pixel()
        self.player.x, self.player.y = float(x), float(y)
        self.camera.snap(self.player.x, self.player.y)
        self.player.health = self.player.max_health
        self.player.contamination = 0.0
        self.player.hurt_timer = 0.0
        self.downed_timer = 0.0
        self.pvp_invuln = float(self.lan.respawn_invuln)
        self.particles.emit("spark", self.player.x, self.player.y)
        self.toast("已在集结区复活", 1.6)
        self.audio.play("ui_confirm")

    def _update_warmup_downed(self, dt):
        """集结区阵亡：不进结算，等几秒在原地满血复活。"""
        self._close_overlay_if_any()
        if self.downed_timer <= 0.0:
            self.downed_timer = float(self.lan.respawn_delay)
            self.audio.play("ui_cancel")
            self.toast(f"阵亡 · {self.downed_timer:.0f} 秒后在集结区复活", 2.0)
        self.downed_timer -= dt
        if self.downed_timer <= 0.0:
            self.respawn_self()

    # ---------------------------------------------------------- 联机：正式阶段阵亡
    def _update_run_downed(self, dt):
        """正式推进阶段阵亡：按房间设置决定「本图复活」还是「下一张图归队」。

        联机里**不会**进 DEAD 结算界面 —— 那等于把玩家踢出队伍。装备也不会
        像单机那样散落（队友还在往前走，捡不回来），代价就是等待与掉队。
        """
        policy = self.lan.death_policy
        self._close_overlay_if_any()
        if not self.lan_downed:
            self.lan_downed = True
            self.audio.play("ui_cancel")
            if policy == "next_region":
                # 这个策略下 downed_timer 当「已等待秒数」用（反向累计）
                self.downed_timer = 0.0
                self.toast("你已阵亡 · 等待队友进入下一张地图时归队", 3.2)
            else:
                self.downed_timer = float(self.lan.respawn_delay)
                self.toast(f"阵亡 · {self.downed_timer:.0f} 秒后在本图出生点复活", 2.6)
            self.log.warn(f"阵亡（{policy}）region={self.region_mgr.current_id}",
                          tag="NET")
            return
        if policy != "respawn":
            # 等 regall（`lan._apply_reg_all` 会调 revive_after_advance）。
            # 兜底：最后一关没有「下一张图」，或者队伍被卡住/团灭 —— 别让人永远躺着。
            self.downed_timer += dt
            limit = self.lan.next_region_timeout
            if not self.region_mgr.next_region_id():
                limit = max(5.0, float(self.lan.respawn_delay))
            if self.downed_timer >= limit:
                self.toast("等待超时 · 已在本图出生点复活", 2.2)
                self.respawn_in_region()
            return
        self.downed_timer = max(0.0, self.downed_timer - dt)
        if self.downed_timer <= 0.0:
            self.respawn_in_region()

    def _close_overlay_if_any(self):
        """阵亡时把背包/机关这类覆盖界面收掉：人已经倒了，界面还挂着会挡住提示。"""
        if self.machine.current_name in LAN_LIVE_STATES:
            self.machine.change(GameState.PLAYING)

    def _revive_at_entry(self, msg="已在本图出生点复活"):
        """满血复活到当前区域的出生点（联机阵亡的两种策略共用）。"""
        self.player.health = self.player.max_health
        self.player.contamination = 0.0
        self.player.hurt_timer = 0.0
        self.player.faint_timer = 0.0
        self.downed_timer = 0.0
        self.lan_downed = False
        self._death_handled = False
        self.pvp_invuln = float(self.lan.respawn_invuln)
        try:
            x, y = self.region_mgr.entry_pixel("left")
            self.player.x, self.player.y = float(x), float(y)
            self.camera.snap(self.player.x, self.player.y)
        except Exception:
            pass
        self.particles.emit("spark", self.player.x, self.player.y)
        self.audio.play("ui_confirm")
        if msg:
            self.toast(msg, 1.8)

    def respawn_in_region(self):
        """「本图出生点复活」：计时到了，在当前区域入口满血复活。"""
        self._revive_at_entry("已在本图出生点复活")

    def revive_after_advance(self):
        """「下一张地图复活」：全队换图后，倒下的队友在新的出生点归队。

        由 `lan._apply_reg_all()` 在换区之后调用 —— 那一刻玩家已经被
        `_transition_to_region` 放到新区域入口了，这里只负责把血补满。
        """
        if not self.lan_downed:
            return
        self._revive_at_entry("归队 · 已在新的出生点复活")

    # ---------------------------------------------------------- 中途加入
    def join_match_in_progress(self, region_id, x, y, phase="run"):
        """中途加入：直接落到房主当前所在的地图与落点，跳过房间页与倒计时。"""
        self._reset_run_state()
        self.player.health = self.player.max_health
        self.player.contamination = 0.0
        self._death_handled = False
        self.lan_downed = False
        self.downed_timer = 0.0
        self.tutorial_mode = False
        if not self._load_region(region_id):
            self._load_region("pipe_entrance")
        if x is not None and y is not None:
            self.player.x, self.player.y = float(x), float(y)
            self.camera.snap(self.player.x, self.player.y)
        self._give_starting_items()
        if phase == "run" and self.reactor.cfg.get("activate_on", "new_game") == "new_game":
            self.reactor.start()
        else:
            self.reactor.active = False
        self._pending_toast = (f"中途加入 · {self.region_mgr.region_name(region_id)}", 4.0)
        return True

    def resolve_remote_shot(self, x, y, angle, weapon_id="", pid=""):
        """**房主权威**：远端玩家开了一枪 → 在本机的世界里沿弹道做一次判定。

        走的是和本地子弹一样的扫掠采样（步长 `_bullet_segment_step`），
        所以不会出现「客户端打中了、房主说没打中」的穿墙偏差。
        """
        w = self.weapon_by_id(weapon_id)
        if w is None:
            return
        try:
            damage = w.stat("damage")
            reach = w.stat("range")
        except Exception:
            return
        self.alert_enemies(x, y, w.stat("noise_radius"))
        # 距离衰减也要在房主这边算，否则客户端打霰弹的伤害会偏大
        far_mult = float(getattr(w, "falloff_far", 1.0) or 1.0)
        far_range = float(getattr(w, "falloff_range", 0.0) or 0.0)

        def _dmg_at(dist):
            if far_range <= 0.0 or far_mult >= 0.999:
                return damage
            return damage * (1.0 - (1.0 - far_mult) * min(1.0, dist / far_range))

        dirx, diry = math.cos(angle), math.sin(angle)
        step = self._bullet_segment_step
        d = 0.0
        hit_e, hx, hy = None, x, y
        # 集结区试枪：同一条弹道也要能打到人（命中判定优先于敌人 —— 人是活的，
        # 挡在枪口前面就该先吃子弹）
        pvp = self.pvp_targets(exclude_pid=pid) if pid else []
        while d < reach:
            d += step
            px = x + dirx * d
            py = y + diry * d
            if self.scene.blocked(px, py, 0):
                hx, hy = px, py
                self.particles.emit("spark", px, py)
                self.decals.add_hole(px, py, 5, 1.6)
                self.audio.play("hit_wall", pan=self._pan(px))
                self.lan.host_broadcast_hit("wall", x=round(px, 1), y=round(py, 1))
                return
            for (tpid, tx, ty, tr) in pvp:
                if _hit(px, py, tx, ty, tr):
                    self.pvp_hit(tpid, _dmg_at(d), px, py, pid)
                    return
            for e in self.enemies:
                if e.dead:
                    continue
                if _hit(px, py, e.x, e.y, e.radius + 3):
                    hit_e, hx, hy = e, px, py
                    break
            if hit_e is not None:
                break
        if hit_e is None:
            return
        real_dmg = _dmg_at(math.hypot(hx - x, hy - y))
        b = _FakeHit(hx, hy, real_dmg)
        killed = self._on_hit_enemy(hit_e, b)
        self.lan.host_broadcast_hit("enemy", x=round(hx, 1), y=round(hy, 1),
                                    nid=int(getattr(hit_e, "net_id", 0) or 0),
                                    dmg=int(real_dmg), crit=0)
        if killed:
            self.on_enemy_killed(hit_e)

    def toast(self, text, duration=2.0):
        self.toast_text = text
        self.toast_timer = duration

    # ---------------------------------------------------------- 离开对局
    def leave_to_menu(self):
        """离开对局回主菜单：把「世界内」的全屏效果与循环声一次性收干净。

        为什么必须显式清：整屏闪光（护盾破裂 / 熔毁引爆的红光）、受击红框、
        区域过渡黑幕的计时器都只在 `update_world()` 里衰减，而主菜单不推进世界
        （`update_world=False`）。不清零的话红光会永远糊在主菜单上；循环警报
        （护盾 / 过热 / 熔毁）与熔毁主题曲由反应堆的 `_sync_audio()` 每帧维护，
        菜单里同样不再被调用，于是会一直响下去。
        """
        self._flash_t = 0.0
        self._flash_col = None
        self.hurt_flash = 0.0
        self.alarm_timer = 0.0
        self._fade_alpha = 0.0
        self._fade_phase = None
        self._fade_t = 0.0
        self._trans_target = None
        self._sfx_queue.clear()
        self.match_menu_open = False
        try:
            self.shaker.left = 0.0
            self.shaker.amp = 0.0
        except Exception:
            pass
        try:
            self.audio.stop_all()        # 循环警报 + 环境层 + BGM（含剧情专用曲）
            self.audio.stop_music(400)   # 兜底：特殊曲 / 残留 BGM 一起淡出
        except Exception:
            pass

    # ---------------------------------------------------------- 联机聊天
    def chat_allowed(self):
        """能不能开输入框：只在对局里、且当前是 PLAYING。

        背包/机关这些界面有自己的按键与鼠标逻辑，不让 T 抢焦点，
        但它们的界面上照样会显示聊天消息（世界不暂停，消息也该看得见）。
        """
        return (self.lan.in_game and not self.match_menu_open
                and self.machine.current_name == GameState.PLAYING)

    def open_chat(self):
        """T：接管键盘开始打字。**不切状态、不暂停世界**，只冻本地输入。"""
        if self.chat_open or not self.chat_allowed():
            return False
        self.chat_open = True
        self.mouse_held = False        # 别把开聊天前按住的鼠标带进来
        self.touch.release_all()
        self.chat_input.clear()
        self.chat_input.activate()
        return True

    def close_chat(self):
        if not self.chat_open:
            return
        self.chat_open = False
        self.chat_input.deactivate()

    def submit_chat(self):
        text = self.chat_input.value
        if text:
            self.lan.chat_send(text)
        self.chat_input.clear()
        self.close_chat()

    def cancel_chat(self):
        self.chat_input.clear()
        self.close_chat()

    def handle_chat_event(self, event):
        """聊天打开时独占键盘：除了 F8 日志以外的按键都不该漏给世界。"""
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.audio.play("ui_cancel")
            self.cancel_chat()
            return
        consumed, enter = self.chat_input.handle_event(event)
        if enter:
            self.submit_chat()
            self.audio.play("ui_confirm")

    # ------------------------------------------------------ 调试控制台（/）
    def debug_allowed(self):
        """调试指令权限：单人可用；联机仅房主可用（客户端拒绝）。"""
        if self.machine.current_name != GameState.PLAYING or self.chat_open:
            return False
        if self.lan.in_game and not self.lan.is_host_match():
            return False
        return True

    def open_debug(self):
        if self.debug_open:
            return False
        if not self.debug_allowed():
            if (self.machine.current_name == GameState.PLAYING
                    and self.lan.in_game and not self.lan.is_host_match()):
                self.toast("调试指令仅房主可用", 1.6)
            return False
        self.debug_open = True
        self.mouse_held = False
        self.touch.release_all()
        self.debug_input.clear()
        self.debug_input.activate()
        return True

    def close_debug(self):
        if not self.debug_open:
            return
        self.debug_open = False
        self.debug_input.deactivate()

    def submit_debug(self):
        text = self.debug_input.value
        self.debug_input.clear()          # 提交后框留着，方便连发指令
        if text.strip():
            self.run_debug_command(text)

    def handle_debug_event(self, event):
        """调试框打开时独占键盘（同聊天：Esc 关闭，回车执行）。"""
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.audio.play("ui_cancel")
            self.close_debug()
            return
        consumed, enter = self.debug_input.handle_event(event)
        if enter:
            self.audio.play("ui_confirm")
            self.submit_debug()

    def run_debug_command(self, raw):
        """解析并执行一条调试指令；结果回显在控制台上。"""
        dc = self.debug_console
        if not self.debug_allowed():
            dc.print("无权限：单人可用，联机仅房主可用", ERR)
            return
        text = raw.strip()
        if not text.startswith("/"):
            dc.print("指令要以 / 开头，如 /temp 3000", WARN)
            return
        parts = text[1:].split()
        cmd = parts[0].lower()
        r = self.reactor
        if cmd in ("help", "?"):
            for line in ("/temp <int> 设置反应堆温度", "/wuxian 无限子弹开关",
                         "/dun <int> 护盾百分比 0~100", "/tp 传送到反应堆控制室",
                         "/lh 锁血无敌开关"):
                dc.print(line, (150, 200, 190))
            return
        if cmd == "temp":
            v = self._debug_int(parts[1:])
            if v is None:
                dc.print("用法：/temp <温度>，如 /temp 3000", WARN)
                return
            v = max(0.0, float(v))
            r.temperature = v
            # 引爆瞬态会每帧覆写温度：先收掉，让设的值站得住
            if r.blast_active:
                r.blast_active = False
                r.blast_time = r.blast_fx_total
            dc.print(f"反应堆温度 → {v:.0f}°C")
            return
        if cmd == "wuxian":
            self.weapon.infinite_ammo = not self.weapon.infinite_ammo
            on = self.weapon.infinite_ammo
            dc.print(f"无限子弹：{'开启（不耗弹、无需换弹）' if on else '关闭'}",
                     OK if on else WARN)
            return
        if cmd == "dun":
            v = self._debug_int(parts[1:])
            if v is None:
                dc.print("用法：/dun <0-100>，如 /dun 80", WARN)
                return
            pct = max(0.0, min(100.0, float(v)))
            smax = float(r.thermal.get("shield_max", 100.0))
            r.shield = smax * pct / 100.0
            dc.print(f"护盾 → {pct:.0f}%（{r.shield:.1f} / {smax:.0f}）")
            return
        if cmd == "tp":
            self.debug_teleport_reactor()
            return
        if cmd == "lh":
            self.cheat_god = not self.cheat_god
            self._god_hp = self.player.health if self.cheat_god else None
            dc.print(f"锁血无敌：{'开启' if self.cheat_god else '关闭'}",
                     OK if self.cheat_god else WARN)
            return
        dc.print(f"未知指令 /{cmd}，输入 /help 查看一览", ERR)

    def _debug_int(self, args):
        if not args:
            return None
        try:
            return int(float(args[0]))
        except (ValueError, TypeError):
            return None

    def debug_teleport_reactor(self):
        """/tp：瞬移到反应堆控制室，落在长控制面板交互范围内。"""
        dc = self.debug_console
        rm = self.region_mgr
        target = self.reactor.cfg.get("region", "reactor_core")
        if rm.current_id != target:
            self._transition_to_region(target, "forward")
        reg = rm.current
        panel = reg.get("control_panel") if reg else None
        if not panel:
            dc.print("反应堆控制室没有控制面板？", ERR)
            return
        from src.world.region_builder import TILE
        coll = reg["collision"]
        cols, rows_n = reg["cols"], reg["rows"]
        cx = (panel["x1"] + panel["x2"]) // 2
        cy = panel["y2"] + 24                     # 面板正下方一格（交互范围内）
        # 落点保险：找附近无碰撞的格子，绝不让玩家出生在墙里
        tx, ty = int(cx // TILE), int(cy // TILE)
        placed = None
        for rad in range(0, 5):
            for dy in range(-rad, rad + 1):
                for dx in range(-rad, rad + 1):
                    nx, ny = tx + dx, ty + dy
                    if (0 <= nx < cols and 0 <= ny < rows_n
                            and not coll[ny][nx]):
                        placed = (nx * TILE + TILE // 2, ny * TILE + TILE // 2)
                        break
                if placed:
                    break
            if placed:
                break
        if not placed:
            dc.print("找不到落脚点？", ERR)
            return
        self.player.x, self.player.y = placed
        self.player.hurt_timer = 0.0
        dc.print(f"已传送到反应堆控制室 ({placed[0]:.0f}, {placed[1]:.0f})")

    # ---------------------------------------------------------- 辐射扫描（Q）
    def do_scan(self):
        """Q 键扫描：让污染区显形，然后缓缓褪色。冷却期间无效。"""
        if self.machine.current_name != GameState.PLAYING:
            return False
        if self.scan_cooldown > 0:
            self.toast(f"扫描冷却中 · 还需 {self.scan_cooldown:.1f}s", 1.2)
            return False
        dur = self.scan_cfg.get("duration", 5.0)
        fade = self.scan_cfg.get("fade", 2.0)
        self.scan_timer = dur + fade
        self.scan_cooldown = max(dur + fade, self.scan_cfg.get("cooldown", 8.0))
        self.audio.play("scan")
        self.audio.play("scan_ok")
        self.toast(f"辐射扫描 · 污染区显形 {dur:.0f} 秒", 1.8)
        return True

    def scan_can_use(self):
        return self.scan_cooldown <= 0.0

    def scan_cooldown_ratio(self):
        """冷却进度：0=刚触发（满冷却），1=可用。"""
        total = max(0.001, self.scan_cfg.get("cooldown", 8.0))
        if self.scan_cooldown <= 0:
            return 1.0
        return max(0.0, min(1.0, 1.0 - self.scan_cooldown / total))

    def scan_reveal(self):
        """扫描显形系数 0~1（1=完全显形，0=完全不可见）。"""
        if self.scan_timer <= 0:
            return 0.0
        fade = max(0.001, self.scan_cfg.get("fade", 2.0))
        return min(1.0, self.scan_timer / fade)

    # ---------------------------------------------------------- 主循环
    def start_boot(self):
        """启动自检界面：检查更新 / 校验资源 / 缺素材就下载 → 提示 → 主菜单。

        故意做成**独立状态**而不是「主菜单里的一段遮罩」：这里要吃掉 Esc、
        关窗口等一切输入，还要能整屏铺满，塞进 MenuState 会和菜单的键位打架。
        """
        self.machine.change(GameState.BOOT)
        return True

    def run(self):
        while self.running:
            dt = min(self.clock.tick(self.fps_target) / 1000.0, 0.05)
            if dt > 0:
                self.fps = 0.9 * self.fps + 0.1 * (1.0 / dt)
            self.handle_events()
            if self.machine.update_world:
                self.time += dt
                self.update_world(dt)
            self.machine.update(dt)
            self.lan.update(dt)          # 网络：只收包/发包，全部非阻塞
            self.updater.tick(dt)        # 自动更新：开场延时检查（只在闲置界面）
            self.video_assets.tick(dt)   # 视频素材：只搬进度，不碰网络
            if self.quit_after > 0:
                # 更新已装好：给人看一眼提示再退出，**不自动重启**
                self.quit_after -= dt
                if self.quit_after <= 0:
                    self.running = False
                    break
            if self.toast_timer > 0:
                self.toast_timer -= dt
            self.draw()
        self.lan.shutdown()
        pygame.quit()

    # ---------------------------------------------------------- 事件
    def handle_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                # 启动自检 / 资源下载期间不允许退出（需求原文）。
                # 这是唯一会「吃掉」关窗的界面，所以其他状态必须照旧放行。
                if getattr(self.machine.current, "block_quit", False):
                    continue
                self.running = False
                self.touch.release_all()
                continue
            # 触屏 → 合成键鼠事件（下一帧进入同一条分发链）。FINGER* 本身不再下传。
            if self.touch.enabled and hasattr(pygame, "FINGERDOWN"):
                if event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
                    for synthetic in self.touch.process(event):
                        pygame.event.post(synthetic)
                    continue
            # 运行日志开关（F8）：任何界面都生效 —— 调试时最需要它的地方
            # 往往是设置界面或暂停界面。状态切换 + 立刻落盘，下次启动仍然是开的。
            if self.keys.match(event, "debug_log"):
                on = self.log.toggle()
                opts = self.config.get("player_config.json").setdefault("options", {})
                opts["show_log"] = on
                self.config.save("player_config.json")
                self.log.info("日志面板" + ("开启" if on else "关闭"))
                continue
            # 开场演出重播（F9）：**放在状态机之前**，因为演出状态会把所有输入吞掉，
            # 放到后面就变成「演出中按 F9 没反应」，而调试恰恰最需要在演出中反复重播。
            if self.keys.match(event, "intro_debug") and self.machine.current_name in (
                    GameState.PLAYING, GameState.INTRO_CINEMATIC):
                self.replay_intro()
                continue
            # 联机聊天（T）：打开后键盘归聊天框，其它按键绝不能漏给世界
            if self.debug_open:
                self.handle_debug_event(event)
                continue
            if (event.type == pygame.KEYDOWN and self.keys.match(event, "debug_console")
                    and not self.chat_open):
                if self.open_debug():
                    self.audio.play("ui_confirm")
                continue
            if self.chat_open:
                self.handle_chat_event(event)
                continue
            if (event.type == pygame.KEYDOWN and self.keys.match(event, "chat")
                    and self.chat_allowed()):
                if self.open_chat():
                    self.audio.play("ui_confirm")
                continue
            # 头顶提示的关闭箭头：点击后关提示并消费事件，不误触开枪
            if (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                    and self.machine.current_name == GameState.PLAYING
                    and self.player_tip.handle_click(event.pos)):
                self.audio.play("ui_confirm")
                continue
            consumed = self.machine.handle_event(event)
            if consumed:
                continue
            # 全局快捷键（按键绑定来自 data/keys.json）
            if self.keys.match(event, "hot_reload"):
                self.reload_config()
            elif self.keys.match(event, "settings") and self.machine.current_name in (
                    GameState.MENU, GameState.PLAYING, GameState.PAUSED):
                self.open_settings()
            elif self.keys.match(event, "debug") and self.machine.current_name == GameState.PLAYING:
                self.debug.toggle()
            elif (self.machine.current_name == GameState.PLAYING
                  and self.keys.match(event, "meltdown_debug")):
                # 开发用：立刻触发熔毁演出（F7）。F10 是快速读档，只在调试面板
                # 打开时才让位给熔毁，避免两个功能抢同一个键。
                self.debug_meltdown()
            elif (self.machine.current_name == GameState.PLAYING and self.debug.enabled
                  and event.type == pygame.KEYDOWN and event.key == pygame.K_F10):
                self.debug_meltdown()
            elif self.keys.match(event, "minimap_zoom") and self.machine.current_name == GameState.PLAYING:
                self.minimap.cycle_zoom()
            elif self.keys.match(event, "quicksave") and self.machine.current_name == GameState.PLAYING:
                self.quick_save()
            elif self.keys.match(event, "quickload") and self.machine.current_name == GameState.PLAYING:
                self.quick_load()
        # 鼠标与触屏取或：触屏开火/瞄准不能被桌面鼠标状态覆盖（Android 上鼠标恒为 0）
        self.mouse_held = bool(pygame.mouse.get_pressed()[0] or self.touch.fire)
        self.mouse_screen = (self.touch.aim if self.touch.enabled and self.touch.aim
                             else pygame.mouse.get_pos())

    def quick_save(self):
        """F9 快速存档 → 自动存档槽。"""
        if self.save_system.save(self, SaveSystem.AUTO_SLOT, label="快速存档"):
            self.toast("快速存档完成")

    def quick_load(self):
        """F10 快速读档 ← 自动存档槽。"""
        if self.load_game(SaveSystem.AUTO_SLOT):
            self.toast("已读取快速存档")
        else:
            self.toast("没有快速存档")

    def reload_config(self):
        self.config.reload()
        self.player.reload_config(self.config)
        self.weapon.reload_config(self.config)
        self.contamination.reload_config(self.config)
        self.radiation.reload_config(self.config)
        self.scene.reload_config(self.config)
        self.camera.reload_config(self.config)
        self.inventory.load_items(self.config)
        self.assets.reload_config(self.config)
        self.particles.reload_config(self.config)
        self.keys.reload_config(self.config)
        self.audio.reload_config(self.config)
        self.quests.reload_config(self.config)
        self.shop.reload_config(self.config)
        self.upgrades.reload_config(self.config)
        self.tutorial.reload_config(self.config)
        self.scene.assets = self.assets
        self.apply_options()       # 重新套用设置（音量/灵敏度/画质）
        print("[核芯] 配置已热重载")

    # ---------------------------------------------------------- 设置（第三组）
    def _log_camera(self, dt):
        """周期性把摄像机状态写进运行日志，并专门抓「玩家在动、相机不动」。

        相机出问题时玩家只会说「镜头卡住了」，成因却可能是三种完全不同的东西：
        边界夹取（clamp）、dt 异常、玩家坐标被网络包或读档覆盖。日志里把
        player / cam / offset / clamp 一起打出来，一眼能分清。
        """
        cam = self.camera
        px, py = self.player.x, self.player.y
        cx, cy = cam.x, cam.y
        prev = getattr(self, "_cam_probe", None)
        self._cam_probe = (px, py, cx, cy)

        stuck = False
        if prev is not None and dt > 1e-5:
            moved_p = abs(px - prev[0]) + abs(py - prev[1])
            moved_c = abs(cx - prev[2]) + abs(cy - prev[3])
            stuck = (moved_p > 0.6 and moved_c < 0.01)
        self._cam_stuck_t = (getattr(self, "_cam_stuck_t", 0.0) + dt) if stuck else 0.0

        if self._cam_stuck_t > 0.6:
            fx, fy = cam.clamped_axes(px, py)
            self.log.every("camstuck", 1.0,
                           f"相机不再跟随！p=({px:.0f},{py:.0f}) "
                           f"cam=({cx:.0f},{cy:.0f}) clamp=({fx},{fy}) "
                           f"region={self.region_mgr.current_id} "
                           f"range={cam.clamp_range()}", tag="WARN")
            return

        if not self.log.visible:
            return          # 面板没开就不刷屏（切区等关键事件仍然会写）
        ox, oy = cam.offset()
        dev_x = (px - ox) * cam.sx_scale - self.sw / 2.0
        dev_y = (py - oy) * cam.sy_scale - self.sh / 2.0
        fx, fy = cam.clamped_axes(px, py)
        self.log.every("cam", 0.5,
                       f"p=({px:.0f},{py:.0f}) cam=({cx:.0f},{cy:.0f}) "
                       f"dev=({dev_x:+.0f},{dev_y:+.0f}) clamp=({int(fx)},{int(fy)}) "
                       f"z={cam.zoom:.2f} dt={dt * 1000:.1f}", tag="CAM")

    def apply_options(self):
        """应用设置界面选项：鼠标灵敏度 / 移动速度 / 音量 / 画质。"""
        opts = (self.config.get("player_config.json").get("options") or {})
        # 玩家手感
        if "mouse_sensitivity" in opts:
            self.player.aim_sensitivity = float(opts["mouse_sensitivity"])
        self.player.move_multiplier = float(opts.get("move_speed_mult", 1.0))
        # 音量总线
        master = float(opts.get("master_volume", 1.0))
        self.audio.bus["master"] = master
        self.audio.bus["bgm"] = float(opts.get("bgm_volume", 1.0))
        self.audio.bus["sfx"] = float(opts.get("sfx_volume", 1.0))
        if self.audio.enabled and pygame.mixer.music.get_busy():
            try:
                pygame.mixer.music.set_volume(self.audio._vol("bgm"))
            except pygame.error:
                pass
        # 摄像机缩放（视口越小看得越近）
        self.camera.set_zoom(opts.get("camera_zoom", 1.6))
        # 画质：粒子数量 + 自发光
        q = opts.get("quality", "high")
        scale = {"low": 0.35, "medium": 0.7, "high": 1.0}.get(q, 1.0)
        self.particles.set_quality(scale)
        self.scene.emissive_enabled = (q != "low")
        # 运行日志面板（调试用：持续滚动，看相机/联机状态）
        self.log.visible = bool(opts.get("show_log", False))
        if self.log.visible:
            self.log.info(f"日志面板开启 · zoom={self.camera.zoom:.1f} "
                          f"vp={self.camera.vw}x{self.camera.vh} "
                          f"free_ratio={self.camera.free_ratio:.1f}")

    def open_settings(self):
        self.settings_prev = self.machine.current_name
        self.machine.change(GameState.SETTINGS)

    # ---------------------------------------------------------- 世界更新
    def update_world(self, dt):
        self._last_dt = dt          # 供绘制阶段推进震动相位
        # 区域过渡淡入淡出
        self._update_fade(dt)
        self._update_pvp_timers(dt)
        self.hurt_flash = max(0.0, self.hurt_flash - dt)
        # 聊天框只在「能打的界面」里有效，状态一变（死了/进菜单）就收起来
        if self.chat_open and not self.chat_allowed():
            self.close_chat()
        # 冻结本地输入（世界照常跑）：过场淡入淡出 / 联机对局菜单 / 集结区倒地 /
        # 等待队友的旁观 / 联机里打开的覆盖式界面（背包、机关、工作台…）。
        # 注意**不是**暂停 —— 联机里世界必须继续推进。
        frozen = (self.fading() or self.match_menu_open or self.chat_open
                  or self.debug_open
                  or self.player.health <= 0 or self.lan.spectating
                  or (self.lan.in_game
                      and self.machine.current_name in LAN_LIVE_STATES))
        keys = pygame.key.get_pressed()
        if frozen:
            input_state = {"left": False, "right": False, "up": False,
                           "down": False, "sprint": False}
        else:
            input_state = {
                "left": keys[pygame.K_a] or keys[pygame.K_LEFT],
                "right": keys[pygame.K_d] or keys[pygame.K_RIGHT],
                "up": keys[pygame.K_w] or keys[pygame.K_UP],
                "down": keys[pygame.K_s] or keys[pygame.K_DOWN],
                "sprint": keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT],
            }
            if self.touch.enabled:
                tx, ty = self.touch.axis
                input_state["left"] = input_state["left"] or tx < -0.3
                input_state["right"] = input_state["right"] or tx > 0.3
                input_state["up"] = input_state["up"] or ty < -0.3
                input_state["down"] = input_state["down"] or ty > 0.3
                input_state["sprint"] = input_state["sprint"] or self.touch.sprint
        aim_world = self.screen_to_world(self.mouse_screen)

        # 辐射与污染（反应堆核心区：仅观察窗附近有辐射，其余位置屏蔽环境辐射与读数噪声）
        in_purifier = self.scene.is_in_purifier(self.player.x, self.player.y)
        core_shielded = (self.region_mgr.current_id == "reactor_core"
                         and not self._near_observation_window())
        rad_shielded = in_purifier or core_shielded
        self.radiation.update_ambient(dt, rad_shielded)
        self.radiation.update_noise(dt, active=not rad_shielded)
        exposure = self.radiation.get_exposure(self.player.x, self.player.y)
        exposure["in_purifier"] = in_purifier
        # 核污染水：涉水额外增污（净化点内不生效）
        self.in_water = self.scene.is_in_water(self.player.x, self.player.y)
        if self.in_water and not in_purifier:
            exposure["rate"] = exposure.get("rate", 0.0) + self.water_rate
        exposure["in_water"] = self.in_water
        self.radiation.level_label = exposure["label"]
        self.radiation.dose = exposure["dose"]
        self.radiation.display_dose = exposure.get("display_dose", exposure["dose"])
        self.radiation.current_rate = exposure["rate"]
        # 集结区（联机准备阶段）不累积污染：这里只是试枪，不该被环境耗死
        if not self.tutorial_mode and not self.lan.is_warmup():
            self.contamination.update(self.player, exposure, dt)

        # 新手教学：动作目标检测（移动距离 / 辐射暴露）
        if self.tutorial.active:
            self.tutorial.update(dt, self)

        # 头顶提示：打字机/闪烁/定时隐藏推进（余影 UITips.HideDelay）
        self.player_tip.update(dt)
        # 教学切换步骤时清掉旧的头顶提示，避免堆叠残留
        if self.tutorial_mode and not self.tutorial.active and self.player_tip.active:
            self.player_tip.hide_all()

        # 玩家与摄像机（摄像机永远跟本地玩家；重武器会拖慢移动）
        w_now = self.weapon.current_weapon()
        self.player.weapon_move_mult = getattr(w_now, "move_mult", 1.0) if w_now else 1.0
        self.player.update(dt, input_state, aim_world)
        self.camera.update(self.player.x, self.player.y, dt)
        self._log_camera(dt)

        # 武器
        self.weapon.update(dt)
        self._update_sfx_queue(dt)
        # 教学：换弹完成检测（reloading 由 >0 归零）
        now_reloading = self.weapon.is_reloading
        if getattr(self, "_was_reloading", False) and not now_reloading:
            self.tutorial.notify("reload")
        self._was_reloading = now_reloading
        w = self.weapon.current_weapon()
        trigger = bool(self.mouse_held and not frozen
                       and self.player.faint_timer <= 0 and w)
        if w and self.weapon.needs_charge(w):
            # 蓄力武器（「长钉」）：按住充能，蓄满自动点火；松开则取消，**不浪费子弹**
            was = self.weapon.charging
            full = self.weapon.update_charge(dt, trigger)
            if trigger and self.weapon.charging and not was:
                self.audio.play("charge", pan=self._pan(self.player.x))
            if trigger and not w.heat_only and w.ammo <= 0:
                if self._just_pressed:
                    self.audio.play("empty", pan=self._pan(self.player.x))
                self.weapon.start_reload()
            elif full and self.weapon.try_fire(self.player.aim_angle,
                                               self.fire_damage_mult()):
                self.player.shoot_timer = 0.16
                self.tutorial.notify("shoot")
                self._on_shot_fired(w)
        elif trigger:
            if w.auto or self._just_pressed:
                had_ammo = w.ammo > 0
                if self.weapon.try_fire(self.player.aim_angle, self.fire_damage_mult()):
                    self.player.shoot_timer = 0.16
                    self.tutorial.notify("shoot")
                    self._on_shot_fired(w)
                elif not had_ammo and self._just_pressed:
                    self.audio.play("empty", pan=self._pan(self.player.x))
        self._just_pressed = self.mouse_held

        # 换弹：同步枪身下沉/转动动画，并在开换瞬间甩出弹匣
        reloading_now = self.weapon.is_reloading
        if reloading_now and not getattr(self, "_was_reloading", False):
            self.on_reload_started()
        self._was_reloading = reloading_now
        self.player.reload_anim = self.weapon.reload_progress if reloading_now else 0.0

        # 敌人：房主权威 —— 只有房主跑 AI；客户端只按快照插值（不寻路 / 不掉血）。
        # **分图例外**：房主不在本图时，本机就是这张图的权威，照常跑 AI。
        if not self.local_authority:
            for e in self.enemies:
                e.net_update(dt, self.lan.interp_rate, self.lan.snap_distance)
        else:
            host_match = self.lan.is_host_match()
            for e in self.enemies:
                target = (self.lan.ai_target_for(e.x, e.y, self.player)
                          if host_match else self.player)
                e.update(dt, target, self)
        self.enemies = [e for e in self.enemies if not e.dead]

        # NPC（M11）
        for n in self.npcs:
            n.update(dt)

        # 反应堆热工模拟（M12）：温度/护盾/熔毁倒计时/过热警报音 —— 每帧推进
        # 联机时**房主权威**：客户端不本地积分，只做音效/特效呈现（状态由快照驱动）
        if self.reactor.active:
            if self.lan.is_client_match():
                self.reactor._sync_audio(self)
                self._update_blast_audio()
            else:
                prev_phase = getattr(self.reactor, "phase", "normal")
                self.reactor.update(dt, self)
                self._update_blast_audio()
                # 主线任务：把反应堆阶段变化转成 flag，任务日志才能显示
                # 「等待护盾归零 / 执行引爆手续」这些关键步骤，玩家才知道下一步做什么。
                now_phase = getattr(self.reactor, "phase", "normal")
                if now_phase != prev_phase:
                    if now_phase in ("emergency", "critical", "blast", "shutdown"):
                        self.quests.on_flag("phase_emergency", self._on_quest_progress)
                    if getattr(self.reactor, "pl_destroyed", False):
                        self.quests.on_flag("pl_destroyed", self._on_quest_progress)

        # 熔毁兜底：临界倒计时归零却没触发演出（active 被关 / 界面冻结 / 标志残留等）
        # 此前只靠 reactor.update 内部触发，某些状态下「临界 0s」会一直卡住不爆炸。
        _r = self.reactor
        if (getattr(_r, "phase", "") == "critical"
                and getattr(_r, "critical_timer", 1.0) <= 0.0
                and not getattr(self, "fled", False)
                and self.machine.current_name not in (
                    GameState.MELTDOWN_CINEMATIC, GameState.CRITICAL_CINEMATIC,
                    GameState.ENDING)):
            # 即使 _meltdown_done 残留 True 也要触发：当前不在演出状态就说明标志是错的
            self._meltdown_done = False
            self.on_reactor_meltdown()

        # 辐射转化器积累的增伤随时间衰减
        if self.rad_charge > 0:
            self.rad_charge = max(0.0, self.rad_charge - dt * 0.05)

        # 敌人投射物
        for p in self.enemy_projectiles:
            p.update(dt)
            if self.scene.blocked(p.x, p.y, 0):
                self.particles.emit("spark", p.x, p.y, count=3, color=p.color)
                p.active = False
                continue
            if _hit(p.x, p.y, self.player.x, self.player.y, p.radius + self.player.radius):
                self.damage_player(p.damage, enemy_type="plant")
                p.active = False
        # 回收失效投射物到对象池（M14）
        alive = []
        for p in self.enemy_projectiles:
            if p.active:
                alive.append(p)
            else:
                self._proj_pool.append(p)
        self.enemy_projectiles = alive

        # 子弹命中检测（客户端：只打墙出火花，敌人伤害由房主裁定；
        # 分图时本机是这张图的权威，伤害本地结算）
        self._resolve_bullet_hits(damage_enemies=self.local_authority)

        # 粒子特效
        self.particles.update(dt)
        self.decals.update(dt)
        self.shaker.update(dt)

        # 掉落物拾取（客户端只能「申请」，归属由房主裁定；分图时本机裁定）
        client_match = not self.local_authority
        self._pick_request_t = max(0.0, self._pick_request_t - dt)
        self._pick_full_t = max(0.0, self._pick_full_t - dt)
        for item in self.items:
            item.update(dt)
            if _hit(item.x, item.y, self.player.x, self.player.y, item.radius + self.player.radius + 8):
                if client_match:
                    uid = getattr(item, "net_uid", 0)
                    if uid and self._pick_request_t <= 0.0:
                        self.lan.request_pick(uid)
                        self._pick_request_t = 0.35
                else:
                    self.pickup(item)
        self.items = [i for i in self.items if not i.collected]

        # 锁血无敌（/lh）：把这一帧掉掉的血补回去（覆盖污染掉血等绕过 damage_player 的路径）
        if getattr(self, "cheat_god", False) and self.player.health > 0:
            last = self._god_hp
            if last is not None and self.player.health < last:
                self.player.health = last
            self._god_hp = self.player.health
        else:
            self._god_hp = None

        # 死亡判定
        if self.player.health <= 0:
            if self.lan.is_warmup():
                # 集结区：不进结算，几秒后当场满血复活
                self._update_warmup_downed(dt)
            elif self.lan.in_game:
                # 正式推进阶段：按房间设置复活（本图出生点 / 下一张图归队）
                self._update_run_downed(dt)
            elif self.machine.current_name != GameState.DEAD:
                self.on_player_death()
                self.machine.change(GameState.DEAD)

        # 声音：盖格计数器**概率随机**滴答（基于污染值 + 近源即时辐射）
        self.audio.update(dt, self.player.contamination, exposure)
        self.audio.set_hum(self.player.contamination >= self.audio.hum_threshold
                           and self.player.health > 0)
        # 环境音效随机触发（滴水 / 电流 / 低吼 / 爬行）
        self.audio.tick_ambient_oneshots(dt, self._audio_level)

        # 辐射扫描显形（Q）：污染区默认 100% 完全隐藏，仅扫描后显形再褪色
        if self.scan_timer > 0:
            self.scan_timer = max(0.0, self.scan_timer - dt)
        if self.scan_cooldown > 0:
            self.scan_cooldown = max(0.0, self.scan_cooldown - dt)
        if self.alarm_timer > 0:
            self.alarm_timer = max(0.0, self.alarm_timer - dt)
        base = self.scan_cfg.get("world_base_reveal", 0.0)
        self.scene.zone_reveal = base + (1.0 - base) * self.scan_reveal()
        # 发光/闪烁动画时钟（辐射桶绿光、终端闪屏、应急灯）
        self.scene.anim_time = self.time

        # 临界阶段：跑到下水道检修口就算逃出去（不用按 E，撞上去就钻进去）
        self._check_critical_escape()

        # 交互提示
        self._update_interact_prompt()

        # 卡关提示：本区机关久解不开时逐级给提示（过渡冻结期间不计时）
        if not frozen:
            self._update_stuck_hint(dt)

        # 战争迷雾标记
        self.region_mgr.mark_explored(self.player.x, self.player.y)

        # 联机（第四阶段）：上报输入 / 消费快照 / 插值远端玩家
        if self.lan.in_game:
            self.lan.tick(dt)

        # 区域切换：改为站在出入口按 E 触发（见 interact / try_use_door），不再自动切区

    def puzzle_progress(self):
        """当前区域机关进度 (已解, 总数)。"""
        ps = self.puzzles.puzzles
        return sum(1 for p in ps if p.solved), len(ps)

    def exit_locked(self):
        """当前区域存在未解机关时，前进出口锁闭。

        训练模拟舱例外：教学关的出口永远开放，避免机关状态异常把新手卡死。
        """
        if getattr(self, "tutorial_mode", False):
            return False
        return any(not p.solved for p in self.puzzles.puzzles)

    # ------------------------------------------------------ 卡关提示（M6）
    def _unsolved_puzzle(self):
        """当前区域第一个未解机关（无则 None）。"""
        for p in self.puzzles.puzzles:
            if not p.solved:
                return p
        return None

    def reset_stuck_hint(self):
        """重置卡关计时与提示（换区 / 解谜 / 新局 / 读档时调用）。"""
        self.stuck_time = 0.0
        self.hint_level = 0
        self.hint_text = ""

    def current_hint(self):
        """当前应显示的提示文本（无则空串）。"""
        return self.hint_text if self.hint_level > 0 else ""

    def _update_stuck_hint(self, dt):
        """本区存在未解机关时累计停留时间；超过 delay 秒给第 1 条提示，之后每 interval 秒升级一条。"""
        p = self._unsolved_puzzle()
        if p is None:
            if self.hint_level:
                self.reset_stuck_hint()
            return
        self.stuck_time += dt
        hints = p.data.get("hints") or []
        if not hints or self.stuck_time < self.hint_delay:
            return
        level = 1 + int((self.stuck_time - self.hint_delay) / max(1.0, self.hint_interval))
        level = min(level, len(hints))
        self.hint_text = hints[level - 1]
        if level != self.hint_level:
            self.hint_level = level
            self.audio.play("ui_move")
            self.toast(f"提示（{level}/{len(hints)}）：{self.hint_text}", 4.5)

    def _escape_region_id(self):
        """逃生只能发生在这一张图：escape.region（默认 pipe_entrance = 下水道）。"""
        return str((getattr(self.reactor, "escape_cfg", {}) or {}).get(
            "region", "pipe_entrance"))

    def _in_escape_region(self):
        return (self.region_mgr.current_id or "") == self._escape_region_id()

    def _check_critical_escape(self):
        """临界阶段**站在下水道这张图的**入口门上 → 立刻逃生成功。

        主控规则：只有下水道（escape.region）算逃生点；在其它任何图上退回上一张图
        只是普通换区，不再算逃脱。
        联机时逃生是**全队共享的危机链终点**：谁先钻进去都算全队逃生——
        客户端向房主申请，房主裁定后广播 `EV resc`，所有人一起解除危机；
        逃生者本人随即进入「逃离」结局，其余人继续游玩（反应堆已停堆）。
        """
        if getattr(self.reactor, "phase", "") != "critical":
            return False
        if not self._in_escape_region():
            return False
        door = self.region_mgr.door_at(self.player.x, self.player.y)
        if door is None or door.get("kind") not in ("back", "entry", "escape"):
            return False
        return self._do_escape_now()

    def _do_escape_now(self):
        """统一逃生入口：单机直接结算；联机客户端上报、房主裁定并广播。"""
        if getattr(self.reactor, "phase", "") != "critical":
            return False
        if self.lan.is_client_match():
            self.lan.client.send_reactor_op("escape", 0, 0)
            self.toast("已钻进下水道检修口……", 2.0)
            return True
        if self.lan.is_host_match():
            if self.reactor.resolve_escape():
                name = self.lan.nickname or "房主"
                self.lan.host.broadcast_event("resc", pid="p1", name=name)
                self.fled = True
                self.audio.play("ui_confirm")
                self.trigger_ending("escape")
                return True
            return False
        return self.try_critical_escape()

    def door_prompt(self, door):
        """出入口的交互提示文案。"""
        kind = door.get("kind")
        if (getattr(self.reactor, "phase", "") == "critical"
                and self._in_escape_region()
                and kind in ("back", "entry", "escape")):
            # 临界阶段：**只有下水道这张图**的入口门才是逃生口
            return "[E] 钻进下水道 · 逃生（存活）"
        if kind == "back":
            return f"[E] 返回 · {self.region_mgr.region_name(door['target'])}"
        if kind == "escape":
            return "[E] 撤离设施（放弃关停反应堆）"
        if kind == "exit":
            if self.exit_locked():
                s, t = self.puzzle_progress()
                return f"[E] 安全门锁闭 · 先解开本区机关（{s}/{t}）"
            return f"[E] 前往 · {self.region_mgr.region_name(door['target'])}"
        return ""

    def try_use_door(self, door):
        """按 E 使用出入口：前进（受机关门控）/ 返回上一区域。"""
        kind = door.get("kind")
        # 临界阶段：**只有在下水道这张图**走进入口才是逃生；其它图照常换区
        if (getattr(self.reactor, "phase", "") == "critical"
                and self._in_escape_region()
                and kind in ("back", "entry", "escape")):
            if self._do_escape_now():
                return
        if self.lan.in_game:
            if kind == "back":
                # 联机里允许**单独**退回上一张图（以前这里直接拒绝，导致
                # 「控制室 → 冷却液室 → 回不去控制台」的死锁）。走返回门 = 主动离队：
                # 不跟随房主换区，屏幕下方提示按 Enter 归队。
                if self.fading():
                    return
                # 门自己的 target 永远是几何上正确的「隔壁那张图」；
                # 地图历史栈只在门没写 target 时兜底（历史会被归队/全队前进污染）
                target = door.get("target") or self.lan.zone_back()
                if not target:
                    self.toast("这里没有可返回的区域", 1.6)
                    self.audio.play("ui_cancel")
                    return
                self.lan.solo = True
                self.audio.play("ui_confirm")
                self.toast(f"离队返回 · {self.region_mgr.region_name(target)}"
                           f"（按 [Enter] 可归队）", 2.6)
                self.start_region_transition(target, via="back")
                return
            if kind == "exit":
                if self.lan.is_warmup():
                    self.toast("准备阶段 · 让房主按 Enter 开始对局", 2.0)
                    self.audio.play("ui_cancel")
                    return
                if self.exit_locked():
                    s, t = self.puzzle_progress()
                    self.toast(f"安全门锁闭 · 需先解开本区机关（{s}/{t}）", 2.0)
                    self.audio.play("ui_cancel")
                    return
                if self.lan.spectating:
                    self.toast("你已经在等待区了", 1.4)
                    return
                # **房主权威**：本端只发「我到了」，由房主按难度决定何时全队前进。
                # 以前客户端直接本地切区，房主没同意就会在下一帧被拉回来。
                self.audio.play("ui_confirm")
                self.lan.request_advance()
                return
        if kind == "back":
            self.audio.play("ui_confirm")
            self.start_region_transition(door["target"], via="back")
        elif kind == "escape":
            self.audio.play("ui_confirm")
            self.fled = True
            self.toast("你转身离开RBMK-4号机组……", 3.0)
            self.trigger_ending("escape")
        elif kind == "exit":
            if self.exit_locked():
                s, t = self.puzzle_progress()
                self.toast(f"安全门锁闭 · 需先解开本区机关（{s}/{t}）", 2.0)
                self.audio.play("ui_cancel")
                return
            # 训练模拟舱：出口 = 结束模拟 → 清空背包、重置人物，进入实战首关
            if self.tutorial_mode:
                self.audio.play("ui_confirm")
                self.tutorial.notify("exit")
                return
            self.audio.play("ui_confirm")
            self.start_region_transition(door["target"], via="forward")

    def _update_interact_prompt(self):
        """刷新交互提示；多个目标重合时以滚轮选中的目标为准。"""
        targets = self._interact_targets()
        if not targets:
            self._interact_targets_cache = []
            self.interact_prompt = ""
            return
        idx = self._select_interact_index(targets)
        self._interact_targets_cache = targets
        t = targets[idx]
        prompt = t["prompt"]
        if len(targets) > 1:
            prompt = f"{prompt}   [滚轮 {idx + 1}/{len(targets)}]"
        self.interact_prompt = prompt

    # ---------------------------------------------------------- 交互目标（多目标滚轮切换）
    def _interact_targets(self):
        """收集当前所有可交互目标，按优先级排序（出入口优先）。

        每项为 {"kind", "key", "dist", "prompt", "obj"}：
        kind 用于 interact 时派发，key 用于滚轮选中态的稳定标识（避免抖动）。
        """
        out = []

        def add(kind, key, dist, prompt, obj=None):
            out.append({"kind": kind, "key": key, "dist": float(dist),
                        "prompt": prompt, "obj": obj})

        px, py = self.player.x, self.player.y

        # 0) 出入口（始终最高优先级，保证不会因重合而卡住切区）
        door = self.region_mgr.door_at(px, py)
        if door is not None:
            add("door", "door", 0.0, self.door_prompt(door), door)

        # 1) NPC
        for n in self.npcs:
            d = math.hypot(n.x - px, n.y - py)
            if d <= self.INTERACT_NPC_DIST:
                add("npc", f"npc:{n.id}", d, f"[E] 与 {n.name} 交谈", n)

        # 2) 机关
        for p in self.puzzles.puzzles:
            if p.solved:
                continue
            d = math.hypot(p.x - px, p.y - py)
            if d <= self.INTERACT_PUZZLE_DIST:
                blocker = self.lan.puzzle_blocker(p.id)
                if blocker:
                    # 有人在操作：目标仍然列出（让玩家知道发生了什么），
                    # 但提示改成占用者，且 interact 时会拒绝
                    add("puzzle_locked", f"puzzle:{p.id}", d,
                        f"{blocker} 正在操作机关", p)
                else:
                    add("puzzle", f"puzzle:{p.id}", d, f"[E] {p.name}", p)

        # 3) 掉落物
        for it in self.items:
            if _hit(it.x, it.y, px, py, it.radius + self.player.radius + 20):
                add("item", f"item:{id(it)}", math.hypot(it.x - px, it.y - py),
                    f"[E] 拾取 {it.name}", it)

        # 3.5) 防辐射钢门（观察窗中段）——优先级高于观察窗，避免被"查看堆芯"盖住
        if self._steel_door_in_range():
            sd = self._steel_door
            state = "开启" if sd["open"] else "关闭"
            add("steel_door", "steel_door", 0.5, f"[E] 防辐射钢门 · {state}", sd)

        # 4) 反应堆：观察窗 / 控制面板 / 冷却液室面板
        if self._window_in_range():
            add("window", "window", 1.0, "[E] 观察窗 · 查看堆芯")
        if self._panel_in_range():
            if self._in_coolant_room():
                add("coolant_panel", "coolant_panel", 2.0, "[E] 冷却液泵控制面板")
            else:
                add("panel", "panel", 2.0, "[E] 反应堆控制面板")

        return out

    def _select_interact_index(self, targets=None):
        """返回当前选中的交互目标下标：优先沿用上次选中项，消失则回落到最近目标。"""
        targets = targets if targets is not None else self._interact_targets()
        if not targets:
            self._interact_index = 0
            self._interact_sel_key = None
            return 0
        key = getattr(self, "_interact_sel_key", None)
        if key is not None:
            for i, t in enumerate(targets):
                if t["key"] == key:
                    self._interact_index = i
                    return i
        best = min(range(len(targets)), key=lambda i: targets[i]["dist"])
        self._interact_index = best
        self._interact_sel_key = targets[best]["key"]
        return best

    def cycle_interact(self, direction):
        """滚轮切换交互目标（仅在有多个可交互目标时生效）。返回是否消费了滚轮事件。"""
        targets = self._interact_targets()
        if len(targets) < 2:
            return False
        idx = self._select_interact_index(targets)
        idx = (idx + direction) % len(targets)
        self._interact_sel_key = targets[idx]["key"]
        self._interact_index = idx
        self.interact_prompt = ""
        self._update_interact_prompt()
        self.audio.play("ui_move")
        return True

    def _nearest_npc(self, max_dist=48):
        best, bd = None, max_dist * max_dist
        for n in self.npcs:
            d = (n.x - self.player.x) ** 2 + (n.y - self.player.y) ** 2
            if d <= bd:
                best, bd = n, d
        return best

    def open_reactor_panel(self):
        """K 键 / 观察窗查看：反应堆状态视图（只读，观察窗视图 + 系统总览）。"""
        state = self.machine.states[GameState.PUZZLE]
        state.open_reactor(readonly=True)
        self.machine.change(GameState.PUZZLE)

    def open_reactor_console(self):
        """控制面板（四段式长面板）：靠近控制面板按 E 打开，可操作。"""
        state = self.machine.states[GameState.PUZZLE]
        state.open_reactor(readonly=False, console=True)
        self.machine.change(GameState.PUZZLE)

    def open_coolant_console(self):
        """冷却液室长控制面板（泵 1 / 泵 2 拉杆 + 各泵开关）：靠近面板按 E 打开，可操作。"""
        state = self.machine.states[GameState.PUZZLE]
        state.open_coolant_console()
        self.machine.change(GameState.PUZZLE)

    def _near_observation_window(self, max_dist=175.0):
        """玩家是否处于观察窗辐射范围（控制室一侧贴近玻璃）。"""
        rm = self.region_mgr
        win = rm.current.get("observation_window") if rm.current else None
        if not win:
            return False
        d = math.hypot(win["cx"] - self.player.x, win["cy"] - self.player.y)
        return d <= max(float(win.get("radius", max_dist)), 0.0) + 1e-6

    def _panel_in_range(self):
        """玩家是否处于长控制面板交互范围（控制室 / 冷却液室沿面板排一带）。"""
        rm = self.region_mgr
        if rm.current_id not in (self.reactor.cfg.get("region", "reactor_core"), "cooling_room"):
            return False
        panel = rm.current.get("control_panel")
        if not panel:
            return False
        px, py = self.player.x, self.player.y
        return (panel["x1"] - 32 <= px <= panel["x2"] + 32
                and panel["y1"] - 8 <= py <= panel["y2"] + 44)

    def _in_coolant_room(self):
        return self.region_mgr.current_id == "cooling_room"

    def _window_in_range(self):
        """玩家是否处于观察窗交互范围（隔墙两侧均可，贴玻璃为准）。"""
        rm = self.region_mgr
        if rm.current_id != self.reactor.cfg.get("region", "reactor_core"):
            return False
        win = rm.current.get("observation_window")
        if not win:
            return False
        if not (win["cy"] - 72 <= self.player.y <= win["cy"] + 44):
            return False                       # 只在贴墙一带内触发（两侧通用）
        return abs(self.player.x - win["cx"]) <= win["half_w"] + 40

    def _on_hit_wall(self, x, y, b):
        """子弹打墙：火花 + 弹孔（1~2 秒淡出）+ 叮当声。"""
        gf = self._current_gunfeel()
        dec = gf.get("decal", {}) or {}
        self.particles.emit("spark", x, y, angle=None)
        self.decals.add_hole(x, y, size=float(dec.get("size", 5)),
                             life=float(dec.get("life", 1.6)))
        self.audio.play("hit_wall", pan=self._pan(x))

    @staticmethod
    def _is_green(color):
        """变异体多为绿色：绿通道明显高于红通道就喷绿汁，否则喷血。"""
        try:
            return int(color[1]) > int(color[0]) + 28
        except (TypeError, IndexError):
            return False

    def _explode_at(self, b, x, y):
        """爆炸弹撞墙：范围伤害 + 爆点特效（榴弹控制棒驱动机构「崩解」的唯一入口）。

        伤害从中心向外线性衰减到 40%（`k = 1 - 0.6 * d / radius`），
        所以「炸在怪脚边」和「炸在怪堆外圈」差别明显，逼人算提前量。
        """
        radius = max(1.0, float(getattr(b, "explode_radius", 0.0) or 0.0))
        base = float(getattr(b, "explode_damage", 0.0) or 0.0)
        # 特效：中心火花 + 碎片 + 弹坑；声音走 explosion（比 hit_wall 重得多）
        self.particles.emit("spark", x, y, count=22)
        self.particles.emit("debris", x, y, count=8)
        self.particles.emit("impact", x, y)
        self.decals.add_hole(x, y, size=radius * 0.22, life=3.0)
        self.audio.play("explosion", pan=self._pan(x))
        try:
            self.shaker.kick(6.0, 0.22)
        except Exception:
            pass
        self.flash_screen(tuple(min(255, c) for c in b.color), 0.10, 90)
        total = 0.0
        for e in list(self.enemies):
            if e.dead:
                continue
            d = math.hypot(e.x - x, e.y - y)
            if d > radius + getattr(e, "radius", 0):
                continue
            k = max(0.4, 1.0 - 0.6 * (d / radius))
            dmg = base * k
            total += dmg
            killed = e.take_damage(dmg)
            px, py = e.x, e.y
            gore = "ichor" if self._is_green(getattr(e, "color", (200, 60, 60))) else "blood"
            self.particles.emit(gore, px, py)
            if killed:
                self.on_enemy_killed(e)
        if total > 0:
            self.decals.add_text(x, y - 18, f"{int(total)}", (255, 190, 130), 0.8, 20)

    def _on_hit_enemy(self, e, b, dmg=None, at=None, crit_ok=True):
        """子弹命中敌人：闪白 + 体液飞溅 + 暴击飘字。

        dmg / at 供「链电」这类非直射伤害复用同一套反馈（伤害与命中点都可由外部给定）。
        返回是否击杀（击杀后的掉落仍在调用方处理）。
        """
        gf = self._current_gunfeel()
        crit_cfg = gf.get("crit", {}) or {}
        crit = crit_ok and random.random() < float(crit_cfg.get("chance", 0.0))
        base = float(b.damage_at() if dmg is None else dmg)
        hit_dmg = base * (float(crit_cfg.get("mult", 2.0)) if crit else 1.0)
        killed = e.take_damage(hit_dmg)
        # 霜牙的减速：命中即挂，多次命中取更强/更长（死亡后不必再挂）
        sm = float(getattr(b, "slow_mult", 1.0) or 1.0)
        st = float(getattr(b, "slow_time", 0.0) or 0.0)
        if not killed and st > 0.0 and sm < 1.0 and hasattr(e, "apply_slow"):
            e.apply_slow(sm, st)

        hx, hy = (b.x, b.y) if at is None else at
        gore = "ichor" if self._is_green(getattr(e, "color", (200, 60, 60))) else "blood"
        self.particles.emit(gore, hx, hy)
        pan = self._pan(e.x)
        if crit:
            self.particles.emit("crit", hx, hy)
            self.decals.add_text(e.x, e.y - getattr(e, "radius", 12) - 14,
                                 f"{int(hit_dmg)}!", (255, 216, 92), 0.9, 22)
            self.audio.play("crit", pan=pan)
        else:
            self.audio.play("hit_flesh", pan=pan)
        return killed

    def _resolve_bullet_hits(self, damage_enemies=True):
        """一帧内结算所有子弹：墙 / 敌人（含穿透、反弹、链电）。

        顺序很关键：**墙的命中点与敌人的命中点按轨迹上的先后比**，不能简单地
        「先查墙再查敌人」——那样「子弹先穿过敌人、再撞墙」会算成只撞墙；
        反之「墙在敌人前面」时子弹也不该打到墙后面的敌人。
        """
        # 敌人查询加速：敌人较多时构建四叉树，否则退化为线性遍历（更省）
        qt, max_r = self._build_enemy_quadtree()
        for b in self.weapon.bullets:
            if not b.active:
                continue
            # 队友子弹轨迹（纯视觉）：只判墙，不参与任何伤害/击杀/链电
            if getattr(b, "cosmetic", False):
                wall = self._bullet_hits_wall(b)
                if wall is not None:
                    b.active = False
                    self._on_hit_wall(wall[0], wall[1], b)
                continue
            # 1) 墙体：沿本帧轨迹扫掠采样，拿到命中点及其轨迹参数（0~1）
            wall = self._bullet_hits_wall(b)
            wall_t = None
            if wall is not None:
                seg = math.hypot(b.x - b.prev_x, b.y - b.prev_y)
                dist = math.hypot(wall[0] - b.prev_x, wall[1] - b.prev_y)
                wall_t = (dist / seg) if seg > 1e-6 else 0.0
            # 2) 其他玩家（集结区 PvP）：人挡在枪口前先吃子弹
            if damage_enemies and self.lan.is_warmup():
                hit_player = None
                for (tpid, tx, ty, tr) in self.pvp_targets(exclude_pid="p1"):
                    res = self._segment_circle_hit(b, tx, ty, tr)
                    if res is None:
                        continue
                    t, hx, hy = res
                    if wall_t is not None and t > wall_t:
                        continue
                    hit_player = (tpid, hx, hy, t)
                    break
                if hit_player is not None:
                    tpid, hx, hy, _t = hit_player
                    self.pvp_hit(tpid, b.damage_at(hx, hy), hx, hy, "p1")
                    b.active = False
                    continue
            # 3) 敌人（只取墙之前的那些）
            if damage_enemies:
                if qt is not None:
                    candidates = qt.query_circle(b.x, b.y, b.radius + max_r)
                else:
                    candidates = self.enemies
                for e in candidates:
                    if e.dead or id(e) in b.hits:
                        continue
                    res = self._segment_circle_hit(b, e.x, e.y, b.radius + e.radius)
                    if res is None:
                        continue
                    t, hx, hy = res
                    if wall_t is not None and t > wall_t:
                        continue      # 墙在这只敌人前面，打不到
                    if e.type == "boss":
                        self.tutorial.notify("boss_damage", b.damage)
                    killed = self._on_hit_enemy(e, b, at=(hx, hy))
                    if b.chain > 0:
                        self._chain_lightning(e, b)
                    if killed:
                        self.on_enemy_killed(e)
                    if b.pierce > 0:
                        # 穿透：记下这个目标，扣一次额度，子弹继续飞
                        b.pierce -= 1
                        b.hits.add(id(e))
                        continue
                    b.active = False
                    break
            if not b.active:
                continue
            # 4) 墙：还活着才结算。电弧枪会弹回来，其余直接消失
            if wall is not None:
                if b.bounces > 0 and self._bounce_bullet(b, wall[0], wall[1]):
                    continue
                b.active = False
                if getattr(b, "explode_radius", 0.0) > 0.0:
                    self._explode_at(b, wall[0], wall[1])
                else:
                    self._on_hit_wall(wall[0], wall[1], b)

    @staticmethod
    def _segment_circle_hit(b, cx, cy, r):
        """本帧轨迹（prev → cur）与圆的**首次交点**。

        高速子弹不能只判端点：磁轨炮 3000px/s 一帧走 50px，比敌人直径还大。
        返回 (t, x, y)，t ∈ [0,1] 为轨迹参数；未命中返回 None。
        用首次交点而不是「最近点」，是为了能和墙体命中点比较先后顺序。
        """
        x1, y1 = b.prev_x, b.prev_y
        dx = b.x - x1
        dy = b.y - y1
        a = dx * dx + dy * dy
        if a <= 1e-6:
            if _hit(x1, y1, cx, cy, r):
                return 0.0, x1, y1
            return None
        fx, fy = x1 - cx, y1 - cy
        c = fx * fx + fy * fy - r * r
        if c <= 0.0:                     # 起点已经在圆内
            return 0.0, x1, y1
        bq = 2.0 * (fx * dx + fy * dy)
        disc = bq * bq - 4.0 * a * c
        if disc < 0.0:
            return None
        t = (-bq - math.sqrt(disc)) / (2.0 * a)
        if t < 0.0 or t > 1.0:
            return None
        return t, x1 + dx * t, y1 + dy * t

    def _bounce_bullet(self, b, hx, hy):
        """电弧弹撞墙反弹：按墙面法线镜像速度。返回 False 表示卡在死角、应销毁。"""
        probe = 7.0
        nx = ny = 0
        if self.scene.blocked(hx + probe, hy, 0):
            nx = -1
        elif self.scene.blocked(hx - probe, hy, 0):
            nx = 1
        if self.scene.blocked(hx, hy + probe, 0):
            ny = -1
        elif self.scene.blocked(hx, hy - probe, 0):
            ny = 1
        if nx == 0 and ny == 0:
            # 两边都被堵（墙角）：直接反向，别让子弹卡在里面
            nx = ny = 1
        if nx:
            b.vx = -b.vx
        if ny:
            b.vy = -b.vy
        b.bounces -= 1
        # 把子弹放回命中点并沿新方向挪一点，避免下一帧又在同一格判定
        b.x = hx + (nx * (b.radius + 3) if nx else 0)
        b.y = hy + (ny * (b.radius + 3) if ny else 0)
        b.prev_x, b.prev_y = b.x, b.y
        self.particles.emit("spark", hx, hy)
        self.decals.add_arc(hx, hy, b.x, b.y, life=0.09, color=b.color)
        self.audio.play("hit_wall", pan=self._pan(hx))
        # 挪完之后还卡在墙里 → 说明是极窄的死角，直接销毁，别让它原地鬼畜
        return not self.scene.blocked(b.x, b.y, 0)

    def _chain_lightning(self, src, b):
        """链电：从刚命中的目标向最近的敌人逐个跳电，每跳伤害按 falloff 衰减。"""
        dmg = b.damage * 1.0
        visited = set(b.hits) | {id(src)}
        node = src
        hops = b.chain
        radius2 = max(1.0, b.chain_radius) ** 2
        while hops > 0:
            best, bd = None, radius2
            for e in self.enemies:
                if e.dead or id(e) in visited:
                    continue
                d = (e.x - node.x) ** 2 + (e.y - node.y) ** 2
                if d < bd:
                    bd, best = d, e
            if best is None:
                return
            visited.add(id(best))
            dmg *= b.chain_falloff
            self.decals.add_arc(node.x, node.y, best.x, best.y, life=0.16,
                                color=(196, 178, 255))
            self.particles.emit("spark", best.x, best.y)
            killed = self._on_hit_enemy(best, b, dmg=dmg, at=(best.x, best.y))
            if killed:
                self.on_enemy_killed(best)
            node = best
            hops -= 1

    def _build_enemy_quadtree(self):
        """工作量（存活敌人 × 活跃子弹）达阈值时构建四叉树，返回 (tree, 最大半径)。"""
        live_bullets = 0
        for b in self.weapon.bullets:
            if b.active:
                live_bullets += 1
        live = [e for e in self.enemies if not e.dead]
        if (not self.qt_enabled or not live or live_bullets == 0
                or len(live) * live_bullets < self.qt_work_threshold):
            return None, 0.0
        w = self.scene.world_width or 1
        h = self.scene.world_height or 1
        max_r = 0.0
        for e in live:
            if e.radius > max_r:
                max_r = e.radius
        qt = build_quadtree(live, w, h, self.qt_capacity, self.qt_max_depth)
        return qt, max_r

    def _bullet_hits_wall(self, b):
        """子弹与墙体的扫掠碰撞。返回命中点 (x, y) 或 None。

        高速子弹（1200~1500 px/s）单帧可移动 20~75px，超过一格宽度，
        故沿 prev→cur 分段采样（步长 ≤ segment_step），防止穿墙。
        """
        scene = self.scene
        if scene.collision_layer is None:
            return None
        dx = b.x - b.prev_x
        dy = b.y - b.prev_y
        dist = math.hypot(dx, dy)
        step = self._bullet_segment_step
        steps = max(1, int(dist / step))
        for i in range(1, steps + 1):
            t = i / steps
            x = b.prev_x + dx * t
            y = b.prev_y + dy * t
            if scene.blocked(x, y, 0):
                return x, y
        return None

    # ---------------------------------------------------------- 世界回调（供实体调用）
    def blocked(self, x, y, radius):
        return self.scene.blocked(x, y, radius)

    def on_enemy_attack(self, enemy, player):
        # 联机：怪物打到的是远端玩家 → 只把这一下转发过去，本机不扣血
        peer = getattr(player, "net_pid", None)
        if peer:
            self.lan.damage_peer(peer, enemy.damage, enemy.type)
            return
        self.damage_player(enemy.damage, enemy_type=enemy.type)

    def spawn_enemy_projectile(self, enemy, player):
        import math
        angle = math.atan2(player.y - enemy.y, player.x - enemy.x)
        self.enemy_projectiles.append(
            self._new_projectile(enemy.x, enemy.y, angle, enemy.projectile_speed,
                                 enemy.damage, enemy.color)
        )

    def on_enemy_killed(self, enemy):
        """敌人死亡：掉落物品。Boss 记入已击败列表并给专属掉落。"""
        self.tutorial.notify("kill")
        self._apply_kill_mods()          # 吸血 / 净化等特殊模块
        drops = enemy.data.get("drops", [])
        for d in drops:
            if random.random() <= d.get("chance", 0):
                item = self.inventory.item_defs.get(d["item"])
                if item:
                    drop = Drop(d["item"], d.get("amount", 1), enemy.x, enemy.y,
                                item.color, item.name, item.category)
                    self.items.append(drop)
        if enemy.type == "boss":
            # 训练模拟舱的演练 BOSS 不计入正式进度：否则会污染正式关的同 id Boss，
            # 导致 turbine_hall 的 turbine_vine 永远不再刷新。
            if not getattr(self, "tutorial_mode", False):
                self.region_mgr.cleared_bosses.add(enemy.id)
            self.audio.play("impact")
            self.toast(f"击败 Boss：{enemy.name}！", 3.0)
            self._sync_audio_mood()   # Boss 已清 → BGM 回到区域氛围
            # 任务信号：击败 Boss（M11）——训练关不计入正式任务
            if not getattr(self, "tutorial_mode", False):
                self.quests.on_boss(enemy.id, self._on_quest_progress)
                self._auto_save(f"击败 Boss · {enemy.name}")
        else:
            self.toast(f"击杀 {enemy.name}")

    # ---------------------------------------------------------- 死亡 / 复活（M7）
    def on_player_death(self):
        """死亡：装备分散掉落到相邻 2 区域，消耗品保留 50%，剧情/钥匙卡不丢。"""
        if getattr(self, "_death_handled", False):
            return
        self._death_handled = True
        keep_categories = {"story", "keycard", "consumable"}
        scattered = []
        new_slots = [None] * self.inventory.capacity
        for i, s in enumerate(self.inventory.slots):
            if s is None:
                continue
            cat = s.item.category
            if cat in ("story", "keycard"):
                new_slots[i] = s  # 全部保留
            elif cat == "consumable":
                kept = max(1, s.amount // 2)
                s.amount = kept
                new_slots[i] = s
                lost = s.amount - kept
                if lost > 0:
                    scattered.append((s.item, lost))
            else:
                scattered.append((s.item, s.amount))  # 武器/改装/材料掉落
        self.inventory.slots = new_slots
        # 掉落到相邻区域 + 当前区域
        rm = self.region_mgr
        idx = next((i for i, r in enumerate(rm.region_defs) if r["id"] == rm.current_id), 0)
        neighbors = []
        for di in (-1, 1):
            ni = idx + di
            if 0 <= ni < len(rm.region_defs):
                neighbors.append(rm.region_defs[ni])
        neighbors.append(next(r for r in rm.region_defs if r["id"] == rm.current_id))
        # 分配到 2 个区域
        targets = neighbors[:2] if len(neighbors) >= 2 else neighbors
        from src.world.region_builder import TILE
        for k, (item, amount) in enumerate(scattered):
            region = targets[k % len(targets)]
            coll = None
            # 用该区域生成数据找落点
            from src.world.region_builder import build_region
            data = build_region(region)
            c = data["collision"]
            rows, cols = data["rows"], data["cols"]
            cx, cy = cols // 2, rows // 2
            d = Drop(item.id, amount, cx * TILE, cy * TILE, item.color, item.name, item.category)
            self.lost_items.setdefault(region["id"], []).append(d)
        msg = f"你倒下了。装备散落在 {len(targets)} 个区域，消耗品保留一半。"
        print(f"[死亡] {msg}")

    def respawn_from_checkpoint(self):
        self.player.health = self.player.max_health * 0.6
        self.player.contamination = min(self.player.contamination, 800)
        self._death_handled = False
        self._place_player_at_spawn()
        # Boss 不消失：重置为满血 / 一阶段 / 出生点，让 Boss 战可以重新挑战
        boss_reset = False
        for e in self.enemies:
            if e.type == "boss":
                e.reset_boss()
                boss_reset = True
        self.machine.change(GameState.PLAYING)
        self.toast("从检查点恢复 · Boss 已重新就位" if boss_reset else "从检查点恢复")

    def _update_blast_audio(self):
        """紧急停堆 的连爆音效：首发作重型爆炸，其后几台按节拍接力脆响。"""
        r = self.reactor
        if not r.blast_seq:
            return
        if r.blast_seq != self._blast_seq_seen:
            self._blast_seq_seen = r.blast_seq
            self._blast_beats = 0
        # 只在引爆瞬间补播：读档 / 跨帧跳跃（blast_time 已很大）不重播
        if r.blast_time <= 0.0 or r.blast_time > 1.0:
            return
        interval = max(0.02, r.blast_beat_interval)
        want = min(max(1, r.pl_count), int(r.blast_time / interval) + 1)
        while self._blast_beats < want:
            self._blast_beats += 1
            self.audio.play("explosion" if self._blast_beats == 1 else "blast_crack")

    def fire_damage_mult(self):
        """辐射转化器：把侵入体内的辐射能量当作额外伤害系数（上限 +60%）。"""
        return 1.0 + max(0.0, min(self.rad_charge_cap, self.rad_charge))

    def alert_enemies(self, x, y, radius):
        """开火噪音：半径内的敌人前往声源查看（消音器=更小的半径=更少敌人被惊动）。"""
        if radius is None or radius <= 0:
            return
        r2 = float(radius) ** 2
        for e in self.enemies:
            if e.dead:
                continue
            if (e.x - x) ** 2 + (e.y - y) ** 2 <= r2:
                e.alert(x, y)

    def _apply_kill_mods(self):
        """击杀触发特殊模块：吸血（回血）与净化（降污染）。"""
        w = self.weapon.current_weapon()
        if w is None:
            return
        eff = w.effects()
        heal = float(eff.get("lifesteal", 0.0) or 0.0)
        if heal > 0:
            before = self.player.health
            self.player.health = min(self.player.max_health, self.player.health + heal)
            if self.player.health > before:
                self.particles.emit("spark", self.player.x, self.player.y,
                                    count=4, color=(255, 110, 140))
        cleanse = float(eff.get("cleanse", 0.0) or 0.0)
        if cleanse > 0 and self.player.contamination > 0:
            self.player.contamination = max(0.0, self.player.contamination - cleanse)
            self.particles.emit("spark", self.player.x, self.player.y,
                                count=4, color=(120, 235, 190))

    def damage_player(self, damage, enemy_type="default", boss_phase=1, pvp=False):
        if self.tutorial_mode:
            return 0          # 训练模拟舱：无敌
        if getattr(self, "cheat_god", False):
            return 0          # /lh 锁血无敌
        if self.player.health <= 0:
            return
        if pvp and self.pvp_invuln > 0:
            return 0          # 集结区复活后的短暂无敌
        self.player.health = max(0.0, self.player.health - damage)
        self.player.hurt_timer = 0.30      # 受伤动画（2 帧）
        # 联机：在覆盖式界面（背包/机关/日志…）里被怪物打时，边框要红一下
        self.hurt_flash = 0.9
        if pvp:
            # 玩家对打只掉血、不涨污染：否则互相扫两梭子就把人打废了
            return 0
        gained = self.contamination.apply_hit(self.player, enemy_type, boss_phase)
        # 辐射转化器：本次吸收的污染按比例转成伤害加成
        w = self.weapon.current_weapon()
        ratio = float((w.effects().get("rad_to_damage", 0.0) if w else 0.0) or 0.0)
        if ratio > 0 and gained:
            self.rad_charge = min(self.rad_charge_cap, self.rad_charge + gained * ratio)
        return gained

    def on_reload_started(self):
        """换弹开始：在握把处甩出弹匣（下落粒子）+ 音效。"""
        w = self.weapon.current_weapon()
        grip = self.player.gun_pose(w)[0]
        self.particles.emit("mag", grip[0], grip[1], count=1)
        self.audio.play("reload")

    # ---------------------------------------------------------- 弹药补充（能量弹匣）
    def ammo_item_amount(self):
        """每个能量弹匣补充的备弹量（来自 items.json 的 effect）。"""
        item = self.inventory.item_defs.get("ammo")
        if item is None or not item.effect:
            return 0
        return int(item.effect.get("amount", 30))

    def use_ammo_item(self):
        """消耗一个能量弹匣，为当前武器补充备弹。返回是否成功。"""
        amount = self.ammo_item_amount()
        if amount <= 0 or not self.inventory.has("ammo"):
            return False
        self.inventory.remove("ammo", 1)
        self.weapon.add_ammo(amount)
        self.audio.play("reload")
        self.toast(f"装填能量弹匣 · 备弹 +{amount}")
        return True

    def reload_weapon(self):
        """R 键换弹。备弹耗尽时自动从背包装填一个能量弹匣后继续换弹。"""
        w = self.weapon.current_weapon()
        if w is None:
            return False
        if self.weapon.start_reload():
            return True
        if w.ammo >= w.magazine:
            return False
        if w.reserve <= 0 and self.inventory.has("ammo"):
            self.use_ammo_item()
            return self.weapon.start_reload()
        if w.reserve <= 0:
            self.toast("备弹耗尽 · 需要能量弹匣（击杀敌人或商店购买）", 2.0)
            self.audio.play("ui_cancel")
        return False

    def simulate_enemy_hit(self, enemy_type="humanoid", boss_phase=1, damage=8.0):
        gained = self.damage_player(damage, enemy_type, boss_phase)
        print(f"[战斗] 被{enemy_type}命中: -{damage:.0f}HP, 污染 +{gained:.1f}")

    # ---------------------------------------------------------- 交互
    def interact(self):
        """E 键交互：执行当前选中的交互目标（多目标重合时用滚轮切换）。

        优先级顺序：出入口切区 > NPC 对话 > 机关 > 拾取 > 反应堆/净化点。
        """
        targets = self._interact_targets()
        if targets:
            idx = self._select_interact_index(targets)
            t = targets[idx]
            self._do_interact(t)
            return
        # 无实体目标：净化点被动提示
        if self.scene.is_in_purifier(self.player.x, self.player.y):
            self.toast("净化点：污染值正在回落")

    def _do_interact(self, target):
        """按目标类型派发交互行为。"""
        kind, obj = target["kind"], target["obj"]
        if kind == "door":
            self.try_use_door(obj)
            return
        if kind == "npc":
            self.start_dialog(obj)
            return
        if kind == "puzzle_locked":
            self.toast(target["prompt"] or "有人正在操作机关", 1.6)
            self.audio.play("ui_cancel")
            return
        if kind == "puzzle":
            blocker = self.lan.puzzle_blocker(getattr(obj, "id", ""))
            if blocker:
                # 有人正在操作：别人只能看着，避免两个人各解一半
                self.toast(f"{blocker} 正在操作机关", 1.6)
                self.audio.play("ui_cancel")
                return
            state = self.machine.states[GameState.PUZZLE]
            state.open(obj)
            self.machine.change(GameState.PUZZLE)
            return
        if kind == "item":
            self.pickup(obj)
            return
        if kind == "steel_door":
            self.toggle_steel_door()
            return
        if kind == "window":
            self.open_reactor_panel()
            return
        if kind == "panel":
            self.open_reactor_console()
            return
        if kind == "coolant_panel":
            self.open_coolant_console()
            return

    # ---------------------------------------------------------- 对话（M11）
    def start_dialog(self, npc):
        node = self.dialogs.start(npc.id)
        if node is None:
            self.toast(f"{npc.name} 没有可说的话")
            return
        npc.talked = True
        self.npc_talked.add(npc.id)
        state = self.machine.states[GameState.DIALOG]
        state.open(npc)
        self.machine.change(GameState.DIALOG)

    def end_dialog(self):
        self.dialogs.end()
        self.machine.change(GameState.PLAYING)

    # ---------------------------------------------------------- 结局（M12）
    def on_reactor_meltdown(self):
        """熔毁倒计时归零：若仍在设施内部 → 先播熔毁演出，再进熔毁结局。"""
        if getattr(self, "fled", False):
            return
        self.start_meltdown_cinematic()

    def start_meltdown_cinematic(self):
        """进入不可跳过的熔毁过场（只进一次）。"""
        if self.machine.current_name == GameState.MELTDOWN_CINEMATIC:
            return False
        self.reactor.meltdown = True
        self._meltdown_done = True
        self.machine.change(GameState.MELTDOWN_CINEMATIC)
        return True

    def debug_meltdown(self):
        """F7 调试：把熔毁倒计时直接清零并触发演出（不用真等 320 + 120 秒）。"""
        r = self.reactor
        if r.phase != "critical":
            r.phase = "critical"
            r.phase_seq += 1
            r.shield = 0.0
            r.shield_broken = True
        r.meltdown = True
        r.critical_total = r.meltdown_duration
        r.critical_timer = 0.0
        r.meltdown_timer = 0.0
        r.meltdown_elapsed = 0.0
        self._meltdown_done = False
        return self.start_meltdown_cinematic()

    # ---------------------------------------------------------- 危机阶段（护盾 → 临界 → 逃生）
    def shake_screen(self, amp=14.0, duration=0.55, freq=36.0):
        """屏幕震动（演出/事件用，绕过枪感的 4px 上限；只偏移绘制，不影响瞄准）。"""
        try:
            sh = self.shaker
            sh.amp = float(amp)
            sh.dur = max(0.05, float(duration))
            sh.left = sh.dur
            sh.freq = float(freq)
            sh.t = 0.0
        except Exception:
            pass

    def on_shield_broken(self):
        """护盾归零（不管怎么掉的）：剧震 + 红光 + 进入紧急关机窗口（**不自动引爆**）。"""
        self.shake_screen(18.0, 0.9, 32.0)
        self.flash_screen((255, 96, 66), 0.42, 62)
        try:
            self.audio.play("explosion", pan=0.0)
        except Exception:
            pass
        secs = int(round(getattr(self.reactor, "emergency_total", 320.0)))
        target = int(round(getattr(self.reactor, "shutdown_temp", 400.0)))
        self.toast(f"护盾破裂！{secs} 秒内回控制台启动引爆手续，"
                   f"把温度降到 {target}°C 即自动关机", 5.0)
        self.log.warn(f"护盾归零 → 紧急关机窗口 {secs}s / 额定关机温度 {target}°C", tag="SYS")
        # 联机特有：整段护盾破裂过场。房主广播，客户端收到 sbrk 后同时起播；
        # 单机保持原来的「剧震 + 红闪」，不打断节奏。
        if self.lan.in_game:
            try:
                if self.lan.host is not None:
                    self.lan.broadcast_shield_break()
            except Exception:
                pass
            self.start_video("mt_shutdown", "shield")

    def start_shutdown_cinematic(self):
        """温度压到关机阈值：进「两侧绿色 冷却回路对射 → 核心小爆炸」的成功演出。"""
        if self.machine.current_name in (GameState.SHUTDOWN_CINEMATIC,
                                         GameState.MELTDOWN_CINEMATIC):
            return False
        self.machine.change(GameState.SHUTDOWN_CINEMATIC)
        return True

    def finish_shutdown(self):
        """关机演出结束：危机解除 → 结算「生还」结局。"""
        if self.machine.current_name == GameState.SHUTDOWN_CINEMATIC:
            self.machine.change(GameState.PLAYING)
        self.reactor.resolve_shutdown()
        self.on_reactor_resolved()
        self.trigger_ending()

    def on_reactor_critical(self):
        """320 秒窗口耗尽：核心膨胀 + 小范围爆炸，转临界逃生阶段。"""
        self.start_critical_cinematic()

    def start_critical_cinematic(self):
        """降温窗口耗尽：播「核心膨胀 + 小爆炸」的临界演出（只进一次）。"""
        if self.machine.current_name in (GameState.CRITICAL_CINEMATIC,
                                         GameState.MELTDOWN_CINEMATIC):
            return False
        self.machine.change(GameState.CRITICAL_CINEMATIC)
        return True

    def finish_critical(self):
        """临界演出结束：回到游戏，120 秒逃生倒计时开始跑。"""
        if self.machine.current_name == GameState.CRITICAL_CINEMATIC:
            self.machine.change(GameState.PLAYING)
        secs = int(round(getattr(self.reactor, "critical_total", 120.0)))
        self.toast(f"临界状态 · {secs} 秒内抵达下水道逃生点！", 5.0)
        self.log.warn(f"临界阶段开始 · 逃生倒计时 {secs}s", tag="SYS")

    def on_reactor_resolved(self):
        """自动关机完成：危机解除。"""
        self.toast("关机成功 —— 反应堆已安全停堆，危机解除。", 4.5)
        self.log.add("SYS", "自动关机完成 → 危机解除")

    def apply_reactor_net(self, d, first=False):
        """客户端：应用房主快照里的反应堆状态，并在阶段变化时做本地呈现。

        房主权威：温度积分、引爆判定、倒计时全部以快照为准，本机不重复模拟；
        这里只负责把「阶段跳变」翻译成所有人都能看到/听到的演出与提示。
        """
        r = self.reactor
        if not r.active or not isinstance(d, dict):
            return
        prev_phase = r.phase
        prev_meltdown = r.meltdown
        r.apply_net(d)
        if first:
            return                      # 首包只对齐状态，不补演旧转场
        if r.phase != prev_phase:
            if r.phase == "emergency":
                self.on_shield_broken()
            elif r.phase == "blast":
                self.toast("队友已紧急停堆 阵列 —— 热源清零，温度正在回落", 3.0)
            elif r.phase == "shutdown":
                self.start_shutdown_cinematic()
            elif r.phase == "critical":
                self.start_critical_cinematic()
            elif r.phase == "resolved":
                # 演出有时还没播完 resolved 就到了（网络先到）：把临界演出收掉再结算
                if self.machine.current_name in (GameState.PLAYING,
                                                 GameState.CRITICAL_CINEMATIC):
                    if self.machine.current_name == GameState.CRITICAL_CINEMATIC:
                        self.machine.change(GameState.PLAYING)
                    if r.escape_done:
                        if not getattr(self.lan, "escape_toast_done", False):
                            self.lan.escape_toast_done = True
                            self.toast("有队友已从下水道逃生 —— 反应堆危机解除", 3.5)
                    else:
                        self.on_reactor_resolved()
        # 熔毁：临界倒计时归零（房主已触发熔毁演出）→ 本机同步进演出
        if (r.phase == "critical" and r.critical_timer <= 0.0
                and not getattr(self, "_meltdown_done", False)):
            self.start_meltdown_cinematic()

    def try_critical_escape(self):
        """临界阶段跑到下水道逃生点：存活，直接进逃离结局。"""
        r = self.reactor
        if getattr(r, "phase", "") != "critical":
            return False
        if not r.resolve_escape():
            return False
        self.fled = True
        self.audio.play("ui_confirm")
        self.toast("你钻进下水道，身后的RBMK-4号机组 在轰鸣中坍塌……", 4.0)
        self.log.add("SYS", "临界逃生成功")
        self.trigger_ending("escape")
        return True

    # ---------------------------------------------------------- 开场演出
    def video_enabled(self):
        cfg = self.config.get("video.json") or {}
        return bool(cfg.get("enabled", True))

    def video_ready(self, key):
        """视频素材与解码器都在，才敢把演出交给它。"""
        import os
        from src.systems.video_player import find_ffmpeg, find_media_dir
        cfg = self.config.get("video.json") or {}
        meta = (cfg.get("videos") or {}).get(key) or {}
        if not cfg.get("enabled", True) or not meta:
            return False
        if not find_ffmpeg():
            return False
        name = os.path.basename(str(meta.get("file", "")))
        return bool(name) and os.path.isfile(os.path.join(find_media_dir(), name))

    def start_video(self, key, kind="intro", start_at=0.0):
        """进入视频演出。返回是否真的切过去了（素材缺失时不切，调用方走回退）。"""
        if self.machine.current_name in (GameState.VIDEO, GameState.INTRO_CINEMATIC):
            return False
        if not self.video_ready(key):
            return False
        self._video_req = {"key": key, "kind": kind, "start_at": float(start_at or 0.0)}
        self.machine.change(GameState.VIDEO)
        return True

    def start_video_intro(self, key="mt_start", start_at=0.0):
        """联机开局：全队一起播房主选中的那段启动动画（v7.13 起联机固定走视频）。

        `key` 由房主随 START 下发（`mt_start` / `mt_start2`），保证全队同一段。
        素材缺失 / 没有解码器 → 老老实实退回原来的 INTRO 演出，别少一段开场。
        """
        if self.start_video(key, "intro", start_at):
            self.log.add("SYS", f"联机开场：播放启动动画（{key}）")
            return True
        return self.start_intro(start_at=start_at)

    def on_net_video_skip(self):
        """房主按了 Enter 开始游戏：立刻关掉视频进对局。"""
        if self.machine.current_name != GameState.VIDEO:
            return
        st = self.machine.current
        if st is not None and hasattr(st, "on_net_skip"):
            st.on_net_skip()

    def on_net_shield_break(self):
        """房主说护盾破了：客户端跟着播同一段演出（联机特有）。"""
        if not self.lan.in_game:
            return
        if self.machine.current_name != GameState.PLAYING:
            return
        if self.start_video("mt_shutdown", "shield"):
            self.log.add("NET", "护盾破裂：播放过场")

    def start_intro(self, after=None, start_at=None):
        """进入开场演出。`after='tutorial'` 表示演完继续弹教学说明卡。

        演出本身**不依赖网络**：7 秒后一定自己结束并切 PLAYING，
        所以哪怕联机包丢了，也不会有人被留在黑屏里。

        `start_at`：从时间轴的第几秒开始（联机里按房主的开演时刻对齐）。
        加载慢的一端会直接跳到中段；落后超过总时长则**跳过演出**直接进游戏，
        不会出现「别人已经在打枪、你还在看黑屏」。
        """
        if self.machine.current_name == GameState.INTRO_CINEMATIC:
            return False
        self._intro_after = after
        self._intro_start_at = float(start_at or 0.0)
        self.machine.change(GameState.INTRO_CINEMATIC)
        return True

    def finish_intro(self):
        """演出结束：解锁输入、进 PLAYING，并补上被压住的开局提示。"""
        after, self._intro_after = self._intro_after, None
        if self.machine.current_name in (GameState.INTRO_CINEMATIC, GameState.VIDEO):
            self.machine.change(GameState.PLAYING)
        if after == "tutorial":
            self.open_tutorial_card()
        try:
            self.lan.intro_finished()
        except Exception:
            pass
        pending = getattr(self, "_pending_toast", None)
        self._pending_toast = None
        # 演出收尾的任务提示：冷却回路已锁定，去控制台手动开启
        msg = ((self.config.get("intro_cinematic.json") or {})
               .get("texts", {}) or {}).get("toast", "")
        if msg:
            self.toast(str(msg), 5.5)
            if pending:                      # 开局的批量提示不打断了，丢日志里备查
                self.log.add("SYS", f"开场提示（已并入降级为日志）：{pending[0]}")
        elif pending:
            self.toast(*pending)
        self.log.add("SYS", "入场演出结束 → 进入游戏")

    def replay_intro(self):
        """F9 调试：立刻重播开场演出（联机只影响本机画面）。"""
        if self.machine.current_name not in (GameState.PLAYING,
                                             GameState.INTRO_CINEMATIC):
            return False
        self.log.add("SYS", "F9 重播入场演出")
        if self.machine.current_name == GameState.INTRO_CINEMATIC:
            # 正在演：重置时间轴即可，不重复切状态
            self.machine.states[GameState.INTRO_CINEMATIC].on_enter(None)
            return True
        return self.start_intro()

    def intro_players(self):
        """入场演出要投放几个玩家舱：单人 1 个，联机按房间人数（最多 4 个）。"""
        rows = []
        try:
            if self.lan.in_game:
                rows = self.lan.team_rows(self)
        except Exception:
            rows = []
        if len(rows) <= 1:
            return [{"name": "渡鸦", "color": (150, 230, 120)}]
        out = []
        for r in rows[:4]:
            out.append({"name": r.get("name", "玩家"),
                        "color": tuple(r.get("color") or (150, 230, 120))})
        return out

    def trigger_ending(self, ending_id=None):
        # 熔毁主题曲到这里收尾：结局画面不该还压着一首循环的曲子
        try:
            self.audio.set_special_music("meltdown", False)
        except Exception:
            pass
        # 任务信号：完成反应堆关闭序列（M11）
        self.quests.on_reactor(self.reactor.finished, self._on_quest_progress)
        if ending_id is None:
            ending_id = self.reactor.resolve_ending(self.dialogs.flags)
        endings = {e["id"]: e for e in self.config.get("endings.json").get("endings", [])}
        state = self.machine.states[GameState.ENDING]
        state.open(endings.get(ending_id, {}))
        self.machine.change(GameState.ENDING)

    # ---------------------------------------------------------- 丢弃（背包）
    def drop_spot(self, dist=46.0):
        """玩家脚下 / 身前找一个不卡墙的落点（丢东西不能丢进墙里）。"""
        p = self.player
        base = float(getattr(p, "aim_angle", 0.0))
        for k in range(8):
            ang = base + k * (math.pi / 4.0)
            for j in (1.0, 0.62):
                x = p.x + math.cos(ang) * dist * j
                y = p.y + math.sin(ang) * dist * j
                if not self.scene.blocked(x, y, 8):
                    return x, y
        return p.x, p.y

    def drop_inventory_slot(self, index, amount=None):
        """把背包第 `index` 格的物品丢到地上。返回实际丢掉的数量（0 = 没丢）。

        - `amount=None` 丢整叠。
        - 剧情物品 / 钥匙卡拒绝丢弃（丢了可能卡关，而且这两类是死亡也不掉的）。
        - 联机里**谁丢谁生成**（不再是房主权威）：客机本机造好掉落物，再通告房主
          做镜像转发；分图探索时连通告都不发。
        """
        inv = self.inventory
        if not (0 <= index < len(inv.slots)):
            return 0
        slot = inv.slots[index]
        if slot is None:
            self.audio.play("ui_cancel")
            return 0
        item = slot.item
        if item.category in ("story", "keycard"):
            self.toast(f"{item.name} 是关键物品，不能丢弃")
            self.audio.play("ui_cancel")
            return 0
        n = slot.amount if amount is None else int(amount)
        n = max(1, min(n, slot.amount))

        x, y = self.drop_spot()
        # 先从背包扣掉（直接扣这一格，别走 remove() —— 那个从后往前找，会扣错格子）
        slot.amount -= n
        if slot.amount <= 0:
            inv.slots[index] = None

        # 客机：本机生成（房主只镜像转发），延迟为零、也不怕房主那边拒绝
        if self.lan.is_client_match():
            self.lan.spawn_local_drop(item.id, n, x, y)
            self.particles.emit("debris", x, y)
            self.audio.play("ui_move")
            self.toast(f"丢下 {item.name} x{n}")
            return n

        drop = Drop(item.id, n, x, y, item.color, item.name, item.category)
        self.items.append(drop)
        self.lan.announce_drop(drop)        # 联机房主：立刻让队友看见
        self.particles.emit("debris", x, y)
        self.audio.play("ui_move")
        self.toast(f"丢下 {item.name} x{n}")
        return n

    def pickup(self, item):
        """拾取掉落物。**背包满时拒绝**（返回 False，掉落物留在原地）。

        为什么要看 `add` 的返回值：`Inventory.add` 在放不下的时候只放进去一部分
        （甚至一个都放不进）。以前这里不看返回值，无论放没放进去都把掉落物标记成
        已拾取 —— 玩家会觉得「东西捡了但背包里没有」。
        """
        added = self.inventory.add(item.item_id, item.amount)
        if added <= 0:
            if self._pick_full_t <= 0.0:
                self.toast("背包已满，先丢掉一些东西再捡", 1.8)
                self.audio.play("ui_cancel")
                self._pick_full_t = 1.6
            return False
        item.amount -= added
        if item.amount > 0:
            # 只放进去一部分：剩下的留在地上，别凭空吞掉
            if self._pick_full_t <= 0.0:
                self.toast(f"背包已满，只拾取了 {added} 个{item.name}", 1.8)
                self._pick_full_t = 1.6
            self.audio.play("pickup")
            return True
        item.collected = True
        self.tutorial.notify("pickup")
        self.audio.play("pickup")
        self.particles.emit("debris", item.x, item.y)
        self.toast(f"拾取 {item.name} x{added}")
        return True

    def screen_to_world(self, sp):
        """窗口像素 → 世界坐标。**必须**走摄像机，缩放后还要除以放大系数。"""
        return self.camera.screen_to_world(sp[0], sp[1])

    # ---------------------------------------------------------- 绘制
    def draw(self):
        self.screen.fill((16, 18, 22))
        st = self.machine.current_name
        lan_live = self.lan.in_game
        if st in (GameState.PLAYING, GameState.PAUSED, GameState.INVENTORY,
                  GameState.MAP, GameState.PDA, GameState.DIALOG, GameState.PUZZLE,
                  GameState.TUTORIAL, GameState.MATCH_MENU):
            self.draw_world()
        elif lan_live and st in (GameState.JOURNAL, GameState.SETTINGS):
            # 联机里这两个界面也不暂停世界 → 背后的世界照画
            self.draw_world()
        if st == GameState.PLAYING:
            # 联机时顶部有一排队友卡片，HUD 的反应堆/Boss 条要整体让开
            self.hud.top_inset = 66 if (self.lan.in_game and self.remote_players) else 0
            self.hud.draw_effects(self.screen, self.player)
            self.hud.draw(self.screen, self)
            self.minimap.draw(self.screen)
            if self.lan.in_game:
                self.lan_hud.draw(self.screen, self)   # 顶部状态面板 + 边缘追踪
            self.debug.draw(self.screen, self)
        elif st == GameState.MATCH_MENU:
            self.hud.draw_effects(self.screen, self.player)
            self.hud.draw(self.screen, self)
            self.minimap.draw(self.screen)
            if self.lan.in_game:
                self.lan_hud.draw(self.screen, self)
        elif st in (GameState.INVENTORY, GameState.PDA, GameState.DIALOG,
                    GameState.JOURNAL, GameState.MAP, GameState.SETTINGS):
            # 覆盖式界面：世界已绘制在下方，小地图叠加以便对照（大地图/设置不叠）
            if st not in (GameState.MAP, GameState.SETTINGS):
                self.minimap.draw(self.screen)
            if lan_live and st not in (GameState.MAP, GameState.SETTINGS):
                # 联机：界面不清屏，世界照跑 —— 血量与队友状态得看得见
                self.hud.draw_effects(self.screen, self.player)
                self.lan_hud.draw(self.screen, self)
        self.machine.draw(self.screen)
        if st == GameState.PLAYING:
            self._draw_charge_meter()
        self._draw_chat(st)
        self.debug_console.draw(self.screen, self, self.debug_open)
        self._draw_screen_flash()
        self._draw_lan_alert()
        if st not in (GameState.MELTDOWN_CINEMATIC, GameState.INTRO_CINEMATIC,
                      GameState.CRITICAL_CINEMATIC, GameState.SHUTDOWN_CINEMATIC):
            self._draw_fade()
        self._draw_toast()
        self.log.draw(self.screen, self.sw, self.sh)
        self.touch.draw(self.screen, playing=(st == GameState.PLAYING))
        pygame.display.flip()

    def _draw_chat(self, st):
        """联机聊天浮层：对局中显示，覆盖式界面（背包/机关…）上也照样显示。"""
        if not self.lan.in_game:
            return
        if st != GameState.PLAYING and st not in LAN_LIVE_STATES:
            return
        self.chat_overlay.draw(self.screen, self, self.chat_open)

    def overlay_alpha(self, base):
        """覆盖式界面的底衬透明度。

        联机里世界还在跑，底衬必须压到能看见自己与队友的程度，
        否则玩家会以为「打开界面=安全了」，一关界面已经躺在地上。
        """
        base = int(base)
        return min(base, 132) if self.lan.in_game else base

    def _draw_lan_alert(self):
        """联机覆盖式界面：受击时整屏红框（提示「你在界面里也会挨打」）。"""
        if not self.lan.in_game or self.hurt_flash <= 0.0:
            return
        if self.machine.current_name not in LAN_LIVE_STATES:
            return
        k = min(1.0, self.hurt_flash / 0.9)
        s = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
        col = (206, 48, 42)
        for i, w in enumerate((16, 10, 5)):
            a = int(150 * k * (1.0 - i * 0.3))
            pygame.draw.rect(s, (*col, a), s.get_rect().inflate(-i * 10, -i * 10),
                             w, border_radius=6)
        self.screen.blit(s, (0, 0))

    def _ensure_view(self):
        """离屏视口表面：世界先按 1:1 画在这里，最后整体放大到窗口。

        缩放倍率变了才重建，平时只做 fill。
        """
        size = (self.camera.vw, self.camera.vh)
        if self._view is None or self._view.get_size() != size:
            self._view = pygame.Surface(size).convert()
            self._scaled = pygame.Surface((self.sw, self.sh)).convert()
        return self._view

    def draw_world(self):
        cam = self.camera
        view = self._ensure_view()
        ox, oy = cam.offset()
        # 屏幕震动：只偏移绘制起点，不参与瞄准换算，避免准星跟着抖。
        # 除以 zoom 是为了让「屏幕上的抖动像素数」保持一致（否则放大后震感翻倍）。
        sdx, sdy = self.shaker.offset(self._last_dt)
        ox += sdx / max(1.0, cam.zoom)
        oy += sdy / max(1.0, cam.zoom)

        view.fill((16, 18, 22))
        self.scene.puzzles = self.puzzles.puzzles
        self.scene.draw(view, ox, oy)
        # 防辐射钢门：叠加在观察窗中段，关闭=黄色斜纹，开启=绿色半透明
        self._draw_steel_door(view, ox, oy)
        for item in self.items:
            item.draw(view, ox, oy)
        # 反应堆终端（M12）
        term = self.region_mgr.current.get("reactor_terminal") if self.region_mgr.current else None
        if term:
            self._draw_reactor_terminal(view, term, ox, oy)
        # 冷却液室：泵 / 储液罐（冷却液室专属装饰，不参与碰撞）
        if self.region_mgr.current_id == "cooling_room":
            self._draw_coolant_props(view, ox, oy)
        for n in self.npcs:
            n.draw(view, ox, oy, self.player)
        for e in self.enemies:
            e.draw(view, ox, oy)
        self._draw_mod_overlays(view, ox, oy)
        for p in self.enemy_projectiles:
            p.draw(view, ox, oy)
        for b in self.weapon.bullets:
            b.draw(view, ox, oy)
        self.particles.draw(view, ox, oy)
        # 弹孔 / 枪口焰 / 暴击飘字：跟着同一个震动偏移走
        self.decals.draw(view, ox, oy)
        # 联机队友：画在本地玩家下面，自己永远在最上层
        # 只有在同一张图的队友才画（分图时坐标属于别的地图）
        for rp in self.remote_players:
            if getattr(rp, "visible", True):
                rp.draw(view, ox, oy)
        self.player.draw(view, ox, oy, self.weapon.current_weapon())

        # 《余影》式引导：角色头顶提示（TipSpawnpoint 挂在角色身上，随镜头走）
        if self.tutorial.active and getattr(self, "tutorial_mode", False):
            st = self.tutorial.step
            if st and st.get("mode") == "act" and st.get("hint"):
                # 教学步骤 id → player_tips.json 的 tip id（如 move → tut_move）
                sid = str(st.get("id", ""))
                tip_id = sid if self.player_tip.has(sid) else ("tut_" + sid)
                if not self.player_tip.has(tip_id) or self.player_tip._active_text(tip_id) != st["hint"]:
                    self.player_tip.show_text(tip_id, st["hint"],
                                              key=self._tip_key_for_step(sid),
                                              flicker=sid in ("pickup", "kill", "boss", "exit"),
                                              hide_delay=0)
        self.player_tip.draw(view, (ox, oy), self.player)

        # 视口 → 窗口（最近邻放大，像素风不会被糊掉）
        if cam.zoom > 1.001:
            pygame.transform.scale(view, (self.sw, self.sh), self._scaled)
            self.screen.blit(self._scaled, (0, 0))
        else:
            self.screen.blit(view, (0, 0))

    def _draw_mod_overlays(self, surface, ox, oy):
        """改装件提供的视觉能力：
        - 热成像仪：辐射区内的敌人被高温轮廓高亮（穿雾可见）
        - 辐射透视仪：透过薄墙标出附近的高辐射源（青色虚环）
        """
        w = self.weapon.current_weapon()
        if w is None:
            return
        eff = w.effects()
        from src.ui.fonts import get_font

        if eff.get("thermal_highlight"):
            pulse = 0.5 + 0.5 * math.sin(self.time * 6.0)
            hot_col = (255, int(110 + 90 * pulse), int(50 + 40 * pulse))
            for e in self.enemies:
                if e.dead:
                    continue
                exp = self.radiation.get_exposure(e.x, e.y)
                if exp.get("source_rate", 0.0) <= 0.5:
                    continue
                sx, sy = int(e.x - ox), int(e.y - oy)
                r = int(e.radius + 7 + 2 * pulse)
                pygame.draw.circle(surface, hot_col, (sx, sy), r, 2)
                # 四角温度标记
                for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                    pygame.draw.line(surface, hot_col,
                                     (sx + dx * r, sy + dy * r),
                                     (sx + dx * (r + 6), sy + dy * (r + 6)), 2)
                tag = get_font(11).render("热源", True, hot_col)
                surface.blit(tag, tag.get_rect(center=(sx, sy - r - 14)))

        reveal = float(eff.get("reveal_sources", 0.0) or 0.0)
        if reveal > 0:
            from src.systems.radiation import zone_center
            pcx, pcy = self.player.x, self.player.y
            for src in self.radiation.sources:
                cx, cy = zone_center(src)
                if math.hypot(cx - pcx, cy - pcy) > reveal:
                    continue
                sx, sy = int(cx - ox), int(cy - oy)
                rad = int(src.get("radius", 140) or 140)
                # 虚线圆：穿过墙体也能看见
                for k in range(0, 360, 18):
                    a0 = math.radians(k)
                    a1 = math.radians(k + 10)
                    pygame.draw.line(surface, (110, 245, 210),
                                     (sx + math.cos(a0) * rad, sy + math.sin(a0) * rad),
                                     (sx + math.cos(a1) * rad, sy + math.sin(a1) * rad), 1)
                mark = get_font(11).render("辐射源", True, (120, 250, 215))
                surface.blit(mark, mark.get_rect(center=(sx, sy - rad - 10)))

    def _draw_steel_door(self, surface, ox, oy):
        """防辐射钢门：在观察窗中段画门板。关闭=黄色斜纹，开启=绿色半透明。"""
        sd = getattr(self, "_steel_door", None)
        if not sd:
            return
        ts = int(self.region_mgr.current.get("tile_size", 32) or 32)
        cells = sd["cells"]
        if not cells:
            return
        xs = [c[0] for c in cells]
        ys = [c[1] for c in cells]
        left = min(xs) * ts - ox
        top = min(ys) * ts - oy
        w = (max(xs) - min(xs) + 1) * ts
        h = (max(ys) - min(ys) + 1) * ts
        opened = sd.get("open", False)
        base = (60, 170, 90) if opened else (150, 120, 50)
        line = (120, 240, 150) if opened else (255, 200, 80)
        fill = (40, 120, 60, 90) if opened else (90, 70, 30, 200)
        overlay = pygame.Surface((w, h), pygame.SRCALPHA)
        overlay.fill(fill)
        surface.blit(overlay, (left, top))
        pygame.draw.rect(surface, line, (left, top, w, h), 2)
        # 斜纹：关闭时更密（表示挡住），开启时稀疏（表示可通行）
        gap = 10 if not opened else 20
        for i in range(-h, w, gap):
            pygame.draw.line(surface, line, (left + i, top + h),
                             (left + i + h, top), 1)
        from src.ui.fonts import get_font
        t = get_font(12).render("钢门·" + ("开" if opened else "关"), True, line)
        surface.blit(t, t.get_rect(center=(left + w // 2, top + h // 2)))

    def _draw_reactor_terminal(self, surface, term, ox, oy):
        from src.ui.fonts import get_font
        sx, sy = int(term["x"] - ox), int(term["y"] - oy)
        color = (255, 120, 90) if not self.reactor.finished else (120, 230, 150)
        pygame.draw.rect(surface, (30, 34, 40), (sx - 20, sy - 16, 40, 32))
        pygame.draw.rect(surface, color, (sx - 20, sy - 16, 40, 32), 2)
        pygame.draw.rect(surface, color, (sx - 12, sy - 8, 24, 16), 1)
        f = get_font(13)
        label = "反应堆终端"
        if self.reactor.active:
            label = f"堆芯 {self.reactor.temperature:.0f}°C"
        t = f.render(label, True, color)
        surface.blit(t, t.get_rect(center=(sx, sy - 28)))

    def _draw_coolant_props(self, surface, ox, oy):
        """冷却液室：泵机组与储液罐（按 reactor.pumps 状态实时反映运行/停止）。"""
        from src.ui.fonts import get_font
        rm = self.region_mgr
        cur = rm.current
        if not cur:
            return
        f = get_font(13)
        r = self.reactor
        t = self.time
        ts = int(cur.get("tile_size", 32))

        def _cell(cx, cy):
            return (cx * ts + ts // 2 - ox, cy * ts + ts // 2 - oy)

        for i, (cx, cy) in enumerate(cur.get("coolant_pumps") or []):
            sx, sy = _cell(cx, cy)
            on = r.pumps[i]["on"] if i < len(r.pumps) else False
            col = (120, 240, 150) if on else (110, 118, 128)
            # 机身
            pygame.draw.rect(surface, (32, 40, 48), (sx - 14, sy - 14, 28, 28))
            pygame.draw.rect(surface, col, (sx - 14, sy - 14, 28, 28), 2)
            # 叶轮（运行时旋转）
            spin = t * (7.0 if on else 0.8)
            for k in range(3):
                a = spin + k * 2.0944
                pygame.draw.line(surface, col, (sx, sy),
                                 (sx + math.cos(a) * 9, sy + math.sin(a) * 9), 2)
            lab = f.render(f"泵{i + 1}", True, col)
            surface.blit(lab, lab.get_rect(center=(sx, sy - 24)))

        for i, (cx, cy) in enumerate(cur.get("coolant_tanks") or []):
            sx, sy = _cell(cx, cy)
            pygame.draw.rect(surface, (26, 34, 42), (sx - 12, sy - 16, 24, 32))
            pygame.draw.rect(surface, (110, 170, 200), (sx - 12, sy - 16, 24, 32), 2)
            lvl = max(0.0, min(1.0, r.pump_output() / 100.0))
            fh = int(28 * lvl)
            if fh > 0:
                pygame.draw.rect(surface, (90, 190, 235), (sx - 9, sy + 13 - fh, 18, fh))
            lab = f.render("罐", True, (170, 200, 220))
            surface.blit(lab, lab.get_rect(center=(sx, sy - 26)))

    _NO_TOAST_STATES = None

    def _draw_toast(self):
        if self.toast_timer <= 0:
            return
        # 全屏菜单（设置/大厅/房间/加载/结局）不弹游戏内提示，否则会压在标题上
        if self._NO_TOAST_STATES is None:
            self._NO_TOAST_STATES = {GameState.MENU, GameState.SETTINGS, GameState.LAN,
                                     GameState.ROOM, GameState.LOADING, GameState.ENDING,
                                     GameState.MELTDOWN_CINEMATIC}
        if self.machine.current_name in self._NO_TOAST_STATES:
            return
        from src.ui.fonts import get_font
        font = get_font(18)
        txt = font.render(self.toast_text, True, (255, 240, 180))
        rect = txt.get_rect(center=(self.sw // 2, 90))
        bg = pygame.Surface((rect.width + 24, rect.height + 12), pygame.SRCALPHA)
        bg.fill((10, 14, 18, 200))
        self.screen.blit(bg, (rect.x - 12, rect.y - 6))
        self.screen.blit(txt, rect)

    _just_pressed = False
    interact_prompt = ""
    # 交互范围（多目标重合时用滚轮切换）
    INTERACT_NPC_DIST = 52.0
    INTERACT_PUZZLE_DIST = 70.0
    _interact_sel_key = None    # 滚轮选中的交互目标 key（稳定标识）
    _interact_index = 0         # 当前选中下标（仅用于显示）
    _interact_targets_cache = []
    _bullet_segment_step = 6.0   # 子弹扫掠碰撞采样步长（px），应 ≤ TILE/2


def _hit(ax, ay, bx, by, dist):
    dx = ax - bx
    dy = ay - by
    return dx * dx + dy * dy <= dist * dist


class _FakeHit:
    """给 `_on_hit_enemy` 用的最小子弹替身（远端射击没有真实 Bullet 对象）。"""

    __slots__ = ("x", "y", "damage", "radius", "color")

    def __init__(self, x, y, damage):
        self.x = x
        self.y = y
        self.damage = damage
        self.radius = 3
        self.color = (255, 255, 255)

    def damage_at(self, x=None, y=None):
        """和 Bullet 保持同一接口：远端射击的距离衰减已在调用前算好。"""
        return self.damage

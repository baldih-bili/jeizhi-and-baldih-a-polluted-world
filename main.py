import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.core.game_manager import GameManager


def _selftest():
    """打包自检：验证资源/配置在冻结环境可加载，逐区渲染后退出，并写报告文件。"""
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    from src.core.game_state import GameState
    from src.core.paths import writable_dir, resource_dir, is_frozen
    lines = []
    g = GameManager()
    lines.append(f"frozen={is_frozen()} resource={resource_dir()}")
    lines.append(f"tiles={len(g.assets.surfaces)} sprites={len(g.assets.sprites)} "
                 f"bgm={list(g.audio.bgm_tracks)}")
    g.start_new_game(tutorial=False)
    bad = 0
    for r in g.region_mgr.region_defs:
        g._load_region(r["id"])
        x, y = g.region_mgr.entry_pixel()
        g.player.x, g.player.y = float(x), float(y)
        g.camera.snap(g.player.x, g.player.y)
        if g.scene.blocked(g.player.x, g.player.y, g.player.radius):
            bad += 1
        for _ in range(2):
            g.time += 1 / 60
            g.update_world(1 / 60)
            g.machine.update(1 / 60)
            g.draw()
    lines.append(f"regions={len(g.region_mgr.region_defs)} stuck={bad}")

    # 联机模块：配置是否打进包、协议能否编解码、socket 是否可用
    net = g.config.get("net.json").get("room", {})
    import socket
    from src.net import protocol as _P
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("0.0.0.0", 0))
        s.close()
        sock_ok = True
    except OSError:
        sock_ok = False
    rt = (_P.unpack(_P.frame({"t": _P.PKT_PING, "ts": 1}))[0] or [{}])[0]
    lines.append(f"net={'ok' if net else 'MISSING'} port={net.get('port')} "
                 f"max={net.get('max_players')} sock={sock_ok} proto={rt.get('t')}")

    # 第四阶段：对局同步模块能否在冻结环境里跑（配置 + 编解码 + HUD）
    from src.net import sync as _S
    sc = g.config.get("net.json").get("sync", {})
    sm = _S.snapshot(1, "pipe_entrance",
                     _S.pack_players([("p2", 1.234, 5.678, 0.5, 88, 42, 12, 24, True, True)]),
                     _S.pack_enemies([(1, 10.0, 20.0, 0.3, 55, 1)]))
    back = (_P.unpack(_P.frame(sm))[0] or [{}])[0]
    rows = back.get("ps") or [[]]
    ok_sync = (rows[0][0] == "p2" and rows[0][1] == 1.2
               and back.get("es", [[None]])[0][4] == 55)
    from src.ui.lan_hud import LanHUD as _LH
    from src.entities.remote_player import RemotePlayer as _RP
    lines.append(f"sync={'ok' if ok_sync else 'BAD'} snap={sc.get('snapshot_hz')}Hz "
                 f"in={sc.get('input_hz')}Hz hud={bool(_LH)} rp={bool(_RP)}")

    # 摄像机：缩放与视口（第四阶段重构，打包后同样要生效）
    cam = g.camera
    lines.append(f"camera=zoom{cam.zoom:.1f} vp={cam.vw}x{cam.vh} "
                 f"sx={cam.sx_scale:.2f} clamp={cam.clamp_to_bounds} "
                 f"free={cam.free_ratio:.1f}")

    # 第五阶段：集结区 / 难度 / 机关同步 / 不暂停菜单
    lan = g.lan
    lan.difficulty = "easy"
    n3e = lan.need_count(3)
    lan.difficulty = "normal"
    n3n = lan.need_count(3)
    lan.difficulty = "hard"
    n3h = lan.need_count(3)
    lan.difficulty = lan.default_difficulty
    arena_ok = any(r["id"] == lan.warmup_region for r in g.region_mgr.region_defs)
    menu_ok = GameState.MATCH_MENU in g.machine.states
    pz_ok = hasattr(g, "sync_puzzles_from_net") and hasattr(lan, "puzzle_solved_send")
    lines.append(f"match={'ok' if (arena_ok and menu_ok and pz_ok) else 'BAD'} "
                 f"warm={lan.warmup_region} need(e/n/h)={n3e}/{n3n}/{n3h} "
                 f"menu={menu_ok} pz={pz_ok}")

    # 运行日志：面板 + 环形缓冲（F8 / 设置里的开关）
    g.log.add("SYS", "selftest")
    lines.append(f"log={'ok' if (len(g.log.lines) > 0 and hasattr(g.log, 'draw')) else 'BAD'} "
                 f"lines={len(g.log.lines)} max={g.log.max_lines}")

    # 第六阶段：阵亡处理策略 / 中途加入 / 覆盖式界面不暂停世界
    from src.core.game_manager import LAN_LIVE_STATES as _LLS
    pol_ok = (lan.default_death_policy in lan.death_policies
              and len(lan.death_policies) >= 2
              and hasattr(lan, "cycle_death_policy"))
    mid_ok = bool(lan.allow_mid_join) and hasattr(lan, "midjoin_info")
    live_ok = (GameState.INVENTORY in _LLS and GameState.PUZZLE in _LLS
               and GameState.JOURNAL in _LLS)
    lines.append(f"join={'ok' if (pol_ok and mid_ok and live_ok) else 'BAD'} "
                 f"death={lan.default_death_policy} mid={mid_ok} live={len(_LLS)}")

    # 联机聊天：T 开输入框（不暂停世界）+ 输入法待上屏区
    import pygame as _pg
    chat_ok = (hasattr(lan, "chat_send") and hasattr(g, "open_chat")
               and hasattr(g.chat_input, "preedit"))
    key_ok = bool(g.keys.match(_pg.event.Event(_pg.KEYDOWN, key=_pg.K_t,
                                                 unicode="t", mod=0), "chat"))
    lines.append(f"chat={'ok' if (chat_ok and key_ok) else 'BAD'} "
                 f"max={lan.chat_log.max_chars} ime={chat_ok} key_t={key_ok}")

    # 输入法组字串：IMM 直读通道 + 输入框布局（溢出时能否把组字框保住）
    from src.ui import ime_win as _ime
    _font = g.chat_overlay.font
    _rect = g.chat_overlay._input_rect()
    _ti = g.chat_input
    _probe = type(_ti)(60, placeholder="x")
    _probe.active = True
    _probe.text = "一" * 40
    _probe.preedit = "机关"
    _shown, _pre, _trunc = _probe._layout(_rect, _font)
    ime_ok = (hasattr(_ti, "poll_ime") and _pre == "机关"
              and _shown.endswith("一") and len(_shown) < 40)
    lines.append(f"ime={'ok' if ime_ok else 'BAD'} "
                 f"imm={'on' if _ime.available() else 'off'} "
                 f"scroll={len(_shown)}/{40} preedit={_pre}")

    # 重机枪：弹匣 / 备弹 / 自动 / 移速惩罚
    mg = next((w for w in g.weapon.weapon_states if w.id == "vulcan"), None)
    ok_mg = bool(mg and mg.magazine == 100 and mg.reserve_cap == 300
                 and mg.auto and abs(mg.move_mult - 0.8) < 1e-6
                 and g.assets.has_weapon("vulcan"))
    lines.append(f"vulcan={'ok' if ok_mg else 'BAD'} "
                 f"mag={getattr(mg, 'magazine', 0)} res={getattr(mg, 'reserve_cap', 0)}")

    # 枪械音效：确认新生成的 wav 真的进了包
    gun_sfx = ("fire_laser", "fire_rifle", "fire_mg", "hit_wall", "hit_flesh",
               "crit", "empty")
    have = [n for n in gun_sfx if n in getattr(g.audio, "file_sfx", {})]
    lines.append(f"gun_sfx={len(have)}/{len(gun_sfx)}")

    # 熔毁演出：配置 + 状态注册 + 五个音效是否都进了包
    from src.core.game_state import GameState as _GS
    from src.core.states.meltdown import MeltdownCinematicState as _MC
    mc = g.config.get("meltdown_cinematic.json") or {}
    msfx = list((mc.get("sfx") or {}).values())
    mhave = [n for n in msfx if n in getattr(g.audio, "file_sfx", {})]
    ok_mc = (_GS.MELTDOWN_CINEMATIC in g.machine.states and _MC is not None
             and bool(mc.get("timeline")) and len(mhave) == len(msfx) == 5)
    lines.append(f"meltdown={'ok' if ok_mc else 'BAD'} "
                 f"total={mc.get('total', 0)}s sfx={len(mhave)}/{len(msfx)}")
    # 熔毁主题曲：打包时 assets 少一个 mp3 就会在这里暴露
    theme = g.audio.special_tracks.get("meltdown")
    lines.append(f"theme={'ok' if theme else 'MISSING'} "
                 f"{os.path.basename(theme[0]) if theme else '-'} "
                 f"vol={(theme[1].get('volume') if theme else 0)}")

    # 武器扩充：6 把（霰弹/磁轨/电弧），新机制与新资源都要在包里
    wids = [w.id for w in g.weapon.weapon_states]
    art_ok = all(g.assets.has_weapon(k) for k in ("breaker", "railgun", "arc"))
    snd_ok = all(k in getattr(g.audio, "file_sfx", {})
                 for k in ("fire_shotgun", "fire_rail", "fire_arc"))
    mech = {w.id: (w.pierce, w.bounces, w.chain, w.heat_only)
            for w in g.weapon.weapon_states}
    ok_w = (len(wids) == 10 and art_ok and snd_ok
            and all(k in mech for k in ("frost", "swarm", "verdict", "quake"))
            and mech["breaker"][:3] == (0, 0, 0)
            and mech["railgun"][0] == 2 and not mech["railgun"][3]
            and mech["arc"][1] == 3 and mech["arc"][2] == 2 and mech["arc"][3])
    lines.append(f"weapons={len(wids)} {'ok' if ok_w else 'BAD'} "
                 f"pierce={mech['railgun'][0]} bounce={mech['arc'][1]} "
                 f"chain={mech['arc'][2]} art={art_ok} sfx={snd_ok}")

    # 两把重做的枪：蓄力 / 泵动 / 距离衰减（数值契约写死在自检里，改坏了立刻红）
    ws = {w.id: w for w in g.weapon.weapon_states}
    rg, br = ws.get("railgun"), ws.get("breaker")
    gun2_ok = bool(
        rg and br
        and abs(rg.charge_time - 0.5) < 1e-6 and rg.magazine == 5 and rg.reserve == 20
        and br.magazine == 8 and br.reserve == 32
        and br.pump_time > 0 and br.falloff_far < 1.0 and br.falloff_range > 0)
    lines.append(f"guns2={'ok' if gun2_ok else 'BAD'} "
                 f"rail={rg.magazine}/{rg.reserve} charge={rg.charge_time} "
                 f"plasma={br.magazine}/{br.reserve} pump={br.pump_time} "
                 f"far={br.falloff_far}")

    # 开场演出：状态注册 / 时间轴 / 4 组控制棒 + 2 台 冷却 / 三段音频 / F9 绑定
    icfg = g.config.get("intro_cinematic.json") or {}
    itl = icfg.get("timeline") or {}
    intro_ok = (GameState.INTRO_CINEMATIC in g.machine.states
                and float(icfg.get("total", 0)) >= 8.0
                and all(k in itl for k in ("charge_end", "impact", "core",
                                           "sl_lock", "text_in", "reveal", "ui_in"))
                and len((icfg.get("pl") or {}).get("spots") or []) == 4
                and len((icfg.get("sl") or {}).get("spots") or []) == 2)
    f9_ok = bool(g.keys.match(_pg.event.Event(_pg.KEYDOWN, key=_pg.K_F9,
                                              unicode="", mod=0), "intro_debug"))
    intro_sfx = all(k in getattr(g.audio, "file_sfx", {})
                    for k in ("intro_pl_charge", "intro_pl_fire", "intro_core"))
    lines.append(f"intro={'ok' if (intro_ok and f9_ok and intro_sfx) else 'BAD'} "
                 f"total={icfg.get('total')}s doors={len(itl)} F9={f9_ok} sfx={intro_sfx}")

    # 启动自检 / 资源下载界面（v7.20）：状态注册 + 不可退出 + 轮播截图素材
    from src.core.states.boot import BootState as _BS
    from src.core.paths import assets_dir as _adir
    import os as _os
    _shots = _os.path.join(_adir(), "ui", "screens")
    _nshot = len([n for n in _os.listdir(_shots)
                  if n.endswith(".jpg")]) if _os.path.isdir(_shots) else 0
    boot_ok = (GameState.BOOT in g.machine.states and _BS is not None
               and bool(getattr(_BS, "block_quit", False)) and _nshot >= 3)
    lines.append(f"boot={'ok' if boot_ok else 'BAD'} "
                 f"state={GameState.BOOT in g.machine.states} "
                 f"shots={_nshot} noblock={not getattr(_BS, 'block_quit', False)}")

    # v7.20 背包 / 优化 / 榴弹：30 格 · cost 5 · 伤害项 · 爆炸半径
    _up = g.upgrades
    _keys = [o["key"] for o in _up.options]
    _qk = next((w for w in g.weapon.weapon_states if w.id == "quake"), None)
    qol_ok = (g.inventory.capacity == 30 and _up.cost == 5
              and "damage" in _keys and _qk is not None and _qk.explode_radius > 0)
    lines.append(f"qol={'ok' if qol_ok else 'BAD'} "
                 f"bag={g.inventory.capacity} cost={_up.cost} opts={len(_keys)} "
                 f"quake_r={getattr(_qk, 'explode_radius', 0)}")

    # v7.22 分片并发下载 + aria2 引导（源站按连接限速，只能靠分片并行）
    _va = g.video_assets
    _shards = sum(len(f.get("shards") or []) for f in _va.files)
    _maxp = max((len(f.get("shards") or []) for f in _va.files), default=0)
    _dlc = _va.dl_cfg or {}
    dl_ok = (_va.shard_size >= 1 << 20 and _shards >= 32 and _maxp >= 8
             and _va.max_conns >= 8 and bool(_va.base_v1)
             and bool(_dlc.get("sha256")) and hasattr(g.downloader, "relaunch"))
    lines.append(f"dl={'ok' if dl_ok else 'BAD'} shards={_shards} "
                 f"shard={_va.shard_size >> 20}MB conns={_va.max_conns} "
                 f"aria2={_dlc.get('name', '-')} "
                 f"relaunch={hasattr(g.downloader, 'relaunch')}")

    # 危机阶段：300 起 / 温度无上限 / 320 秒紧急关机 / 120 秒临界逃生
    r = g.reactor
    r.reset()
    phase_ok = (abs(r.temperature - 300.0) < 1e-6
                and r.rise_floor > 0.0 and r.net_rate() > 0.0
                and abs(r.emergency_total - 320.0) < 1e-6
                and abs(r.critical_total - 120.0) < 1e-6
                and GameState.CRITICAL_CINEMATIC in g.machine.states)
    r.start()                    # reset() 会关掉 active，测无上限前要先启动
    r.temperature = 30000.0
    r.pls = [1.0] * r.pl_count
    r.update(1 / 60, g)
    nocap_ok = r.temperature > 30000.0
    lines.append(f"phases={'ok' if (phase_ok and nocap_ok) else 'BAD'} "
                 f"t0=300 rise={r.rise_floor}/s cooldown={r.emergency_total:.0f}s "
                 f"critical={r.critical_total:.0f}s nocap={nocap_ok}")

    # 关机演出：护盾归零自动引爆 → 温度达标自动关机（两侧绿激光 → 5 秒后小爆炸）
    scfg = g.config.get("shutdown_cinematic.json") or {}
    stl = scfg.get("timeline", {}) or {}
    ssfx = scfg.get("sfx", {}) or {}
    shut_ok = (GameState.SHUTDOWN_CINEMATIC in g.machine.states
               and abs(float(stl.get("burst", 0)) - float(stl.get("fire", 0)) - 5.0) < 1e-6
               and abs(float(stl.get("fire", 0)) - float(stl.get("charge_end", 0))) < 1e-6
               and all(k in getattr(g.audio, "file_sfx", {})
                       for k in ("intro_pl_charge", "intro_pl_fire", "shutdown_burst")))
    r.reset()
    r.start()                    # reset() 会关掉 active
    r.temperature = 7800.0
    r.shield = 0.2
    for _ in range(240):
        r.update(1 / 60, g)
        if r.phase != "normal":
            break
    manual_ok = r.phase == "emergency" and not r.pl_destroyed   # 不自动引爆
    r.em_base_chance = 1.0
    okd, _msg = r.try_emergency_shutdown()
    detonate_ok = okd and r.phase == "blast" and r.pl_destroyed and r.net_rate() < 0
    auto_ok = (manual_ok and detonate_ok
               and not hasattr(r, "STAGES") and not hasattr(r, "shutdown_armed"))
    lines.append(f"shutdown={'ok' if (shut_ok and auto_ok) else 'BAD'} "
                 f"total={scfg.get('total')}s fire={stl.get('fire')} "
                 f"burst={stl.get('burst')} manualDetonate={auto_ok} stagesRemoved=True")
    lines.append("OK")
    report = "\n".join(lines)
    print(report)
    try:
        with open(os.path.join(writable_dir(), "selftest_report.txt"), "w",
                  encoding="utf-8") as f:
            f.write(report)
    except OSError:
        pass
    return 0


def main():
    if os.environ.get("WURAN_SELFTEST") or os.environ.get("RBMK_SELFTEST"):
        sys.exit(_selftest())
    game = GameManager()
    # 启动第一屏：全屏资源检查（必要时下载）→ 提示 → 主菜单
    game.start_boot()
    game.run()


if __name__ == "__main__":
    main()

"""音频管理（程序化合成 + 程序化生成 WAV 文件）。

三层结构：
  1) 盖格计数滴答 —— **概率随机触发**（拒绝僵硬固定计时器）：
        tick_rate = max_tick_rate * (radiation / reference)
        每帧以 p = tick_rate * dt 的概率随机播放一个咔哒声。
     按有效辐射值切换**不同频段**音色；靠近放射源叠加**高频警报音**。
  2) BGM —— 按区域氛围切换（安全区 Pad / 辐射区脉冲 / Boss 工业电子），带淡出淡入。
     文件位于 assets/audio/bgm/，由 tools/generate_audio.py 程序化生成。
  3) 环境音 —— 可多层循环叠加（机器轰鸣 / 风声 / 辐射嗡鸣）+ 随机一次性音效
     （滴水 / 电流 / 低吼 / 爬行）。文件位于 assets/audio/sfx/。

音量总线在 data/balance.json 的 audio 块；各轨配置在 data/audio.json。
无音频设备时全部静音降级（enabled=False），不影响游戏运行。
"""

import array
import math
import os
import random

import pygame

from src.core.paths import resource_dir

BASE = resource_dir()

# ------------------------------------------------------------- 合成器（内存）
def _click(rate, freq, dur_ms, vol, noise_ratio=0.6, seed=0):
    """短促咔哒：白噪声脉冲 + 方波，快起快落包络。"""
    n = max(1, int(rate * dur_ms / 1000.0))
    rng = random.Random(seed)
    buf = array.array("h")
    for i in range(n):
        t = i / rate
        env = (1.0 - i / n) ** 2.4
        sq = 1.0 if math.sin(math.tau * freq * t) >= 0 else -1.0
        nz = rng.uniform(-1.0, 1.0)
        s = (1.0 - noise_ratio) * sq + noise_ratio * nz
        buf.append(int(32767 * vol * env * max(-1.0, min(1.0, s))))
    return pygame.mixer.Sound(buffer=buf.tobytes())


def _tone(rate, freq, dur_ms, vol, sweep=None):
    """带平滑包的乐音；sweep=[f0,f1] 时做频率扫描。"""
    n = max(1, int(rate * dur_ms / 1000.0))
    buf = array.array("h")
    phase = 0.0
    for i in range(n):
        k = i / n
        f = freq if not sweep else sweep[0] + (sweep[1] - sweep[0]) * k
        phase += math.tau * f / rate
        env = math.sin(math.pi * k) ** 1.5
        buf.append(int(32767 * vol * env * math.sin(phase)))
    return pygame.mixer.Sound(buffer=buf.tobytes())


def _alarm(rate, freq, beeps, beep_ms, gap_ms, vol):
    """循环警报：一串高频短鸣。"""
    period = beep_ms + gap_ms
    total_ms = beeps * period
    n = max(1, int(rate * total_ms / 1000.0))
    buf = array.array("h")
    phase = 0.0
    for i in range(n):
        t_ms = i / rate * 1000.0
        phase_in = t_ms % period
        if phase_in < beep_ms:
            env = math.sin(math.pi * (phase_in / beep_ms))
            phase += math.tau * freq / rate
            v = vol * env * math.sin(phase)
        else:
            v = 0.0
        buf.append(int(32767 * max(-1.0, min(1.0, v))))
    return pygame.mixer.Sound(buffer=buf.tobytes())


def _hum(rate, freq, dur_ms, vol):
    n = max(1, int(rate * dur_ms / 1000.0))
    buf = array.array("h")
    for i in range(n):
        t = i / rate
        v = math.sin(math.tau * freq * t) * 0.6 + math.sin(math.tau * freq * 2 * t) * 0.4
        buf.append(int(32767 * vol * v))
    return pygame.mixer.Sound(buffer=buf.tobytes())


class AudioManager:
    """音频总控：概率滴答 + 区域 BGM + 环境音层 + 随机环境音效 + 一次性音效。"""

    N_AMBIENT = 4          # 环境音循环层上限（专用声道）
    N_CHANNELS = 24

    def __init__(self, config):
        self.config = config
        self.enabled = False
        self.rate = 22050
        self.band_sounds = []
        self.hum_sound = None
        self.alarm_sound = None
        self.sfx = {}                # 程序化一次性音效
        self.file_sfx = {}           # 文件一次性音效 name -> Sound
        self.bgm_tracks = {}         # mood -> (path, Sound 备用)
        self.ambient_tracks = {}     # key -> (path, Sound, volume)
        self.mood_map = {}
        self.ambient_map = {}
        self.boss_mood = "boss"

        self.hum_playing = False
        self.alarm_playing = False
        self.overheat_playing = False
        self.shield_alarm_playing = False
        self.meltdown_alarm_playing = False
        self._since_tick = 0.0
        self._pending = False
        self._cfg = {}
        self.bus = {"master": 1.0, "bgm": 1.0, "sfx": 1.0, "ambient": 1.0}

        # BGM 状态
        self.current_mood = None
        self._pending_mood = None
        self._bgm_timer = 0.0
        self._music_ok = False
        # 剧情专用曲（熔毁主题）：非空时压过区域 BGM，区域切换抢不走
        self._special = None
        self.special_tracks = {}     # key -> (path, cfg)
        # 环境音循环
        self.ambient_active = []     # [key]
        # 环境一次性音效调度
        self._oneshot_timer = 0.0
        self.oneshot_cfg = {}

        self.reload_config(config)
        self._build()

    # -------------------------------------------------- 配置
    def reload_config(self, config):
        self.config = config
        self._cfg = config.get("audio.json") or {}
        bal = config.get("balance.json") or {}
        for k, v in (bal.get("audio", {}) or {}).items():
            if isinstance(v, (int, float)):      # 跳过 _comment 等非数值项
                self.bus[k] = float(v)
        self.oneshot_cfg = bal.get("ambient_oneshots", {}) or {}
        self._reset_oneshot_timer()

    @property
    def hum_threshold(self):
        return self._cfg.get("hum", {}).get("contamination_threshold", 1500)

    def _vol(self, bus_name, base=1.0):
        return max(0.0, min(1.0, self.bus.get("master", 1.0)
                            * self.bus.get(bus_name, 1.0) * base))

    # -------------------------------------------------- 构建
    def _build(self):
        try:
            if pygame.mixer.get_init() is None:
                pygame.mixer.init(self.rate, -16, 1, 512)
            init = pygame.mixer.get_init()
            if init:
                self.rate = init[0]
            pygame.mixer.set_num_channels(self.N_CHANNELS)
            self.ch_hum = pygame.mixer.Channel(0)
            self.ch_alarm = pygame.mixer.Channel(1)
            self.ch_amb = [pygame.mixer.Channel(2 + i) for i in range(self.N_AMBIENT)]
            self.ch_overheat = pygame.mixer.Channel(2 + self.N_AMBIENT)
            self.ch_shield = pygame.mixer.Channel(3 + self.N_AMBIENT)
            self.ch_meltdown = pygame.mixer.Channel(4 + self.N_AMBIENT)

            g = self._cfg.get("geiger", {})
            self.band_sounds = []
            for i, b in enumerate(g.get("bands", [])):
                s = _click(self.rate, b.get("freq", 2000), b.get("dur_ms", 8),
                           b.get("vol", 0.6), g.get("noise_ratio", 0.6), seed=i * 7 + 3)
                self.band_sounds.append((b.get("max", 2000), s))
            h = self._cfg.get("hum", {})
            if h.get("enabled", True):
                self.hum_sound = _hum(self.rate, h.get("freq", 88),
                                      h.get("duration_ms", 1000), h.get("volume", 0.12))
            a = self._cfg.get("alarm", {})
            if a.get("enabled", True):
                self.alarm_sound = _alarm(self.rate, a.get("freq", 3150),
                                          a.get("beeps", 6), a.get("beep_ms", 70),
                                          a.get("gap_ms", 90), a.get("volume", 0.2))
            self.sfx = {}
            for name, d in (self._cfg.get("sfx") or {}).items():
                if not isinstance(d, dict):
                    continue
                self.sfx[name] = _tone(self.rate, d.get("freq", 900),
                                       d.get("dur_ms", 120), d.get("vol", 0.3),
                                       d.get("sweep"))
            self._load_files()
            self.enabled = True
        except Exception as e:  # 无音频设备等
            print(f"[Audio] 音频初始化失败，静音运行: {e}")
            self.enabled = False

    def _load_files(self):
        """加载 BGM 与环境音/音效文件（缺失则静默跳过）。"""
        bgm = self._cfg.get("bgm", {})
        self.bgm_tracks = {}
        self.mood_map = bgm.get("mood_by_radiation", {}) or {}
        self.boss_mood = bgm.get("boss_mood", "boss")
        base = os.path.join(BASE, bgm.get("base_dir", "assets/audio/bgm"))
        for mood, fn in (bgm.get("tracks", {}) or {}).items():
            p = os.path.join(base, fn)
            if os.path.exists(p):
                self.bgm_tracks[mood] = p

        # 剧情专用曲（熔毁主题曲）：和 BGM 同目录，缺文件就静默跳过
        self.special_tracks = {}
        for key, d in (bgm.get("special", {}) or {}).items():
            if not isinstance(d, dict):
                continue
            p = os.path.join(base, d.get("file", ""))
            if os.path.exists(p):
                self.special_tracks[key] = (p, d)
            else:
                print(f"[Audio] 专用曲缺失，跳过：{p}")

        amb = self._cfg.get("ambient", {})
        self.ambient_tracks = {}
        self.ambient_map = amb.get("mood_by_radiation", {}) or {}
        abase = os.path.join(BASE, amb.get("base_dir", "assets/audio/sfx"))
        for key, d in (amb.get("tracks", {}) or {}).items():
            if not isinstance(d, dict):
                continue
            p = os.path.join(abase, d.get("file", ""))
            if os.path.exists(p):
                self.ambient_tracks[key] = (pygame.mixer.Sound(p), d.get("volume", 0.6))

        sfc = self._cfg.get("sfx_files", {})
        self.file_sfx = {}
        sbase = os.path.join(BASE, sfc.get("base_dir", "assets/audio/sfx"))
        for name, d in (sfc.get("files", {}) or {}).items():
            if not isinstance(d, dict):
                continue
            p = os.path.join(sbase, d.get("file", ""))
            if os.path.exists(p):
                s = pygame.mixer.Sound(p)
                s.set_volume(self._vol("sfx", d.get("volume", 0.5)))
                self.file_sfx[name] = s

    # -------------------------------------------------- 每帧更新
    def update(self, dt, contamination=0.0, exposure=None):
        """概率随机滴答 + BGM 切换调度。"""
        if not self.enabled:
            return
        self._update_bgm(dt)

        g = self._cfg.get("geiger", {})
        if not g.get("enabled", True):
            return
        ref = max(1.0, g.get("reference", 2000.0))
        max_rate = g.get("max_tick_rate", 22.0)
        instant_gain = g.get("instant_rate_gain", 0.0)

        eff = max(0.0, contamination)
        if exposure is not None and instant_gain > 0:
            eff = max(eff, exposure.get("source_rate", 0.0) * instant_gain)
        eff = min(eff, ref)

        tick_rate = max_rate * (eff / ref)
        self._since_tick += dt
        if tick_rate > 0.0:
            p = min(1.0, tick_rate * dt)
            if random.random() < p:
                self._pending = True
        if self._pending and self._since_tick >= g.get("min_interval", 0.028):
            self._play_tick(eff)
            self._since_tick = 0.0
            self._pending = False

        alarm_cfg = self._cfg.get("alarm", {})
        if exposure is not None and alarm_cfg.get("enabled", True):
            near = exposure.get("source_rate", 0.0) >= alarm_cfg.get("source_rate_threshold", 40.0)
            self.set_alarm(near)

    def _play_tick(self, eff):
        chosen = None
        for mx, s in self.band_sounds:
            if eff <= mx:
                chosen = s
                break
        if chosen is None and self.band_sounds:
            chosen = self.band_sounds[-1][1]
        if chosen is not None:
            chosen.play()

    # -------------------------------------------------- BGM
    def set_mood(self, mood):
        """切换 BGM（带淡出淡入）。mood 为 'safe' / 'radiation' / 'boss'。"""
        if not self.enabled or mood == self.current_mood or mood == self._pending_mood:
            return
        if self._special is not None:
            return                     # 剧情专用曲在放：区域 BGM 让位
        if mood not in self.bgm_tracks:
            return
        bgm = self._cfg.get("bgm", {})
        if not bgm.get("enabled", True):
            return
        fade = max(0, int(bgm.get("fade_ms", 1500)))
        try:
            if self.current_mood is None and not pygame.mixer.music.get_busy():
                self._start_music(mood)
            else:
                pygame.mixer.music.fadeout(fade)
                self._pending_mood = mood
                self._bgm_timer = fade / 1000.0
        except pygame.error as e:
            print(f"[Audio] BGM 切换失败: {e}")

    def mood_for_region(self, radiation_level, boss_active=False):
        if boss_active:
            return self.boss_mood
        return self.mood_map.get(radiation_level, "radiation")

    def _start_music(self, mood):
        path = self.bgm_tracks.get(mood)
        if not path:
            return
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self._vol("bgm"))
            pygame.mixer.music.play(-1)
            self.current_mood = mood
            self._pending_mood = None
            self._music_ok = True
        except pygame.error as e:
            print(f"[Audio] BGM 播放失败 {path}: {e}")
            self._music_ok = False

    def _update_bgm(self, dt):
        if self._pending_mood is None:
            return
        if self._special is not None:      # 被剧情曲接管：丢掉排队的区域 BGM
            self._pending_mood = None
            return
        self._bgm_timer -= dt
        if self._bgm_timer <= 0:
            mood = self._pending_mood
            self._pending_mood = None
            self._start_music(mood)

    def stop_music(self, fade_ms=600):
        if not self.enabled:
            return
        try:
            pygame.mixer.music.fadeout(max(0, int(fade_ms)))
        except pygame.error:
            pass
        self.current_mood = None
        self._pending_mood = None
        self._special = None          # 显式停乐：剧情曲也一起停

    # -------------------------------------------------- 剧情专用曲（熔毁）
    def set_special_music(self, key, active):
        """开/关某段剧情专用曲。**每帧调用都安全**（状态没变就什么都不做）。

        熔毁阶段（护盾归零后的倒计时 + 熔毁演出）用它压过区域 BGM：
        区域切换、Boss 出场都不会把它抢走，直到 `set_special_music(key, False)`。
        """
        if not self.enabled:
            return
        entry = self.special_tracks.get(key)
        if entry is None:
            return
        path, cfg = entry
        if active:
            if self._special == key:
                return
            self._special = key
            self.current_mood = None
            self._pending_mood = None          # 取消排队中的区域 BGM
            vol = self._vol("bgm") * float(cfg.get("volume", 0.6))
            loops = -1 if cfg.get("loop", True) else 0
            try:
                pygame.mixer.music.load(path)
                pygame.mixer.music.set_volume(max(0.0, min(1.0, vol)))
                pygame.mixer.music.play(loops, 0.0, int(cfg.get("fade_in_ms", 800)))
                self._music_ok = True
            except pygame.error as e:
                print(f"[Audio] 专用曲播放失败 {path}: {e}")
                self._special = None
        else:
            if self._special != key:
                return
            self._special = None
            try:
                pygame.mixer.music.fadeout(int(cfg.get("fade_out_ms", 2000)))
            except pygame.error:
                pass

    def special_playing(self):
        return self._special

    def set_music_volume(self, v):
        """实时调整 BGM 音量（0~1 相对总线）。"""
        self.bus["bgm"] = max(0.0, min(1.0, v))
        if self.enabled and pygame.mixer.music.get_busy():
            pygame.mixer.music.set_volume(self._vol("bgm"))

    # -------------------------------------------------- 环境音层
    def set_ambient(self, keys):
        """设置当前环境音层（可多层）。key 来自 audio.json ambient.tracks。"""
        if not self.enabled:
            return
        keys = [k for k in (keys or []) if k in self.ambient_tracks][:self.N_AMBIENT]
        if keys == self.ambient_active:
            return
        for i, ch in enumerate(self.ch_amb):
            if i < len(keys):
                sound, vol = self.ambient_tracks[keys[i]]
                sound.set_volume(self._vol("ambient", vol))
                ch.play(sound, loops=-1)
            else:
                ch.stop()
        self.ambient_active = keys

    def ambient_for_level(self, radiation_level):
        return self.ambient_map.get(radiation_level, [])

    # -------------------------------------------------- 环境一次性音效
    def _reset_oneshot_timer(self):
        lo = self.oneshot_cfg.get("min_interval", 4.0)
        hi = self.oneshot_cfg.get("max_interval", 11.0)
        self._oneshot_timer = random.uniform(lo, max(lo, hi))

    def tick_ambient_oneshots(self, dt, radiation_level="low"):
        """随机触发环境音（滴水/电流/低吼/爬行）。"""
        if not self.enabled or not self.oneshot_cfg.get("enabled", True):
            return
        self._oneshot_timer -= dt
        if self._oneshot_timer > 0:
            return
        self._reset_oneshot_timer()
        key = "safe_weights" if radiation_level == "safe" else "weights"
        w = self.oneshot_cfg.get(key) or self.oneshot_cfg.get("weights") or {}
        names = [k for k, v in w.items() if v > 0]
        if not names:
            return
        weights = [w[k] for k in names]
        name = random.choices(names, weights=weights, k=1)[0]
        if name in self.file_sfx:
            self.file_sfx[name].play()

    # -------------------------------------------------- 循环音
    def set_alarm(self, active):
        if not self.enabled or self.alarm_sound is None:
            return
        if active and not self.alarm_playing:
            self.alarm_sound.set_volume(self._vol("sfx", 1.0))
            self.ch_alarm.play(self.alarm_sound, loops=-1)
            self.alarm_playing = True
        elif not active and self.alarm_playing:
            self.ch_alarm.stop()
            self.alarm_playing = False

    def set_hum(self, active):
        if not self.enabled or self.hum_sound is None:
            return
        if active and not self.hum_playing:
            self.hum_sound.set_volume(self._vol("sfx", 1.0))
            self.ch_hum.play(self.hum_sound, loops=-1)
            self.hum_playing = True
        elif not active and self.hum_playing:
            self.ch_hum.stop()
            self.hum_playing = False

    def set_overheat(self, active):
        """反应堆过热循环警报（温度超过阈值时循环播放 overheat 音效）。"""
        self._loop_file("overheat", active, "overheat_playing",
                        "ch_overheat", "shield_alarm_playing", "ch_shield",
                        "meltdown_alarm_playing", "ch_meltdown")

    def set_shield_alarm(self, active):
        """护盾掉落循环警报（堆芯 >7000°C 护盾开始掉落时）。"""
        self._loop_file("shield_alarm", active, "shield_alarm_playing",
                        "ch_shield", "overheat_playing", "ch_overheat",
                        "meltdown_alarm_playing", "ch_meltdown")

    def set_meltdown_alarm(self, active):
        """熔毁循环警报（进入熔毁倒计时后，最高优先级）。"""
        self._loop_file("meltdown_alarm", active, "meltdown_alarm_playing",
                        "ch_meltdown", "overheat_playing", "ch_overheat",
                        "shield_alarm_playing", "ch_shield")

    def _loop_file(self, name, active, flag, ch_attr, lo_flag, lo_ch, hi_flag, hi_ch):
        """循环文件音效通用开关：启动自身时停掉低优先级循环，高优先级在播时自身静默。"""
        if not self.enabled:
            return
        s = getattr(self, "file_sfx", {}).get(name)
        if s is None:
            return
        playing = getattr(self, flag)
        ch = getattr(self, ch_attr)
        if active and not playing:
            # 低优先级循环让位（同刻只循环一个警报）
            if getattr(self, lo_flag):
                getattr(self, lo_ch).stop()
                setattr(self, lo_flag, False)
            s.set_volume(self._vol("sfx", 1.0))
            ch.play(s, loops=-1)
            setattr(self, flag, True)
        elif not active and playing:
            ch.stop()
            setattr(self, flag, False)

    # -------------------------------------------------- 一次性音效
    def play(self, name, pan=0.0):
        """播放一次性音效。

        pan：-1 全左、0 居中、+1 全右（按声源在屏幕上的位置算），
        用于「怪物在左边惨叫，左耳机更响」。不传则和以前完全一样。
        """
        if not self.enabled:
            return
        s = self.sfx.get(name)
        if s is not None:
            vol = self._vol("sfx")
        else:
            s = self.file_sfx.get(name)
            if s is None:
                return
            # 文件音效在加载时已写入 master×sfx×file 的合成音量，这里沿用
            vol = float(s.get_volume())
        try:
            ch = s.play()
        except Exception:
            return
        if ch is None:
            return
        try:
            if pan:
                p = max(-1.0, min(1.0, float(pan)))
                ch.set_volume(vol * min(1.0, 1.0 - p), vol * min(1.0, 1.0 + p))
            else:
                ch.set_volume(vol)
        except TypeError:
            # 个别 pygame 版本只接受单值音量，退化为居中播放
            ch.set_volume(vol)

    def stop_all(self, keep_special=False):
        """停掉所有循环声与 BGM。

        `keep_special=True`：保留剧情专用曲（熔毁演出用它 —— 过场开始时要静掉
        警报/环境层，但主题曲应该一路连下去，不该在演出开头「断一下再重来」）。
        """
        if not self.enabled:
            return
        self.set_alarm(False)
        self.set_overheat(False)
        self.set_shield_alarm(False)
        self.set_meltdown_alarm(False)
        self.set_hum(False)
        for ch in self.ch_amb:
            ch.stop()
        self.ambient_active = []
        if not (keep_special and self._special is not None):
            self.stop_music(300)

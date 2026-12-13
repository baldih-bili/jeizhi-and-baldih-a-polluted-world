"""程序化音频生成器（numpy + 标准库 wave）。

生成：
  BGM（循环，assets/audio/bgm/）
    - bgm_safe.wav        安全区：低沉缓慢忧郁的合成器 Pad，孤寂感
    - bgm_radiation.wav   辐射区：紧张诡异低频脉冲 + 工业噪音
    - bgm_boss.wav        Boss 战：快节奏工业电子（140 BPM）
  环境音（循环，assets/audio/sfx/）
    - amb_machine.wav     远处机器轰鸣
    - amb_wind.wav        风声
    - amb_rad_hum.wav     辐射嗡鸣
  一次性音效（assets/audio/sfx/）
    - drip.wav            金属滴水
    - electric_buzz.wav   应急灯电流声
    - growl.wav           变异生物低吼
    - crawl.wav           爬行声

全部为程序化合成（不依赖任何外部素材/许可），22050Hz / 16bit / 单声道。
用法：python tools/generate_audio.py
"""

import os
import sys
import wave

import numpy as np

SR = 22050
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BGM_DIR = os.path.join(BASE, "assets", "audio", "bgm")
SFX_DIR = os.path.join(BASE, "assets", "audio", "sfx")

rng = np.random.default_rng(20261009)


# ------------------------------------------------------------------ 基元
def t_axis(dur):
    return np.arange(int(dur * SR), dtype=np.float64) / SR


def sine(freq, dur, phase=0.0):
    return np.sin(2 * np.pi * freq * t_axis(dur) + phase)


def saw(freq, dur, phase=0.0):
    t = t_axis(dur)
    return 2.0 * ((t * freq + phase / (2 * np.pi)) % 1.0) - 1.0


def square(freq, dur, duty=0.5, phase=0.0):
    t = t_axis(dur)
    return np.where(((t * freq + phase / (2 * np.pi)) % 1.0) < duty, 1.0, -1.0)


def white(dur):
    return rng.uniform(-1.0, 1.0, int(dur * SR))


def env_exp(n, decay, attack=0.002):
    """快起 + 指数衰减包络。"""
    a = max(1, int(attack * SR))
    e = np.ones(n)
    e[:a] = np.linspace(0.0, 1.0, a)
    k = np.linspace(0.0, 1.0, n)
    return e * np.exp(-k / max(1e-6, decay)) * (1.0 - k ** 8)


def env_smooth(n, attack_frac=0.2, release_frac=0.4):
    """平滑起落包络（用于 pad / 一次性音）。"""
    a = max(1, int(n * attack_frac))
    r = max(1, int(n * release_frac))
    e = np.ones(n)
    e[:a] = np.sin(np.linspace(0, np.pi / 2, a)) ** 2
    e[-r:] = np.cos(np.linspace(0, np.pi / 2, r)) ** 2
    return e


def lowpass(x, cutoff, taps=257):
    """指数衰减 FIR 近似一阶低通（快、够用）。"""
    alpha = np.exp(-2 * np.pi * cutoff / SR)
    k = np.arange(taps)
    h = (1 - alpha) * alpha ** k
    h /= h.sum()
    return np.convolve(x, h, mode="same")


def highpass(x, cutoff, taps=257):
    return x - lowpass(x, cutoff, taps)


def bandpass(x, lo, hi):
    return highpass(lowpass(x, hi), lo)


def delay_mix(x, delays_ms, gains):
    """多抽头延迟（廉价混响/空间感）。"""
    out = x.copy()
    for d, g in zip(delays_ms, gains):
        s = int(d * SR / 1000.0)
        if s <= 0 or s >= len(x):
            continue
        out[s:] += x[:-s] * g
    return out


def ramp(x, target, seconds=0.05):
    n = min(len(x), int(seconds * SR))
    if n <= 0:
        return x
    x = x.copy()
    x[:n] *= np.linspace(0, 1, n)
    x[-n:] *= np.linspace(1, 0, n)
    return x


def make_loop(x, xfade=0.8):
    """把尾部交叉淡入头部，得到无缝循环。"""
    n = int(xfade * SR)
    if n * 2 >= len(x):
        return x
    head = x[:n].copy()
    tail = x[-n:].copy()
    f = np.linspace(0.0, 1.0, n)
    x = x[:-n].copy()
    x[:n] = tail * (1 - f) + head * f
    return x


def normalize(x, peak=0.9):
    m = float(np.max(np.abs(x)))
    if m < 1e-9:
        return x
    return x * (peak / m)


def save_wav(path, x, loop_fade=0.0):
    if loop_fade > 0:
        x = make_loop(x, loop_fade)
    x = normalize(x, 0.92)
    data = np.clip(x, -1.0, 1.0)
    pcm = (data * 32767.0).astype(np.int16)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(pcm.tobytes())
    print(f"  {os.path.basename(path):22s} {len(pcm)/SR:5.1f}s  {len(pcm)*2/1024:7.0f} KB")


def mix_into(buf, x, at_sec):
    s = int(at_sec * SR)
    if s < 0:
        return
    n = min(len(x), len(buf) - s)
    if n > 0:
        buf[s:s + n] += x[:n]


# ------------------------------------------------------------------ BGM
def bgm_safe(dur=24.0):
    """安全区：A 小调 Pad，缓慢、忧郁、孤寂。"""
    buf = np.zeros(int(dur * SR))
    # A minor 9 和弦（A2 C3 E3 G3 B3）+ 低八度
    notes = [(55.0, 0.42), (82.41, 0.34), (110.0, 0.38), (130.81, 0.30),
             (164.81, 0.26), (196.0, 0.22), (246.94, 0.18)]
    for i, (f, amp) in enumerate(notes):
        for det in (-0.0016, 0.0016):          # 双振荡器轻微失谐 → 厚实
            v = sine(f * (1 + det), dur) * (amp / 2)
            # 极慢呼吸（周期可整除总时长 → 循环无缝）
            lfo_rate = 1.0 / dur * (2 + i)
            lfo = 0.55 + 0.45 * np.sin(2 * np.pi * lfo_rate * t_axis(dur) + i)
            buf += v * lfo
    buf = lowpass(buf, 900)
    # 空气感：极低音量的滤波噪声
    air = lowpass(white(dur), 500) * 0.05
    buf += air
    # 空间感
    buf = delay_mix(buf, [260, 520, 780], [0.30, 0.18, 0.09])
    return ramp(buf, 1.0, 0.02)


def bgm_radiation(dur=18.0):
    """辐射区：紧张、诡异，低频脉冲 + 工业噪音。"""
    buf = np.zeros(int(dur * SR))
    # 1) 低频脉冲（0.8s 一次）
    period = 0.8
    t = 0.0
    while t < dur:
        n = int(0.55 * SR)
        k = np.linspace(0, 1, n)
        p = np.sin(2 * np.pi * (46 + 26 * np.exp(-k * 9)) * (np.arange(n) / SR))
        p *= np.exp(-k * 3.2) * np.minimum(1.0, k * 60)
        mix_into(buf, p * 0.55, t)
        t += period
    # 2) 非谐金属嗡鸣
    for f, a in [(173.0, 0.10), (261.0, 0.07), (419.0, 0.05), (587.0, 0.035)]:
        lfo = 0.6 + 0.4 * np.sin(2 * np.pi * (1.0 / dur) * t_axis(dur) + f)
        buf += sine(f, dur) * a * lfo
    # 3) 工业噪声（带通扫频）
    ind = bandpass(white(dur), 120, 1400) * 0.16
    wob = 0.4 + 0.6 * np.abs(np.sin(2 * np.pi * (3.0 / dur) * t_axis(dur)))
    buf += ind * wob
    # 4) 每隔 4.5s 一声高频"吱呀"
    t = 2.0
    while t < dur - 1.0:
        n = int(0.45 * SR)
        k = np.linspace(0, 1, n)
        f = 900 + 700 * k
        cr = np.sin(2 * np.pi * np.cumsum(f) / SR)
        cr *= np.exp(-k * 5.5) * np.minimum(1.0, k * 40)
        mix_into(buf, cr * 0.20, t)
        t += 4.5
    buf = lowpass(buf, 4200)
    return ramp(buf, 1.0, 0.02)


def bgm_boss(dur=16.0, bpm=140.0):
    """Boss 战：快节奏工业电子（四四拍）。"""
    beat = 60.0 / bpm
    buf = np.zeros(int(dur * SR))
    n_beats = int(dur / beat)
    for b in range(n_beats):
        t = b * beat
        bar_pos = b % 4
        # 底鼓：1、3 拍正拍 + 8 分反拍
        for off, gain in ((0.0, 1.0), (0.5 * beat, 0.45)):
            n = int(0.22 * SR)
            k = np.linspace(0, 1, n)
            f = 150 * np.exp(-k * 7.0) + 44
            kick = np.sin(2 * np.pi * np.cumsum(f) / SR)
            kick *= np.exp(-k * 4.5) * np.minimum(1.0, k * 80)
            mix_into(buf, kick * gain, t + off)
        # 军鼓：2、4 拍
        if bar_pos in (1, 3):
            n = int(0.18 * SR)
            sn = bandpass(white(0.18), 900, 6000)
            sn *= env_exp(n, 0.05)
            mix_into(buf, sn * 0.42, t)
        # 踩镲：全部 8 分
        for off in (0.0, 0.5 * beat):
            n = int(0.06 * SR)
            hh = highpass(white(0.06), 6500)
            hh *= env_exp(n, 0.012)
            mix_into(buf, hh * 0.16, t + off)
        # 失真贝斯线：A1 / F1 / G1 / E1
        root = [55.0, 43.65, 49.0, 41.2][bar_pos]
        for off, f in ((0.0, root), (0.75 * beat, root * 1.5)):
            n = int(0.20 * SR)
            bs = saw(f, 0.20)
            bs = np.tanh(bs * 3.2)                 # 软削波失真
            bs *= env_exp(n, 0.09)
            mix_into(buf, bs * 0.30, t + off)
        # 和弦刺（每小节头）
        if bar_pos == 0:
            n = int(0.30 * SR)
            ch = np.zeros(n)
            for f in (110.0, 130.81, 164.81, 220.0):
                ch += saw(f, 0.30) / 4
            ch = np.tanh(ch * 2.0) * env_exp(n, 0.08) * 0.22
            mix_into(buf, ch, t)
    buf = lowpass(buf, 6500)
    buf = np.tanh(buf * 1.25)                      # 总线轻度失真，工业感
    return ramp(buf, 1.0, 0.02)


# ------------------------------------------------------------------ 环境音
def amb_machine(dur=8.0):
    """远处机器轰鸣。"""
    buf = np.zeros(int(dur * SR))
    for f, a in [(31.0, 0.5), (47.0, 0.35), (63.0, 0.25), (94.0, 0.14)]:
        buf += sine(f, dur) * a
    buf += bandpass(white(dur), 60, 700) * 0.22
    wob = 0.65 + 0.35 * np.sin(2 * np.pi * (2.0 / dur) * t_axis(dur))
    buf *= wob
    buf += bandpass(white(dur), 1800, 5200) * 0.05
    return lowpass(buf, 3000)


def amb_wind(dur=10.0):
    """风声：滤波噪声 + 缓慢起伏。"""
    n = int(dur * SR)
    w = lowpass(white(dur), 900)
    w += bandpass(white(dur), 700, 2600) * 0.35
    swell = 0.35 + 0.65 * (0.5 + 0.5 * np.sin(2 * np.pi * (3.0 / dur) * t_axis(dur)
                                               + np.sin(2 * np.pi * (1.0 / dur) * t_axis(dur)) * 2))
    w *= swell
    w *= env_smooth(n, 0.15, 0.15)
    return w


def amb_rad_hum(dur=4.0):
    """辐射嗡鸣：50Hz 工频嗡鸣 + 谐波 + 噼啪。"""
    buf = np.zeros(int(dur * SR))
    buf += sine(50.0, dur) * 0.55
    buf += sine(100.0, dur) * 0.28
    buf += sine(150.0, dur) * 0.16
    buf += sine(200.0, dur) * 0.09
    # 噼啪（随机点状噪声）
    cr = highpass(white(dur), 2500) * 0.10
    gate = (rng.random(int(dur * SR)) < 0.0016).astype(np.float64)
    cr *= np.convolve(gate, np.ones(64) / 64, mode="same") * 40
    buf += cr
    return lowpass(buf, 6000)


# ------------------------------------------------------------------ 一次性音效
def sfx_drip(dur=0.30):
    n = int(dur * SR)
    k = np.linspace(0, 1, n)
    f = 1400 * np.exp(-k * 5.0) + 420
    d = np.sin(2 * np.pi * np.cumsum(f) / SR)
    d *= np.exp(-k * 12.0) * np.minimum(1.0, k * 200)
    d = delay_mix(d, [55, 110, 180], [0.35, 0.18, 0.08])   # 金属空间尾音
    return d


def sfx_electric(dur=0.55):
    n = int(dur * SR)
    buzz = square(60.0, dur, 0.35) * 0.35 + bandpass(white(dur), 400, 5000) * 0.45
    gate = (rng.random(n) < 0.55).astype(np.float64)
    gate = np.convolve(gate, np.ones(48) / 48, mode="same") * 2.2
    z = buzz * np.clip(gate, 0, 1)
    z *= env_exp(n, 0.20)
    return z


def sfx_growl(dur=0.95):
    n = int(dur * SR)
    k = np.linspace(0, 1, n)
    f = 78 + 34 * np.sin(2 * np.pi * (5.0 / dur) * t_axis(dur) + 1.2)
    base = saw(1.0, dur) * 0
    ph = np.cumsum(f) / SR
    g = 2.0 * ((ph) % 1.0) - 1.0
    g += np.sin(2 * np.pi * ph * 2) * 0.5
    g *= 0.6 + 0.4 * np.sin(2 * np.pi * 16 * t_axis(dur))    # 喉音颤
    g *= env_smooth(n, 0.18, 0.42)
    g += lowpass(white(dur), 500) * 0.25 * env_smooth(n, 0.2, 0.4)
    return lowpass(g, 1400)


def sfx_crawl(dur=0.75):
    """爬行：一串短促摩擦/脚步。"""
    buf = np.zeros(int(dur * SR))
    t = 0.0
    while t < dur - 0.08:
        n = int(0.09 * SR)
        k = np.linspace(0, 1, n)
        c = bandpass(white(0.09), 500, 3200)
        c *= np.exp(-k * 9.0) * np.minimum(1.0, k * 60)
        mix_into(buf, c * (0.35 + 0.3 * rng.random()), t)
        t += 0.14 + float(rng.random()) * 0.06
    return buf


def sfx_explosion(dur=2.6):
    """重型爆炸：低频冲击（130→32Hz 扫频）+ 宽频噪声轰响 + 碎片噼啪 + 空间延时。

    用于反应堆「引爆 PL 阵列」——前 0.3s 是锐利的爆裂感，之后拖着长长的低频余震。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    # 低频冲击体：频率随能量释放快速下坠
    f = 130.0 * np.exp(-k * 3.4) + 32.0
    ph = np.cumsum(f) / SR
    body = np.sin(2 * np.pi * ph) * np.exp(-k * 2.1)
    body += 0.42 * np.sin(2 * np.pi * ph * 0.5) * np.exp(-k * 1.5)   # 次低音（胸腔感）
    # 噪声层：中频爆裂 + 极低频轰鸣
    blast = lowpass(white(dur), 1500) * np.exp(-k * 3.6)
    blast += lowpass(white(dur), 240) * 0.9 * np.exp(-k * 1.6)
    # 碎片噼啪（随机稀疏脉冲，越靠后越稀）
    crackle = np.zeros(n)
    for _ in range(46):
        t0 = (float(rng.random()) ** 2.1) * dur * 0.8
        ln = int(0.013 * SR)
        s = int(t0 * SR)
        if s + ln >= n:
            continue
        seg = white(0.013) * np.exp(-np.linspace(0.0, 1.0, ln) * 6.0)
        crackle[s:s + ln] += seg * (0.22 + 0.55 * float(rng.random()))
    x = body + blast * 1.15 + crackle * 0.5
    x = lowpass(x, 5400)
    x = delay_mix(x, [58, 141, 268], [0.32, 0.20, 0.11])       # 厂房的混响尾巴
    x *= env_exp(n, 1.15, 0.003)
    return normalize(x, 0.95)


def sfx_blast_crack(dur=0.6):
    """连爆中的单发脆响：短促、尖锐，用于 4 台 PL 接力引爆。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    f = 300.0 * np.exp(-k * 5.5) + 58.0
    ph = np.cumsum(f) / SR
    thump = np.sin(2 * np.pi * ph) * np.exp(-k * 6.5)
    noise = bandpass(white(dur), 380, 5600) * np.exp(-k * 8.0)
    x = thump * 0.95 + noise * 0.85
    x = lowpass(x, 7200)
    x = delay_mix(x, [42, 96], [0.26, 0.13])
    x *= env_exp(n, 0.42, 0.0015)
    return normalize(x, 0.92)


# ------------------------------------------------------------------ 枪械音效
def sfx_fire_laser(dur=0.22):
    """激光手枪「萤火」：先一下充能滋滋（高频上扫），再一记短促 zap。

    故意做得「脆而亮」，跟实弹枪的沉闷低频形成对比。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    # 充能：高频锯齿上扫 + 电流噪声
    f_up = 900.0 + 2600.0 * np.clip(k / 0.45, 0, 1) ** 0.7
    ph = np.cumsum(f_up) / SR
    charge = (2.0 * (ph % 1.0) - 1.0) * 0.22
    charge += bandpass(white(dur), 2200, 7000) * 0.30
    charge *= np.clip(k / 0.12, 0, 1) * np.exp(-np.clip(k - 0.3, 0, 1) * 9.0)
    # 释放：快速下扫的正弦 + 一点噪声
    f_dn = 2100.0 * np.exp(-k * 6.5) + 320.0
    ph2 = np.cumsum(f_dn) / SR
    zap = np.sin(2 * np.pi * ph2) * np.exp(-np.clip(k - 0.22, 0, 1) * 16.0)
    zap *= np.clip(k / 0.24, 0, 1)
    noise = bandpass(white(dur), 3000, 9000) * np.exp(-k * 11.0) * 0.35
    x = charge * 0.55 + zap * 0.95 + noise
    x = highpass(x, 260)                    # 削掉糊成一片的低频
    x = delay_mix(x, [28, 62], [0.16, 0.07])
    return normalize(x, 0.88)


def sfx_fire_rifle(dur=0.30):
    """脉冲步枪「风暴」：低频冲击 + 宽频爆破，尾巴带一点金属腔体共鸣。

    相比激光枪更「闷、厚、短」。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    f = 190.0 * np.exp(-k * 7.0) + 62.0
    ph = np.cumsum(f) / SR
    thump = np.sin(2 * np.pi * ph) * np.exp(-k * 5.2)
    body = bandpass(white(dur), 300, 4200) * np.exp(-k * 9.0) * 0.85
    click = highpass(white(dur), 5000) * np.exp(-k * 40.0) * 0.5
    x = thump * 0.9 + body + click
    x = lowpass(x, 6500)
    x = delay_mix(x, [36, 78], [0.22, 0.10])
    return normalize(x, 0.92)


def sfx_hit_wall(dur=0.20):
    """子弹打墙：金属「叮」+ 极短混响尾音。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    ping = (np.sin(2 * np.pi * 2350 * t_axis(dur)) * 0.55
            + np.sin(2 * np.pi * 3480 * t_axis(dur)) * 0.32)
    ping *= np.exp(-k * 14.0) * np.minimum(1.0, k * 300)
    tick = highpass(white(dur), 4200) * np.exp(-k * 55.0) * 0.7
    x = ping + tick
    x = delay_mix(x, [18, 41], [0.20, 0.08])
    return normalize(x, 0.8)


def sfx_hit_flesh(dur=0.18):
    """命中血肉：低通噪声「噗嗤」，几乎无高频。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    smack = lowpass(white(dur), 900) * np.exp(-k * 13.0)
    smack += np.sin(2 * np.pi * (150 * np.exp(-k * 9.0) + 70) * t_axis(dur)) * np.exp(-k * 18.0) * 0.5
    smack *= np.minimum(1.0, k * 160)
    return normalize(smack, 0.82)


def sfx_crit(dur=0.34):
    """暴击：高频双音「叮—」+ 明亮尾巴，比普通命中更突出。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    t = t_axis(dur)
    a = np.sin(2 * np.pi * 1760 * t) * np.exp(-k * 9.0)
    b = np.sin(2 * np.pi * 2640 * t + 0.6) * np.exp(-k * 13.0) * 0.6
    shine = highpass(white(dur), 6000) * np.exp(-k * 22.0) * 0.25
    x = a + b + shine
    x *= np.minimum(1.0, k * 300)
    x = delay_mix(x, [46], [0.18])
    return normalize(x, 0.86)


def sfx_empty(dur=0.13):
    """空仓：击锤空打的「咔哒」——极短、干脆。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    click = highpass(white(dur), 2600) * np.exp(-k * 60.0)
    thunk = np.sin(2 * np.pi * 320 * t_axis(dur)) * np.exp(-k * 34.0) * 0.55
    buf = np.zeros(n)
    mix_into(buf, click, 0.0)      # mix_into 是原地混音，返回 None
    x = buf + thunk
    x *= np.minimum(1.0, k * 500)
    return normalize(x, 0.7)


def sfx_fire_mg(dur=0.13):
    """重机枪「火神」：极短促的低频冲击 + 机械撞击。

    单发要短到 0.13 秒以内，18 发/秒连起来才是「哒哒哒」而不是一团糊音；
    重心压在 150Hz 以下，比步枪更闷更重。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    t = t_axis(dur)
    f = 150.0 * np.exp(-k * 16.0) + 48.0
    thump = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-k * 11.0)
    body = lowpass(white(dur), 1400) * np.exp(-k * 22.0) * 0.8
    mech = highpass(white(dur), 2600) * np.exp(-k * 70.0) * 0.28
    x = thump + body + mech
    x = lowpass(x, 4200)
    x *= np.minimum(1.0, k * 400)
    x = delay_mix(x, [22], [0.14])
    return normalize(x, 0.88)


# ------------------------------------------------------------ 熔毁演出（M12）
# 五个音效对应演出的五个节拍。全部程序化合成，不依赖任何外部素材。
# 如果想要更「真实」的爆炸声，可自行去 OpenGameArt / FreePD 下载
# explosion_大.wav 放进 assets/audio/sfx/，然后在 data/audio.json 里把
# meltdown_blast 的 file 改成它即可（其余四个仍建议用这里的合成版）。


def sfx_meltdown_rumble(dur=3.6):
    """低频轰鸣：50Hz 锯齿 + 33Hz 次低音 + 极低的噪声底。

    对应 2~5s 光球膨胀。整体做慢速渐强再收，像地底有什么在撑开。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    t = t_axis(dur)
    # 频率微微下滑，制造「沉重地醒来」的感觉
    f = 50.0 - 6.0 * k
    # 扫频用相位累加（saw() 只接受常量频率）
    ph = 2 * np.pi * np.cumsum(f) / SR
    body = 2.0 * ((ph / (2 * np.pi)) % 1.0) - 1.0          # 锯齿
    body = lowpass(body, 210) * 0.85
    sub = np.sin(2 * np.pi * 33.0 * t) * 0.75
    air = lowpass(white(dur), 260) * 0.22
    x = body + sub + air
    # 包络：1.2s 渐强 → 维持 → 尾部轻收
    env = np.minimum(1.0, k / 0.32) * (1.0 - np.maximum(0.0, (k - 0.82) / 0.18) * 0.55)
    x *= env
    x = lowpass(x, 620)
    return normalize(x, 0.85)


def sfx_meltdown_implode(dur=2.4):
    """坍缩：900→55Hz 的下坠扫频 + 反向涌起的噪声，末尾一记闷响。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    # 指数下坠，前半段掉得快、后半段几乎贴地
    f = 900.0 * np.exp(-k * 4.6) + 55.0
    ph = 2 * np.pi * np.cumsum(f) / SR
    tone = np.sin(ph) * (1.0 - 0.65 * k)
    # 噪声反向涌起（越接近坍缩点越密）
    noise = white(dur) * (k ** 2.4) * 0.8
    noise = bandpass(noise, 300, 4200)
    thud = lowpass(white(dur), 160) * np.exp(-((k - 0.97) ** 2) / 0.00008) * 1.2
    x = tone + noise + thud
    x *= np.minimum(1.0, k * 26)          # 去掉起手爆音
    return normalize(x, 0.88)


def sfx_meltdown_shock(dur=1.7):
    """冲击波：高频撕裂的「唰」+ 42Hz 的气压闷击 + 金属余响。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    whoosh = highpass(white(dur), 900) * np.exp(-k * 9.0) * 0.9
    whoosh *= np.minimum(1.0, k * 60)
    boom = np.sin(2 * np.pi * 42.0 * t_axis(dur)) * np.exp(-k * 6.5) * 0.85
    ring = (np.sin(2 * np.pi * 1180.0 * t_axis(dur))
            + 0.6 * np.sin(2 * np.pi * 1730.0 * t_axis(dur))) * np.exp(-k * 5.0) * 0.16
    x = whoosh + boom + ring
    x = lowpass(x, 6000)
    x = delay_mix(x, [38, 71, 120], [0.26, 0.16, 0.09])
    return normalize(x, 0.9)


def sfx_meltdown_blast(dur=3.2):
    """爆炸：白噪声过低通当主体，36Hz 次低音下沉，加长延迟做空间。

    想要更真实的爆炸，可换成外部素材（见本段开头注释）。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    t = t_axis(dur)
    crack = highpass(white(dur), 2400) * np.exp(-k * 55.0) * 0.75
    body = lowpass(white(dur), 1200) * np.exp(-k * 4.2)
    body += lowpass(white(dur), 320) * np.exp(-k * 2.4) * 0.9
    f_sub = 36.0 * np.exp(-k * 1.6) + 22.0
    sub = np.sin(2 * np.pi * np.cumsum(f_sub) / SR) * np.exp(-k * 2.2) * 0.95
    x = crack + body + sub
    x *= np.minimum(1.0, k * 220)         # 瞬态起手
    x = delay_mix(x, [90, 180, 330, 520], [0.34, 0.22, 0.13, 0.07])
    x = lowpass(x, 7000)
    return normalize(x, 0.92)


def sfx_meltdown_tinnitus(dur=5.0):
    """耳鸣：8000Hz 正弦（略加 7980Hz 拍频），音量从满到无。

    对应 10~13s。8k 是「炸完之后脑子里那根弦」的经典频段；
    这里刻意做成缓慢衰减而不是一直挂着，避免真的刺耳。
    """
    n = int(dur * SR)
    t = t_axis(dur)
    k = np.linspace(0.0, 1.0, n)
    tone = np.sin(2 * np.pi * 8000.0 * t) * 0.8
    tone += np.sin(2 * np.pi * 7980.0 * t) * 0.2      # 轻微拍频，更像真实的耳鸣
    tone += np.sin(2 * np.pi * 4000.0 * t) * 0.06     # 低八度泛音，避免过于单薄
    env = np.minimum(1.0, k / 0.02) * (1.0 - k) ** 2.2
    # 极轻的底噪，让它不像「测试音」
    x = tone * env + lowpass(white(dur), 300) * env * 0.05
    return normalize(x, 0.75)


def sfx_fire_shotgun(dur=0.46):
    """等离子霰弹：一次性的低频爆响 + 宽频冲击，尾巴带一点空间感。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    boom = np.sin(2 * np.pi * (95.0 * np.exp(-k * 5.0) + 42.0) * t_axis(dur))
    boom *= np.exp(-k * 7.0) * 0.95
    blast = lowpass(white(dur), 2600) * np.exp(-k * 9.0) * 0.85
    crack = highpass(white(dur), 3200) * np.exp(-k * 40.0) * 0.35
    x = boom + blast + crack
    x *= np.minimum(1.0, k * 260)
    x = delay_mix(x, [46, 92, 160], [0.24, 0.14, 0.07])
    x = lowpass(x, 6000)
    return normalize(x, 0.92)


def sfx_fire_rail(dur=0.62):
    """磁轨炮：先是一声极脆的「啪」，随后是往下滑的电容放电啸叫。

    高斜率下降的扫频 + 高频噪声是「电磁加速」的听感核心。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    t = t_axis(dur)
    crack = highpass(white(dur), 4000) * np.exp(-k * 70.0) * 0.75
    # 电容放电：4200 → 320Hz 指数下滑
    f = 320.0 + 3900.0 * np.exp(-k * 6.2)
    whine = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-k * 3.0) * 0.5
    whine += np.sin(2 * np.pi * np.cumsum(f * 2.02) / SR) * np.exp(-k * 4.4) * 0.18
    thump = np.sin(2 * np.pi * 58.0 * t) * np.exp(-k * 9.0) * 0.7
    air = bandpass(white(dur), 1200, 6000) * np.exp(-k * 12.0) * 0.22
    x = crack + whine + thump + air
    x *= np.minimum(1.0, k * 300)
    x = delay_mix(x, [70, 150], [0.2, 0.1])
    return normalize(x, 0.9)


def sfx_fire_arc(dur=0.2):
    """电弧枪：带强 50Hz 颤动的电流爆音，短促刺啦。

    用方波调制白噪声的低通结果，听感像「电火花打在身上」。
    """
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    t = t_axis(dur)
    buzz = lowpass(white(dur), 5200)
    mod = (np.sin(2 * np.pi * 47.0 * t) > 0).astype(np.float64) * 0.75 + 0.25
    body = buzz * mod * np.exp(-k * 13.0) * 0.9
    zap = np.sin(2 * np.pi * (1500.0 * np.exp(-k * 9.0) + 260.0) * t) * np.exp(-k * 16.0) * 0.35
    x = body + zap
    x *= np.minimum(1.0, k * 200)
    return normalize(x, 0.85)


# ------------------------------------------------------------------ 主流程

# ------------------------------------------------------------------ 开场演出 / 新枪械
def sfx_intro_start(dur=2.0):
    """开场启动：机房低频嗡鸣 + 阀门金属咔哒 + 蒸汽泄压。"""
    n = int(dur * SR)
    t = t_axis(dur)
    k = np.linspace(0.0, 1.0, n)
    hum = (np.sin(2 * np.pi * 42 * t) * 0.5
           + np.sin(2 * np.pi * 63 * t) * 0.22
           + np.sin(2 * np.pi * 21 * t) * 0.3)
    hum *= np.clip(k / 0.28, 0, 1)
    buf = hum * 0.7
    for at, g in ((0.06, 0.55), (0.36, 0.42), (0.66, 0.62), (0.95, 0.34)):
        ln = int(0.09 * SR)
        clank = bandpass(white(0.09), 700, 4400) * np.exp(-np.linspace(0, 1, ln) * 7.5)
        mix_into(buf, clank * g, at)
    hiss = bandpass(white(1.2), 1700, 7200)
    hiss *= np.clip(np.linspace(0, 1, len(hiss)) / 0.25, 0, 1) * np.exp(
        -np.linspace(0, 1, len(hiss)) * 1.4) * 0.30
    mix_into(buf, hiss, 0.75)
    return normalize(lowpass(buf, 6200), 0.9)


def sfx_intro_ignite(dur=1.4):
    """核心点亮：低频上扫 + 二次谐波 + 电流滋滋。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    f = 90.0 + 520.0 * np.clip(k / 0.5, 0, 1) ** 1.6
    ph = np.cumsum(f) / SR
    body = np.sin(2 * np.pi * ph) * np.exp(-k * 2.0)
    body += 0.40 * np.sin(2 * np.pi * ph * 2.0) * np.exp(-k * 3.0)
    zap = bandpass(white(dur), 2500, 8200) * np.exp(-k * 4.2) * 0.42
    x = body + zap
    x = delay_mix(x, [60, 140], [0.30, 0.15])
    return normalize(lowpass(x, 7000), 0.9)


def sfx_intro_launch(dur=1.1):
    """玩家舱发射：上扫呼啸 + 尾焰噪声。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    f = 240.0 * np.exp(k * 3.2)
    ph = np.cumsum(f) / SR
    body = np.sin(2 * np.pi * ph) * 0.35
    air = bandpass(white(dur), 600, 5200) * np.clip(k / 0.2, 0, 1) * np.exp(-k * 1.1)
    x = (body + air) * np.exp(-k * 0.5)
    return normalize(highpass(x, 180), 0.9)


def sfx_intro_boom(dur=2.4):
    """撞击核心：次低音冲击 + 高频电流爆破 + 厂房混响。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    f = 150.0 * np.exp(-k * 4.5) + 28.0
    ph = np.cumsum(f) / SR
    sub = np.sin(2 * np.pi * ph) * np.exp(-k * 2.4)
    sub += 0.5 * np.sin(2 * np.pi * ph * 0.5) * np.exp(-k * 1.6)
    crack = bandpass(white(dur), 1200, 9000) * np.exp(-k * 9.0) * 0.9
    buzz = bandpass(white(dur), 3000, 7000) * np.exp(-k * 5.0) * 0.25
    x = sub * 1.1 + crack + buzz
    x = delay_mix(x, [70, 160, 320], [0.30, 0.18, 0.10])
    return normalize(lowpass(x, 8000), 0.95)


def sfx_rail_charge(dur=0.55):
    """「长钉」蓄力：频率上爬的电流嗡鸣，越接近满越亮。"""
    n = int(dur * SR)
    k = np.linspace(0.0, 1.0, n)
    f = 180.0 + 1100.0 * k ** 1.5
    ph = np.cumsum(f) / SR
    x = np.sin(2 * np.pi * ph) * 0.5 + 0.3 * np.sin(2 * np.pi * ph * 2.01)
    trem = 0.75 + 0.25 * np.sin(2 * np.pi * 26.0 * k * dur)
    x *= trem * np.clip(k / 0.15, 0, 1) * (1.0 - 0.2 * k)
    x += bandpass(white(dur), 2000, 7200) * 0.12 * np.clip(k / 0.4, 0, 1)
    return normalize(x, 0.85)


def sfx_pump(dur=0.42):
    """「裂变」泵动护木：后拉 + 前推两次金属咔哒。"""
    buf = np.zeros(int(dur * SR))
    for at, g in ((0.02, 0.55), (0.16, 0.95)):
        ln = int(0.07 * SR)
        kk = np.linspace(0.0, 1.0, ln)
        seg = bandpass(white(0.07), 900, 5200) * np.exp(-kk * 9.0)
        seg += np.sin(2 * np.pi * 185 * kk) * np.exp(-kk * 14.0) * 0.4
        mix_into(buf, seg * g, at)
    return normalize(buf, 0.85)


def main_extra():
    print("生成开场演出 / 新枪械音效 → assets/audio/sfx/")
    save_wav(os.path.join(SFX_DIR, "intro_start.wav"), sfx_intro_start())
    save_wav(os.path.join(SFX_DIR, "intro_ignite.wav"), sfx_intro_ignite())
    save_wav(os.path.join(SFX_DIR, "intro_launch.wav"), sfx_intro_launch())
    save_wav(os.path.join(SFX_DIR, "intro_boom.wav"), sfx_intro_boom())
    save_wav(os.path.join(SFX_DIR, "rail_charge.wav"), sfx_rail_charge())
    save_wav(os.path.join(SFX_DIR, "pump.wav"), sfx_pump())
    print("[OK] 新增音效生成完毕")


def main():
    print("生成 BGM → assets/audio/bgm/")
    save_wav(os.path.join(BGM_DIR, "bgm_safe.wav"), bgm_safe(), loop_fade=1.2)
    save_wav(os.path.join(BGM_DIR, "bgm_radiation.wav"), bgm_radiation(), loop_fade=1.0)
    save_wav(os.path.join(BGM_DIR, "bgm_boss.wav"), bgm_boss(), loop_fade=0.8)

    print("生成环境音 / 音效 → assets/audio/sfx/")
    save_wav(os.path.join(SFX_DIR, "amb_machine.wav"), amb_machine(), loop_fade=1.0)
    save_wav(os.path.join(SFX_DIR, "amb_wind.wav"), amb_wind(), loop_fade=1.0)
    save_wav(os.path.join(SFX_DIR, "amb_rad_hum.wav"), amb_rad_hum(), loop_fade=0.4)
    save_wav(os.path.join(SFX_DIR, "drip.wav"), sfx_drip())
    save_wav(os.path.join(SFX_DIR, "electric_buzz.wav"), sfx_electric())
    save_wav(os.path.join(SFX_DIR, "growl.wav"), sfx_growl())
    save_wav(os.path.join(SFX_DIR, "crawl.wav"), sfx_crawl())
    save_wav(os.path.join(SFX_DIR, "explosion.wav"), sfx_explosion())
    save_wav(os.path.join(SFX_DIR, "blast_crack.wav"), sfx_blast_crack())
    save_wav(os.path.join(SFX_DIR, "fire_laser.wav"), sfx_fire_laser())
    save_wav(os.path.join(SFX_DIR, "fire_rifle.wav"), sfx_fire_rifle())
    save_wav(os.path.join(SFX_DIR, "hit_wall.wav"), sfx_hit_wall())
    save_wav(os.path.join(SFX_DIR, "hit_flesh.wav"), sfx_hit_flesh())
    save_wav(os.path.join(SFX_DIR, "crit.wav"), sfx_crit())
    save_wav(os.path.join(SFX_DIR, "empty.wav"), sfx_empty())
    save_wav(os.path.join(SFX_DIR, "fire_mg.wav"), sfx_fire_mg())
    save_wav(os.path.join(SFX_DIR, "fire_shotgun.wav"), sfx_fire_shotgun())
    save_wav(os.path.join(SFX_DIR, "fire_rail.wav"), sfx_fire_rail())
    save_wav(os.path.join(SFX_DIR, "fire_arc.wav"), sfx_fire_arc())
    save_wav(os.path.join(SFX_DIR, "meltdown_rumble.wav"), sfx_meltdown_rumble())
    save_wav(os.path.join(SFX_DIR, "meltdown_implode.wav"), sfx_meltdown_implode())
    save_wav(os.path.join(SFX_DIR, "meltdown_shock.wav"), sfx_meltdown_shock())
    save_wav(os.path.join(SFX_DIR, "meltdown_blast.wav"), sfx_meltdown_blast())
    save_wav(os.path.join(SFX_DIR, "meltdown_tinnitus.wav"), sfx_meltdown_tinnitus())
    print("[OK] 音频生成完毕")


if __name__ == "__main__":
    if "--new" in sys.argv:
        main_extra()
    else:
        main()

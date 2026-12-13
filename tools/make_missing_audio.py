#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# 本文件为原创新增代码，许可见 LICENSE.MIT.txt；项目其余部分见 LICENSE / HBM_LICENSE。
"""程序化生成协议第三条排除的第三方音频替代（无外部素材，纯合成，合规）。

生成 audio.json 引用但原仓库未附带的 5 个音效（wav，22050Hz/16bit/mono）：
  meltdown_theme.wav   熔毁主题（低沉不祥长音）
  intro_pl_charge.wav  控制棒通电蓄力（上升扫频）
  intro_pl_fire.wav    控制棒驱动爆发（噪声冲击）
  intro_core.wav       堆芯成形（低频轰鸣 + 高频晶化）
  shutdown_burst.wav   紧急停堆爆发（下降扫频 + 轰鸣）
"""
import math
import os
import random
import struct
import wave

SR = 22050
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SFX = os.path.join(BASE, "assets", "audio", "sfx")
os.makedirs(SFX, exist_ok=True)


def save(name, samples):
    path = os.path.join(SFX, name)
    peak = max(1e-6, max(abs(x) for x in samples))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(
            struct.pack("<h", int(max(-1.0, min(1.0, x / peak)) * 30000))
            for x in samples))
    print("生成", name, "%.1fs" % (len(samples) / SR))


def sweep(f0, f1, dur, wave_fn=math.sin):
    n = int(dur * SR)
    out = []
    phase = 0.0
    for i in range(n):
        t = i / SR
        f = f0 + (f1 - f0) * (t / dur)
        phase += 2 * math.pi * f / SR
        env = min(1.0, t / 0.02) * (1.0 - t / dur) ** 1.5
        out.append(wave_fn(phase) * env)
    return out


def noise(dur, decay=2.0, low=0.0):
    n = int(dur * SR)
    out = []
    prev = 0.0
    rnd = random.Random(12345)
    for i in range(n):
        t = i / SR
        v = rnd.uniform(-1, 1)
        if low > 0:
            prev = prev * (1 - low) + v * low
            v = prev
        out.append(v * (1.0 - t / dur) ** decay)
    return out


def tone(freq, dur, decay=0.0, mod=0.0):
    n = int(dur * SR)
    out = []
    for i in range(n):
        t = i / SR
        f = freq * (1 + mod * math.sin(2 * math.pi * 0.5 * t)) if mod else freq
        env = min(1.0, t / 0.01) * (math.exp(-decay * t) if decay else (1 - t / dur))
        out.append(math.sin(2 * math.pi * f * t) * env)
    return out


def mix(*parts):
    n = max(len(p) for p in parts)
    out = [0.0] * n
    for p in parts:
        for i, x in enumerate(p):
            out[i] += x
    return out


# 熔毁主题：低频轰鸣 + 缓慢下降不祥音
theme = mix(sweep(120, 40, 6.0, math.sin), tone(55, 6.0, 0.25),
            [0.15 * x for x in noise(6.0, 0.6, 0.02)])
save("meltdown_theme.wav", theme)

# 控制棒蓄力：上升扫频 + 电流
charge = mix(sweep(80, 900, 3.0, math.sin), [0.2 * x for x in noise(3.0, 0.5, 0.1)])
save("intro_pl_charge.wav", charge)

# 控制棒驱动爆发：噪声冲击 + 低频
fire = mix(noise(1.2, 3.0, 0.3), sweep(400, 60, 1.2, math.sin))
save("intro_pl_fire.wav", fire)

# 堆芯成形：低频轰鸣 + 晶化高频
core = mix(sweep(60, 180, 4.0, math.sin), tone(880, 4.0, 0.8, 0.3),
           [0.1 * x for x in noise(4.0, 1.0, 0.05)])
save("intro_core.wav", core)

# 紧急停堆爆发：下降扫频 + 轰鸣
burst = mix(sweep(900, 50, 2.5, math.sin), noise(2.5, 1.5, 0.2), tone(70, 2.5, 0.6))
save("shutdown_burst.wav", burst)

print("全部音频为程序化合成，无第三方素材。")

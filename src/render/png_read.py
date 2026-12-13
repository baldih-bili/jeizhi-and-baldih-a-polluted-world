# SPDX-License-Identifier: MIT
# 本文件为原创新增代码，许可见 LICENSE.MIT.txt；项目其余部分见 LICENSE / HBM_LICENSE。
"""纯 Python PNG 解码（绕开损坏的 libpng16-16.dll）。
支持 8bit RGBA/RGB/灰度，非隔行。返回 pygame.Surface。
PNG = 签名 + IHDR + IDAT(zlib压缩扫描行) + IEND，含 Paeth 等滤波器。
"""
from __future__ import annotations
import struct
import zlib
import pygame


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _decode(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "bad png signature"
    pos = 8
    idat = b""
    w = h = depth = ctype = None
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            w, h, depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            assert depth == 8 and interlace == 0, "only 8bit non-interlaced"
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"IEND":
            break
        pos += 12 + ln
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    raw = zlib.decompress(idat)
    stride = w * channels
    rows = []
    prev = bytearray(stride)
    k = 0
    for _ in range(h):
        ft = raw[k]; k += 1
        line = bytearray(raw[k:k + stride]); k += stride
        out = bytearray(stride)
        for i in range(stride):
            a = out[i - channels] if i >= channels else 0
            b = prev[i]
            c = prev[i - channels] if i >= channels else 0
            x = line[i]
            if ft == 0:
                v = x
            elif ft == 1:
                v = (x + a) & 255
            elif ft == 2:
                v = (x + b) & 255
            elif ft == 3:
                v = (x + ((a + b) >> 1)) & 255
            elif ft == 4:
                v = (x + _paeth(a, b, c)) & 255
            else:
                raise ValueError("bad filter %d" % ft)
            out[i] = v
        rows.append(out)
        prev = out
    return w, h, ctype, rows


def load_png(path):
    """加载 PNG 为 pygame.Surface（RGBA），不依赖 libpng DLL。"""
    data = open(path, "rb").read()
    w, h, ctype, rows = _decode(data)
    # 组装 RGBA 字节缓冲，用 frombuffer 构造（避免 PixelArray 字节序/格式差异导致偏色）
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    buf = bytearray(w * h * 4)
    k = 0
    for row in rows:
        for x in range(w):
            o = x * ch
            if ctype == 6:    # RGBA
                r, g, b, a = row[o], row[o + 1], row[o + 2], row[o + 3]
            elif ctype == 2:  # RGB
                r, g, b, a = row[o], row[o + 1], row[o + 2], 255
            elif ctype == 0:  # gray
                r = g = b = row[o]; a = 255
            elif ctype == 4:  # gray+alpha
                r = g = b = row[o]; a = row[o + 1]
            else:
                r = g = b = 0; a = 255
            buf[k] = r; buf[k + 1] = g; buf[k + 2] = b; buf[k + 3] = a
            k += 4
    surf = pygame.image.frombuffer(bytes(buf), (w, h), "RGBA")
    return surf

"""Windows 下直接向 IME 上下文要「组字串」（输入法预编辑文字）。

为什么需要这个模块
------------------
SDL2 只在**部分**输入法 / 部分系统组合下才发 ``SDL_TEXTEDITING``
（pygame 里是 :data:`pygame.TEXTEDITING`）。中文输入法（微软拼音、搜狗、QQ 拼音）
在不少环境下组字期间**一个事件都不发**，只在选词确认时补一个 ``TEXTINPUT``：
于是「上屏前完全看不见自己在打什么」，按空格才突然冒出一整段。

这里绕开事件通道，用 IMM32 的 ``ImmGetContext`` + ``ImmGetCompositionStringW``
**逐帧直接读合成串**。只要输入法走 IMM（Windows 上绝大多数中文输入法都是），
就一定能拿到，和 SDL 发不发事件无关。

约定
----
- 返回 ``None`` 表示「本平台 / 本环境没法读」→ 上层回落到事件通道（TEXTEDITING）；
- 返回 ``("", 0)`` 表示「能读，当前没在组字」；
- 只在主线程调用（窗口所属线程），否则 :func:`ImmGetContext` 返回 NULL。
"""

import ctypes
import sys

# Android / Linux 上 ctypes.wintypes 不存在；延迟到 _load() 里按平台导入，
# 否则「导入 text_input → 导入 ime_win」就会在启动时直接崩掉。
wintypes = None
if sys.platform == "win32":
    from ctypes import wintypes

GCS_COMPSTR = 0x0008
GCS_CURSORPOS = 0x0080

_S = {"loaded": False, "ok": False, "imm": None, "hwnd": None, "misses": 0}


def _load():
    """懒加载 imm32 / user32，失败就永久判定为不可用（不抛异常）。"""
    if _S["loaded"]:
        return _S["ok"]
    _S["loaded"] = True
    if sys.platform != "win32":
        return False
    try:
        imm = ctypes.WinDLL("imm32", use_last_error=True)
        imm.ImmGetContext.argtypes = [wintypes.HWND]
        imm.ImmGetContext.restype = wintypes.HANDLE
        imm.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
        imm.ImmReleaseContext.restype = wintypes.BOOL
        imm.ImmGetCompositionStringW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                 ctypes.c_void_p, wintypes.DWORD]
        imm.ImmGetCompositionStringW.restype = ctypes.c_long
        _S["imm"] = imm
        _S["ok"] = True
    except (OSError, AttributeError):
        _S["ok"] = False
    return _S["ok"]


def hwnd():
    """游戏窗口句柄；拿不到返回 0（headless / 未初始化显示时就是这样）。"""
    if _S["hwnd"]:
        return _S["hwnd"]
    try:
        import pygame
        info = pygame.display.get_wm_info()
        h = int(info.get("window") or 0)
    except Exception:                       # dummy 视频驱动 / 显示还没建
        h = 0
    if h:
        _S["hwnd"] = h
    return h


def available():
    """当前环境能否读组字串（Windows + 有窗口 + imm32 可用）。"""
    if not _load():
        return False
    return hwnd() != 0


def composition():
    """读当前组字串。返回 ``(文本, 光标字符位置)``；不可用返回 ``(None, 0)``。"""
    if not _load():
        return None, 0
    h = hwnd()
    if not h:
        return None, 0
    imm = _S["imm"]
    himc = imm.ImmGetContext(wintypes.HWND(h))
    if not himc:
        # 输入法没激活 / 上下文被别处占用：当作「没有组字」，别把界面搞坏
        return "", 0
    try:
        n = int(imm.ImmGetCompositionStringW(himc, GCS_COMPSTR, None, 0))
        if n <= 0:
            return "", 0
        buf = ctypes.create_unicode_buffer(n // 2 + 1)
        imm.ImmGetCompositionStringW(himc, GCS_COMPSTR,
                                     ctypes.cast(buf, ctypes.c_void_p),
                                     wintypes.DWORD(n + 2))
        text = buf.value
        cur = int(imm.ImmGetCompositionStringW(himc, GCS_CURSORPOS, None, 0))
        if not (0 <= cur <= len(text)):
            cur = len(text)
        return text, cur
    except Exception:
        return None, 0
    finally:
        try:
            imm.ImmReleaseContext(wintypes.HWND(h), himc)
        except Exception:
            pass


def reset():
    """窗口重建后（切全屏等）清掉缓存的 hwnd，让下次重新取。"""
    _S["hwnd"] = None

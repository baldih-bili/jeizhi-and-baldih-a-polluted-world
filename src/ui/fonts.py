import pygame

_FONT_CACHE = {}

# 优先支持中文的系统字体（逗号分隔，取第一个可用）
_FONT_NAME = "microsoftyahei,simhei,simsun,dengxian,msyh,arial"


def get_font(size):
    if size not in _FONT_CACHE:
        _FONT_CACHE[size] = pygame.font.SysFont(_FONT_NAME, size)
    return _FONT_CACHE[size]

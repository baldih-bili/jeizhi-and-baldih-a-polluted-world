"""路径解析：兼容「源码运行」「PyInstaller 打包」与「Android / p4a 打包」。

- resource_dir(): 只读资源（data/ assets/）所在目录。打包后为解包临时目录 _MEIPASS；
  Android 上 p4a 会把私有目录作为工作目录，源码按相对路径展开。
- writable_dir(): 可写目录（saves/）。打包后为 exe 所在目录；Android 上用 app 私有存储。
"""

import os
import sys


def is_android():
    return sys.platform == "android"


def is_frozen():
    return getattr(sys, "frozen", False) or is_android()


def resource_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    if is_android():
        # p4a 把整个游戏的 py 文件与数据复制到 app 私有目录，__file__ 即在其下
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # src/core/paths.py → 项目根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def writable_dir():
    if is_android():
        try:
            from android.storage import app_storage_path
            return app_storage_path()
        except Exception:
            return os.getcwd()
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return resource_dir()


# 常用子目录
def data_dir():
    return os.path.join(resource_dir(), "data")


def assets_dir():
    return os.path.join(resource_dir(), "assets")


def saves_dir():
    return os.path.join(writable_dir(), "saves")

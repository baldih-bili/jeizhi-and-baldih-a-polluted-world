# Buildozer 规格：《RBMK显示屏》Android / pygame-ce 2.5.8
# 构建必须在 Linux 上执行（python-for-android 不支持 Windows）：
#   python3 -m pip install --user buildozer "Cython<3" virtualenv
#   buildozer -v android debug
# 产物：bin/RBMK显示屏-7.3-debug.apk（文件名含中文时可用 -o 指定 ASCII 名）

[app]

title = RBMK显示屏
package.name = wuran
package.domain = com.jiezhi.a_polluted_world

# main.py 所在目录
source.dir = .
# 只打包运行需要的资源；隐私档案 player_profile.json 明确排除
source.include_exts = py,json,png,jpg,jpeg,wav,ogg,mp3,txt
source.exclude_dirs = .git,.venv,dist,shots,update,smoke_out,_lz,tools,docs,saves,__pycache__,.workbuddy,.github,.workflow,p4a-recipes,.pytest_cache
source.exclude_patterns = data/player_profile.json,data/__pycache__/*,*/__pycache__/*

version = 7.22

# sdl2 bootstrap + 自定义 pygame-ce recipe（见 p4a-recipes/pygame-ce/__init__.py）
requirements = python3,sdl2,sdl2_image,sdl2_mixer,sdl2_ttf,pygame-ce,pyjnius,setuptools

orientation = landscape
fullscreen = 1

android.permissions = INTERNET,ACCESS_NETWORK_STATE,VIBRATE
android.api = 34
android.minapi = 21
android.ndk_api = 21
android.ndk = 27c
# 仅构建 arm64-v8a（覆盖绝大多数在役手机，构建时间减半）；
# 如需支持 32 位老机，改成 arm64-v8a,armeabi-v7a
android.archs = arm64-v8a
android.release_artifact = apk
android.debug_artifact = apk

p4a.local_recipes = ./p4a-recipes
p4a.bootstrap = sdl2
# GitHub 在国内网络下常因 HTTP/2 断流导致 git clone 失败（curl 92 / EOF / exit 128）。
# 改用 Gitee 的 python-for-android 镜像（含 master 分支），由脚本预克隆到默认位置后
# buildozer 直接复用；即使它自己克隆，也会从这个可达的源走。
p4a.url = https://gitee.com/mirrors/python-for-android.git

[buildozer]

log_level = 2
warn_on_root = 0

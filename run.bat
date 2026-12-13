@echo off
chcp 65001 >nul
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto run

echo [Core] First run: creating venv with Python 3.12 ...
py -3.12 -m venv .venv
if errorlevel 1 (
    echo [Core] ERROR: Python 3.12 not found. Install it first.
    pause
    exit /b 1
)
echo [Core] Installing pygame-ce (Tsinghua mirror) ...
.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo [Core] Tsinghua mirror failed, trying Aliyun ...
    .venv\Scripts\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
)

:run
.venv\Scripts\python.exe main.py
pause

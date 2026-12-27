@echo off
chcp 65001 >nul
title PrintBridge 打印助手
cd /d "%~dp0"

set "PYRUN="
set "PYGUI="
where pythonw >nul 2>nul && set "PYRUN=python" & set "PYGUI=pythonw"
if not defined PYRUN (
  where python >nul 2>nul && set "PYRUN=python"
)
if not defined PYRUN (
  echo.
  echo [错误] 未检测到 Python。
  echo 请优先使用发布包中的 PrintBridge.exe（双击即可，无需 Python）；
  echo 或安装 Python 3.9 及以上版本后重新双击本文件。
  echo.
  pause
  exit /b 1
)

rem 检查运行依赖（仅源码方式运行需要，首次可能联网安装）
%PYRUN% -c "import pystray, PIL, qrcode, tkinter" >nul 2>nul
if errorlevel 1 (
  echo 首次运行需要安装界面依赖，正在执行 pip install -r requirements.txt ...
  %PYRUN% -m pip install -r "%~dp0requirements.txt"
  if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败，请检查网络后重试。
    echo.
    pause
    exit /b 1
  )
)

if defined PYGUI (
  start "" %PYGUI% "%~dp0main.py"
) else (
  %PYRUN% "%~dp0main.py"
)
exit /b 0

@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY=python"
set "PYW=pythonw"
where py >nul 2>nul && (set "PY=py -3" & set "PYW=pyw -3")
if not exist radar.db (
  echo 没找到 radar.db：请把 U 盘里的 radar.db 放到本文件夹
  pause & exit /b
)
echo 网页服务：http://localhost:8765 （关掉本窗口即停止）
start "" http://localhost:8765
%PY% server.py --port 8765

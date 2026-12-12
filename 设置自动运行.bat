@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY=python"
set "PYW=pythonw"
where py >nul 2>nul && (set "PY=py -3" & set "PYW=pyw -3")
rem 1) 每天 09:00 自动跑 run.bat（任务计划程序）
schtasks /Create /TN "RepoRadar-daily" /TR "\"%~dp0run.bat\"" /SC DAILY /ST 09:00 /F
rem 2) 开机登录后自动在后台起网页服务（放进「启动」文件夹，不需要管理员权限）
set "SU=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%SU%\RepoRadar-web.bat" (
  echo @echo off
  echo cd /d "%~dp0"
  echo set PYTHONUTF8=1
  echo start "" %PYW% server.py --port 8765
)
echo.
echo 已设置：每天 09:00 自动更新；开机后网页服务自动在后台运行（http://localhost:8765）。
echo 想取消：任务计划程序里删除 RepoRadar-daily；删除 %SU%\RepoRadar-web.bat
echo 提醒：设置 - 系统 - 电源，把"接通电源时睡眠"设为"从不"，否则 09:00 睡着就不跑。
pause

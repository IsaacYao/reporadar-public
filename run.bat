@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY=python"
set "PYW=pythonw"
where py >nul 2>nul && (set "PY=py -3" & set "PYW=pyw -3")
rem 每日任务：抓取 → 打标签 → 生成网页和清单（由任务计划每天 09:00 调用，也可手动双击）
for /f "delims=" %%t in ('gh auth token') do set "GITHUB_TOKEN=%%t"
if not defined GITHUB_TOKEN echo 没取到 GitHub token：请先在 PowerShell 执行 gh auth login
if not exist logs mkdir logs
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set "TODAY=%%d"
echo 正在运行，日志写到 logs\%TODAY%.log ……（完整跑一次最长约 2 小时）
%PY% radar.py daily >> "logs\%TODAY%.log" 2>&1
echo 完成。

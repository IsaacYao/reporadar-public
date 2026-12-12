#!/usr/bin/env bash
# 每日任务（Mac/Linux）：抓取 → 打标签 → 生成网页和清单。可用 cron / launchd 每天定时调用。
cd "$(dirname "$0")"
export GITHUB_TOKEN="${GITHUB_TOKEN:-$(gh auth token 2>/dev/null)}"
mkdir -p logs
python3 radar.py daily >> "logs/$(date +%F).log" 2>&1

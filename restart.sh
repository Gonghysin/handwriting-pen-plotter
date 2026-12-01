#!/bin/bash
# 安全重启控制台：正在书写时拒绝重启（避免打断写字），除非 --force
cd "$(dirname "$0")"
if [ "$1" != "--force" ]; then
  running=$(curl -s --max-time 3 localhost:8765/api/state | python3 -c "import json,sys;print(json.load(sys.stdin)['job']['running'])" 2>/dev/null)
  if [ "$running" = "True" ]; then echo "正在书写，拒绝重启（写完或终止后再重启；强制：--force）"; exit 1; fi
fi
pkill -f "python console.py"; sleep 1
nohup .venv/bin/python console.py >> logs/console_stdout.log 2>&1 &
sleep 2.5; curl -s -o /dev/null -w "控制台已重启 %{http_code}\n" localhost:8765/

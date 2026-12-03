#!/bin/zsh
cd "$(dirname "$0")"
if lsof -iTCP:8790 -sTCP:LISTEN >/dev/null 2>&1; then echo "すでに起動しています"; else nohup /usr/bin/python3 app.py > cloverdesk.log 2>&1 & sleep 1; fi
open http://localhost:8790/

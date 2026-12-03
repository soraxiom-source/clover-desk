#!/bin/zsh
pid=$(lsof -tiTCP:8790 -sTCP:LISTEN)
if [ -n "$pid" ] && ps -o command= -p $pid | grep -q "app.py"; then kill $pid && echo "停止しました"; else echo "起動していません"; fi

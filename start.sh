#!/usr/bin/env bash
# Start broker + API/dashboard + virtual sensor fleet (pass --no-simulator for real hardware)
cd "$(dirname "$0")/backend"
[ -f ../.venv/bin/activate ] && . ../.venv/bin/activate
exec python run.py start "$@"

#!/usr/bin/env bash
# IntelliMaintain one-time setup (Linux / macOS / Raspberry Pi server)
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r backend/requirements.txt
(cd frontend && npm install && npm run build)
(cd backend && python run.py setup "$@")
echo "Done. Start the system with ./start.sh"

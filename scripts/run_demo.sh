#!/bin/bash
# Start DataDealer for the demo: production mode, gunicorn (same server as Railway),
# demo database, real Gmail + Claude. Stop with Ctrl+C.
cd "$(dirname "$0")/.." || exit 1
if [ ! -f demo/.env.demo ]; then
    echo "demo/.env.demo not found. Run: python scripts/demo_init.py --help"
    exit 1
fi
set -a; source demo/.env.demo; set +a
echo "Starting DataDealer (production mode) at http://localhost:${PORT:-5001}"
exec venv/bin/gunicorn "app:create_app()" --workers 1 --bind 127.0.0.1:"${PORT:-5001}" --timeout 120

#!/usr/bin/env bash
set -euo pipefail

# scripts/reset.sh: Stop all running OpsMate processes and clean runtime files
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "Resetting OpsMate environment..."

# 1. Stop OpsMate API
if [ -f "data/opsmate_api.pid" ]; then
    API_PID=$(cat data/opsmate_api.pid || true)
    if [ -n "$API_PID" ] && kill -0 "$API_PID" 2>/dev/null; then
        echo "Stopping OpsMate API (PID: $API_PID)..."
        kill "$API_PID" 2>/dev/null || true
    fi
    rm -f data/opsmate_api.pid
fi

# 2. Stop Demo Service using python helper to verify PID ownership
if [ -d ".venv" ]; then
    .venv/bin/python -c "
from pathlib import Path
from opsmate.actions.restart import stop_demo_service
stop_demo_service(Path('data/demo_service.pid'))
" 2>/dev/null || true
fi

# 3. Clean up database, flag files and logs if requested
rm -f data/*.pid data/*.flag
rm -f data/*.db data/*.db-wal data/*.db-shm
rm -f logs/*.log

echo "✓ Environment successfully stopped and reset."

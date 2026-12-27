#!/usr/bin/env bash
set -euo pipefail

# scripts/start.sh: Start Demo Service and OpsMate Control Plane API
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "=================================================="
echo " Starting OpsMate Environment                    "
echo "=================================================="

# Ensure virtualenv exists
if [ ! -d ".venv" ]; then
    echo "ERROR: Virtual environment (.venv) not found. Run 'make setup' first." >&2
    exit 1
fi

PYTHON=".venv/bin/python"
mkdir -p data logs

# 1. Start Demo Service on port 8001
echo "[1/2] Starting Controlled Demo Service on http://127.0.0.1:8001..."
"$PYTHON" -m opsmate.demo_service --host 127.0.0.1 --port 8001 --pid-file data/demo_service.pid > logs/demo_service.log 2>&1 &
DEMO_PID=$!
echo "      Demo Service started (PID: $DEMO_PID, recorded in data/demo_service.pid)"

# Wait for demo service to be healthy
echo "      Waiting for Demo Service health check..."
for i in {1..20}; do
    if curl -s -f http://127.0.0.1:8001/health > /dev/null 2>&1; then
        echo "      ✓ Demo Service is healthy!"
        break
    fi
    sleep 0.2
done

# 2. Start OpsMate Control Plane API (includes background monitor)
echo "[2/2] Starting OpsMate Control Plane API on http://127.0.0.1:8000..."
"$PYTHON" -m uvicorn opsmate.api:app --host 127.0.0.1 --port 8000 --log-level warning > logs/opsmate_api.log 2>&1 &
API_PID=$!
echo "$API_PID" > data/opsmate_api.pid
echo "      OpsMate API started (PID: $API_PID, recorded in data/opsmate_api.pid)"

# Wait for OpsMate API
echo "      Waiting for OpsMate API health check..."
for i in {1..20}; do
    if curl -s -f http://127.0.0.1:8000/health > /dev/null 2>&1; then
        echo "      ✓ OpsMate API is healthy!"
        break
    fi
    sleep 0.2
done

echo ""
echo "OpsMate is running!"
echo "  • Dashboard:    http://127.0.0.1:8000/dashboard"
echo "  • Demo Service: http://127.0.0.1:8001/health"
echo "  • OpsMate API:  http://127.0.0.1:8000/status"
echo "  • Incidents:    http://127.0.0.1:8000/incidents"
echo ""
echo "Next step: Run './scripts/break_service.sh' to trigger a simulated outage."

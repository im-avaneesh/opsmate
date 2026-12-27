#!/usr/bin/env bash
set -euo pipefail

# scripts/break_service.sh: Simulate outage on the Demo Service
MODE="${1:-error}"

if [ "$MODE" == "exit" ]; then
    echo "Simulating abrupt process crash (process exit) on Demo Service..."
    curl -s -X POST http://127.0.0.1:8001/break/exit || true
    echo ""
    echo "Demo service process terminated. Port 8001 is now closed."
elif [ "$MODE" == "persistent" ]; then
    echo "Simulating persistent failure on Demo Service (survives restart)..."
    curl -s -X POST "http://127.0.0.1:8001/break/persistent?reason=Persistent+configuration+corruption"
    echo ""
    echo "Demo service is now persistently failing (even after restart)."
else
    echo "Simulating 503 Service Unavailable on Demo Service..."
    curl -s -X POST "http://127.0.0.1:8001/break/error?reason=Simulated+database+pool+exhaustion"
    echo ""
    echo "Demo service is now returning HTTP 503."
fi

echo ""
echo "Current health probe:"
curl -i -s http://127.0.0.1:8001/health || echo "(Connection refused as expected)"
echo ""
echo "Wait ~6 seconds for the monitor to record 3 consecutive failures, then run:"
echo "  ./scripts/list_incidents.sh"

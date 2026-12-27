#!/usr/bin/env bash
set -euo pipefail

# scripts/list_incidents.sh: Inspect open and resolved incidents
echo "Fetching incidents from OpsMate API (http://127.0.0.1:8000/incidents)..."
curl -s http://127.0.0.1:8000/incidents | python3 -m json.tool || {
    echo "Failed to connect to OpsMate API. Is it running? (run ./scripts/start.sh)"
    exit 1
}

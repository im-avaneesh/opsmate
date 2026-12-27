#!/usr/bin/env bash
set -euo pipefail

# scripts/approve_incident.sh: Approve proposed remediation action
INCIDENT_ID="${1:-}"

if [ -z "$INCIDENT_ID" ]; then
    # Automatically pick the first incident in ACTION_PROPOSED
    INCIDENT_ID=$(curl -s "http://127.0.0.1:8000/incidents?state=ACTION_PROPOSED" | .venv/bin/python -c "
import sys, json
data = json.load(sys.stdin)
if data:
    print(data[0]['id'])
else:
    print('')
")
fi

if [ -z "$INCIDENT_ID" ]; then
    echo "No incident currently awaiting approval in state 'ACTION_PROPOSED'."
    echo "Check existing incidents with: ./scripts/list_incidents.sh"
    exit 1
fi

echo "Sending human approval for incident: $INCIDENT_ID"
curl -s -X POST "http://127.0.0.1:8000/incidents/$INCIDENT_ID/approve" \
    -H "Content-Type: application/json" \
    -d '{"approved_by": "human:operator", "notes": "Approved restart via CLI demo helper"}' | python3 -m json.tool

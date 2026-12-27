.PHONY: help setup test start dashboard break-error break-persistent break-exit incidents approve measure reset

help:
	@echo "OpsMate Commands:"
	@echo "  make setup            Initialize virtual environment & install requirements"
	@echo "  make test             Run full pytest test suite"
	@echo "  make start            Start Demo Service and OpsMate Control API"
	@echo "  make dashboard        Open Dashboard in default browser"
	@echo "  make break-error      Simulate 503 HTTP outage (fixed by restart)"
	@echo "  make break-persistent Simulate persistent corruption (restart fails verification)"
	@echo "  make break-exit       Simulate abrupt process crash on Demo Service"
	@echo "  make incidents        List all incidents via OpsMate API"
	@echo "  make approve          Approve the pending remediation action"
	@echo "  make measure          Measure fault-to-incident and approval-to-resolved timings"
	@echo "  make reset            Stop all processes and clear local database"

setup:
	/opt/homebrew/bin/python3.11 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt

test:
	.venv/bin/pytest -v

start:
	./scripts/start.sh

dashboard:
	open http://127.0.0.1:8000/dashboard

break-error:
	./scripts/break_service.sh error

break-persistent:
	./scripts/break_service.sh persistent

break-exit:
	./scripts/break_service.sh exit

incidents:
	./scripts/list_incidents.sh

approve:
	./scripts/approve_incident.sh

measure:
	.venv/bin/python scripts/measure.py

reset:
	./scripts/reset.sh

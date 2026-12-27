# OpsMate

> Local-first, rule-based incident detection and recovery prototype.  
> Flow: *Monitor → Detect → Propose (rule-based) → Approve → Execute → Verify → Audit*

OpsMate monitors a single controlled local web service (`demo_service` on `127.0.0.1:8001`), opens an incident after consecutive failed health probes, proposes the allowlisted `restart_demo_service` action using a fixed rule, waits for explicit human approval, checks a deterministic policy engine, restarts the verified process, verifies `/health`, and records every step in an append-only SQLite `audit_log`.

---

## 1. Prerequisites & Stack

- **OS:** macOS (Apple Silicon / Intel) or Linux
- **Python:** 3.10+ (CI runs Python 3.11; tested locally on Python 3.11.17)
- **Dependencies:** FastAPI, Uvicorn, Pydantic, psutil, httpx, pytest (pinned in [`requirements.txt`](requirements.txt))
- **Storage:** Standard-library `sqlite3` in WAL mode (`data/opsmate.db`)
- **UI:** Single-page HTML/CSS/vanilla JS dashboard served at `GET /dashboard` (no build step)

---

## 2. Setup & Tests

```bash
# Create virtual environment and install pinned dependencies
make setup
# Or manually:
# python3.11 -m venv .venv
# .venv/bin/pip install -r requirements.txt

# Run the automated test suite (isolated temp DB, PID file, fault flag, and free port)
make test
```

Running `make test` does not create or modify `data/opsmate.db`.

---

## 3. Running & Demoing OpsMate

### Step 1: Start the environment
```bash
make start
```
This starts:
- Demo Service on `http://127.0.0.1:8001` (`data/demo_service.pid`)
- OpsMate Control Plane API and background monitor on `http://127.0.0.1:8000` (`data/opsmate_api.pid`)
- Web dashboard on `http://127.0.0.1:8000/dashboard` (`make dashboard` opens it on macOS)

### Step 2: Successful recovery (transient HTTP 503 or process crash)
```bash
make break-error      # HTTP 503 (or use: make break-exit for abrupt process exit)
# Wait ~6s for 3 consecutive failed probes (2s interval)
make incidents        # Shows an incident in ACTION_PROPOSED
make approve          # Approves via POST /incidents/{id}/approve (or click Approve in /dashboard)
```
On approval, OpsMate synchronously evaluates the policy engine, restarts the verified demo service process, waits the `1.5s` grace period, and polls `GET /health` up to 4 times (`1.0s` apart). The first HTTP `200` marks the incident `RESOLVED`.

### Step 3: Failed recovery (persistent fault)
```bash
make reset
make start
make break-persistent # Writes data/demo_service_fault.flag so fault survives restart
# Wait ~6s for 3 consecutive failed probes
make incidents        # Shows an incident in ACTION_PROPOSED
make approve          # Restart runs, verification gets 503 x4 -> FAILED (never RESOLVED, no auto-retry)
```

### Step 4: Inspect an audit trail
```bash
curl -s http://127.0.0.1:8000/incidents/<INCIDENT_ID> | python3 -m json.tool
```

### Step 5: Stop and clean up
```bash
make reset
```
Stops the API and verified demo service processes and deletes runtime files in `data/` and `logs/`.

---

## 4. Configuration

Defaults are read from environment variables at import time in [`opsmate/config.py`](opsmate/config.py) (see [`.env.example`](.env.example)):

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `OPSMATE_API_HOST` | `127.0.0.1` | OpsMate API bind address |
| `OPSMATE_API_PORT` | `8000` | OpsMate API port |
| `OPSMATE_DB_PATH` | `data/opsmate.db` | SQLite database path |
| `DEMO_SERVICE_HOST` | `127.0.0.1` | Demo service bind address |
| `DEMO_SERVICE_PORT` | `8001` | Demo service port |
| `DEMO_SERVICE_PID_FILE` | `data/demo_service.pid` | Demo service PID file path |
| `DEMO_SERVICE_FAULT_FILE` | `data/demo_service_fault.flag` | Persistent fault marker path |
| `CHECK_INTERVAL_SECONDS` | `2.0` | Monitor sleep between probes |
| `PROBE_TIMEOUT_SECONDS` | `1.0` | HTTP health probe timeout |
| `CONSECUTIVE_FAILURES_THRESHOLD` | `3` | Consecutive failures to open an incident |
| `RESTART_GRACE_PERIOD_SECONDS` | `1.5` | Wait after restart before verification probes |
| `VERIFY_RETRIES` | `4` | Maximum verification probes |
| `VERIFY_INTERVAL_SECONDS` | `1.0` | Sleep between failed verification probes |

---

## 5. Timing Measurements

`make measure` runs [`scripts/measure.py`](scripts/measure.py) using temporary files, free localhost ports, the real FastAPI server and background monitor loop, and HTTP approvals (auto-approved for measurement only). Each fault type runs `n=20` trials with default settings, waiting for a healthy probe plus a random `0–2s` delay before injecting the fault.

Timings depend mainly on the `2s` probe interval, `3`-failure threshold, and `1.5s` grace period.

Real output from `make measure` (percentiles use linear interpolation on sorted values, measured with `time.monotonic()`):

```text
OpsMate Recovery Timing Measurement
  Settings: probe_interval=2.0s, threshold=3, grace_period=1.5s, verify_retries=4, verify_interval=1.0s
  Trials: n=20 per fault type (random 0-2s delay after healthy probe)
  Clock: time.monotonic()
  Percentiles: linear interpolation on sorted values

Process crash (/break/exit) (n=20):
  Successes: 20/20
  Failures:  0/20
  Fault -> incident opened:  median=5.23s, p95=6.12s
  Approval -> RESOLVED:      median=2.04s, p95=2.05s

HTTP 503 (/break/error) (n=20):
  Successes: 20/20
  Failures:  0/20
  Fault -> incident opened:  median=5.36s, p95=6.05s
  Approval -> RESOLVED:      median=2.23s, p95=2.28s
```

---

## 6. Known Limitations

- **One demo service:** Only a single hardcoded target (`demo_service`) and a single allowlisted action (`restart_demo_service`) exist.
- **Display-only host metrics:** CPU, memory, and disk usage from `psutil` are shown in `GET /status` and the dashboard only; they are not used for incident detection.
- **No authentication on approval:** `POST /incidents/{id}/approve`, `POST /incidents/{id}/reject`, and `/dashboard` accept unauthenticated local requests. Do not expose OpsMate publicly.
- **Blocking approval request:** `POST /incidents/{id}/approve` runs policy evaluation, restart, the grace-period sleep, and verification probes synchronously before returning.
- **Single-process execution lock:** `_EXECUTION_LOCK` is an in-memory `threading.Lock`, so it only coordinates within one OpsMate process. Run only one OpsMate instance.
- **Self-recovery leaves pending incidents open:** An incident already in `ACTION_PROPOSED` stays open awaiting approval or rejection even if the demo service becomes healthy again on its own.

---

## 7. Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): Components, schema, state machine, API endpoints, and design trade-offs.
- [`docs/SAFETY.md`](docs/SAFETY.md): Threat model, safety rules mapped to real tests (and uncovered gaps), and local isolation boundaries.
- [`docs/LEARNING.md`](docs/LEARNING.md): Plain-language explanations of the concepts used in OpsMate.

# OpsMate: System Architecture

> Local-first, rule-based incident detection and recovery prototype.  
> Flow: Monitor → Detect → Propose (rule-based) → Approve → Execute → Verify → Audit

---

## 1. High-Level Architecture Diagram

```mermaid
flowchart TD
    subgraph TargetSystem["Target Managed Environment"]
        DS["Demo Service\n(FastAPI :8001)\nGET /health\nPOST /break/*"]
        PID["data/demo_service.pid"]
        FLAG["data/demo_service_fault.flag\n(persistent fault only)"]
    end

    subgraph MonitoringLoop["Observability & Detection"]
        DET["IncidentDetector\n(opsmate/monitor.py)\nProbes GET /health, threshold N=3"]
        DET -->|"Polls GET /health"| DS
    end

    subgraph StateAndAudit["Persistence & State Machine"]
        DB[("SQLite WAL DB\n(data/opsmate.db)")]
        INC[("incidents table")]
        AUD[("audit_log table")]
        DB --- INC
        DB --- AUD
    end

    subgraph ControlPlane["OpsMate Control Plane"]
        API["OpsMate API\n(FastAPI :8000)\n+ /dashboard UI"]
        POL["PolicyEngine\n(Allowlist, Target, Approval Checks)"]
        EXEC["ActionExecutor\n(Runs Action -> Polls Health)"]
        REG["ACTION_REGISTRY\n('restart_demo_service')"]
    end

    subgraph HumanOperator["Human in the Loop"]
        OPERATOR(("Human Operator\n(Dashboard / CLI / cURL)"))
    end

    DET -->|"1. Open Incident"| INC
    DET -->|"1a. Log Detection"| AUD
    DET -->|"2. Rule-based Proposal"| INC
    DET -->|"2a. Log Proposal"| AUD

    OPERATOR -->|"3. POST /incidents/{id}/approve"| API
    API -->|"4. Transition state: APPROVED"| INC
    API -->|"4a. Log Approval"| AUD
    API -->|"5. Hand off to Executor"| EXEC

    EXEC -->|"6. Evaluate Policy"| POL
    POL -->|"Checks Registry & Target"| REG
    POL -->|"Records Decision"| AUD

    EXEC -->|"7. Execute restart (verified PID)"| DS
    EXEC -->|"Reads PID file"| PID
    EXEC -->|"8. Post-Action Health Verification"| DS
    EXEC -->|"9. Transition state: RESOLVED or FAILED"| INC
    EXEC -->|"10. Log Outcome"| AUD
```

---

## 2. Directory Structure

```text
Ops mate/
├── .github/workflows/
│   └── tests.yml             # GitHub Actions pytest workflow (Python 3.11)
├── .gitignore                # Git exclusions (venv, db, pid, logs, .env)
├── Makefile                  # Demo, test, and measurement targets
├── requirements.txt          # Pinned Python package dependencies
├── README.md                 # Setup, demo, known limitations, and timing measurements
├── docs/
│   ├── ARCHITECTURE.md       # Components, schema, state machine, API, trade-offs
│   ├── SAFETY.md             # Threat model and safety enforcement mapped to tests
│   ├── LEARNING.md           # Plain-language explanations of core concepts
│   └── images/               # Dashboard screenshots used in the README
├── opsmate/
│   ├── __init__.py
│   ├── config.py             # Config dataclass loaded from env vars at import time
│   ├── db.py                 # SQLite WAL connection and IncidentRepository
│   ├── models.py             # Pydantic models (Incident, AuditEntry, ProposedAction, etc.)
│   ├── state_machine.py      # IncidentState enum & transition rules
│   ├── demo_service.py       # Controlled localhost service to monitor
│   ├── monitor.py            # Health probing, threshold detection, rule-based proposal
│   ├── policy.py             # Deterministic PolicyEngine and single-process lock
│   ├── executor.py           # Action execution and post-action health verification
│   ├── api.py                # FastAPI server, startup recovery, dashboard route
│   ├── static/
│   │   └── index.html        # Single-page HTML/CSS/vanilla JS dashboard
│   └── actions/
│       ├── __init__.py
│       ├── registry.py       # Allowlisted action mapping (ACTION_REGISTRY)
│       └── restart.py        # Safe process stop/start/restart implementation
├── scripts/
│   ├── start.sh              # Start demo service & OpsMate API
│   ├── break_service.sh      # Simulate outage (503, persistent 503, or process exit)
│   ├── list_incidents.sh     # Inspect incidents via API
│   ├── approve_incident.sh   # Send approval to API
│   ├── measure.py            # Measure crash and HTTP 503 timings over 20 runs each
│   └── reset.sh              # Stop processes and clear local runtime files
└── tests/
    ├── __init__.py
    ├── conftest.py           # Sets temp DB/PID/fault paths and free port before opsmate imports
    ├── test_state_machine.py # State transition validity tests
    ├── test_policy.py        # Allowlist, approval, target, and identifier checks
    ├── test_detection.py     # Threshold, anti-flapping, one-incident-per-outage rules
    ├── test_executor.py      # Verified execution, failed verification, and crash paths
    ├── test_failed_recovery.py # Persistent fault fails verification end to end
    ├── test_process_ownership.py # Process identity, UID, metadata failure, refusal to signal
    ├── test_api.py           # API endpoints, dashboard routes, startup interruption recovery
    └── test_integration.py   # Real subprocess lifecycle and second-crash zombie recovery
```

---

## 3. Database Schema (SQLite)

OpsMate uses Python's standard library `sqlite3` with `PRAGMA journal_mode=WAL;`, `PRAGMA foreign_keys=ON;`, and `PRAGMA busy_timeout=5000;`. Writes run inside explicit `BEGIN IMMEDIATE;` / `COMMIT;` / `ROLLBACK;` transactions.

### Table: `incidents`

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | TEXT | PRIMARY KEY | Generated incident ID (e.g. `inc-a1b2c3d4`) |
| `service_name` | TEXT | NOT NULL | Target service identifier (`demo_service`) |
| `state` | TEXT | NOT NULL | Current `IncidentState` value |
| `failure_count` | INTEGER | NOT NULL | Consecutive failures that triggered the incident |
| `error_details` | TEXT | NOT NULL | Last observed probe error (e.g. `HTTP status 503`) |
| `proposed_action` | TEXT | NULL | JSON-serialized `ProposedAction` |
| `approved_by` | TEXT | NULL | Operator identity supplied to `/approve` |
| `approved_at` | TEXT | NULL | ISO-8601 UTC timestamp of approval |
| `execution_result` | TEXT | NULL | JSON-serialized `ExecutionResult` |
| `verification_result` | TEXT | NULL | JSON-serialized `VerificationResult` |
| `created_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp when incident was opened |
| `updated_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp of last state transition |

### Table: `audit_log`

Append-only by application code (`IncidentRepository` exposes only `append_audit_log` and `get_audit_trail`; there are no database triggers or cryptographic hashes preventing direct SQLite edits).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Sequential event ID |
| `incident_id` | TEXT | NOT NULL, REFERENCES `incidents(id)` ON DELETE CASCADE | Associated incident |
| `timestamp` | TEXT | NOT NULL | ISO-8601 UTC timestamp of event |
| `event_type` | TEXT | NOT NULL | e.g. `INCIDENT_DETECTED`, `ACTION_PROPOSED`, `ACTION_APPROVED`, `ACTION_REJECTED`, `POLICY_EVALUATED`, `EXECUTION_STARTED`, `EXECUTION_COMPLETED`, `VERIFICATION_PASSED`, `VERIFICATION_FAILED`, `INCIDENT_RESOLVED`, `INCIDENT_FAILED`, `INCIDENT_INTERRUPTED` |
| `actor` | TEXT | NOT NULL | e.g. `system:detector`, `system:triage`, `system:policy`, `system:executor`, `system:startup`, or the `approved_by`/`rejected_by` string |
| `details` | TEXT | NOT NULL | JSON string with context, parameters, or results |

---

## 4. Incident State Machine

Transitions must follow `ALLOWED_TRANSITIONS` in `opsmate/state_machine.py`. Any other transition raises `InvalidStateTransitionError`.

```mermaid
stateDiagram-v2
    [*] --> OPEN: Consecutive failure threshold reached
    OPEN --> ACTION_PROPOSED: Rule-based proposal attached
    ACTION_PROPOSED --> APPROVED: POST /incidents/{id}/approve
    ACTION_PROPOSED --> REJECTED: POST /incidents/{id}/reject
    APPROVED --> EXECUTING: Policy Engine allows execution
    APPROVED --> FAILED: Policy Engine denies OR interrupted on startup
    EXECUTING --> VERIFYING: Action handler returns success
    EXECUTING --> FAILED: Action handler fails/crashes OR interrupted on startup
    VERIFYING --> RESOLVED: First HTTP 200 verification probe
    VERIFYING --> FAILED: No HTTP 200 within retry window OR interrupted on startup
    VERIFYING --> ESCALATED: Allowed by state machine (unused by executor)
    REJECTED --> [*]
    RESOLVED --> [*]
    FAILED --> [*]
    ESCALATED --> [*]
```

*Note:* `ESCALATED` is defined in `ALLOWED_TRANSITIONS` and `TERMINAL_STATES`, though `ActionExecutor` currently transitions failed verification only to `FAILED`.

### Active vs. Terminal States
- **Active:** `OPEN`, `ACTION_PROPOSED`, `APPROVED`, `EXECUTING`, `VERIFYING`
- **Terminal:** `RESOLVED`, `REJECTED`, `FAILED`, `ESCALATED`

---

## 5. Key Design Decisions & Trade-Offs

- **Background monitoring thread vs. external worker:** `opsmate/api.py`'s `lifespan()` launches `run_monitor_loop` in a daemon thread after recovering any interrupted incidents (`opsmate/monitor.py` can also be invoked standalone). This avoids a separate queue or broker (no Redis/Celery).
- **SQLite WAL vs. separate database server:** `data/opsmate.db` with WAL mode lets the API thread, monitor thread, and CLI inspections read/write safely on local disk with no external daemon.
- **One incident per outage:** `IncidentDetector` tracks `_last_incident_id` in memory. After `FAILED` or `REJECTED`, continued failed probes in the same outage do not open another incident until a healthy probe arrives. If the last incident becomes `RESOLVED`, the next failed probe clears `_last_incident_id` and resets `consecutive_failures` to `1`, so `threshold` (default 3) new consecutive failures are required before opening a new incident.
- **Startup recovery for interrupted incidents:** On API startup (before the monitor thread starts), `recover_interrupted_incidents()` transitions any incident left in `APPROVED`, `EXECUTING`, or `VERIFYING` to `FAILED` and logs `INCIDENT_INTERRUPTED`. It never re-runs a restart automatically and leaves `ACTION_PROPOSED` untouched.
- **Synchronous approval endpoint:** `POST /incidents/{id}/approve` runs policy evaluation, restart execution, grace-period sleep, and verification probes inline before returning the final incident (`RESOLVED` or `FAILED`). There is no separate execute endpoint.
- **Zombie handling on process stop:** When a child process started by OpsMate crashes on its own without its `Popen` handle being reaped, it stays in the process table as a zombie. `stop_demo_service()` checks `proc.status() == psutil.STATUS_ZOMBIE` (and catches `NoSuchProcess`/`ZombieProcess`) before calling `is_demo_service_process()`, treating zombies as already dead (no signal sent, PID file removed). All live processes still go through full identity and UID verification.
- **Persistent fault simulation:** `POST /break/persistent` writes `data/demo_service_fault.flag` (override via `DEMO_SERVICE_FAULT_FILE` or `--fault-file`). `demo_service.py` checks this flag on every `/health` request so a restart does not clear it, letting you verify the `FAILED` path deterministically.
- **Rule-based proposals inside `monitor.py`:** `IncidentDetector.check_and_detect()` creates the `ProposedAction` directly using a fixed rule (unhealthy service → `restart_demo_service`). There is no separate triage module.
- **Host metrics display-only:** `get_system_metrics()` collects CPU, memory, and disk usage via `psutil` for `GET /status` and the dashboard. Detection uses only HTTP `/health` probes.
- **Single-page dashboard:** `opsmate/static/index.html` is served directly by FastAPI at `GET /dashboard` (`GET /` redirects there) with no frontend build step or extra Python dependencies. It polls `/status` and `/incidents` every 2.5 seconds, with pause/resume and manual refresh controls.

---

## 6. API Endpoints

### OpsMate Control Plane API (default `127.0.0.1:8000`)

| Method | Path | Request Body / Query | Response Status | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/` | None | 307 Redirect | Redirects to `/dashboard` |
| `GET` | `/dashboard` | None | 200 OK / 404 | Serves `opsmate/static/index.html` |
| `GET` | `/health` | None | 200 OK | OpsMate API health check |
| `GET` | `/status` | None | 200 OK | Live demo-service probe, active incident count (0 or 1), and host CPU/memory/disk metrics |
| `GET` | `/incidents` | Optional `?state=<IncidentState>` | 200 OK | List incidents, newest first |
| `GET` | `/incidents/{id}` | None | 200 OK / 404 | Get incident and chronological `audit_trail` |
| `POST` | `/incidents/{id}/approve` | `{"approved_by": "...", "notes": "..."}` | 200 OK / 400 / 404 / 409 | Approves an `ACTION_PROPOSED` incident, evaluates policy, runs restart, verifies recovery, and returns updated incident + audit trail |
| `POST` | `/incidents/{id}/reject` | `{"rejected_by": "...", "reason": "..."}` | 200 OK / 400 / 404 / 409 | Rejects an `ACTION_PROPOSED` incident as `REJECTED` without executing anything |

### Controlled Demo Service (default `127.0.0.1:8001`)

Enforces `--host` in `("127.0.0.1", "localhost")`.

| Method | Path | Query | Response Status | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | None | 200 OK / 503 | Returns healthy or unhealthy JSON |
| `POST` | `/break/error` | `?reason=...` | 200 OK | Sets in-memory unhealthy flag (cleared by restart) |
| `POST` | `/break/persistent` | `?reason=...` | 200 OK | Writes fault flag file (survives restart) |
| `POST` | `/break/exit` | None | 200 OK | Schedules `os._exit(1)` after 0.1s |
| `POST` | `/recover` | None | 200 OK | Clears in-memory unhealthy state and deletes fault flag file |

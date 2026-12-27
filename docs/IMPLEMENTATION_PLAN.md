# OpsMate: Implementation Plan

> Local-First AIOps Prototype: Monitor → Detect → Investigate → Propose → Approve → Execute → Verify → Audit  
> **Core Principle:** The LLM proposes; a deterministic policy engine decides. The LLM never has shell access and never executes arbitrary commands.

---

## 1. Project Status Tracker

| Component / Feature | Status | Notes |
| :--- | :--- | :--- |
| **Step 0: Workspace & Environment Inspection** | **TESTED** | macOS Darwin arm64, Python 3.11.17 installed & verified. |
| **Step 1: Documentation & Safety Specifications** | **TESTED** | Architecture, Safety, Implementation Plan, and Learning docs created. |
| **M1.A: Dedicated Demo Service** | **TESTED** | FastAPI localhost microservice with `/health`, `/break/error`, `/break/exit`. |
| **M1.B: Monitoring & Consecutive Failure Detection** | **TESTED** | Periodic health checker with configurable threshold (N=3) & anti-flapping. |
| **M1.C: SQLite Schema & Strict State Machine** | **TESTED** | `incidents` & append-only `audit_log`, explicit transitions. |
| **M1.D: Action Registry & Deterministic Policy Engine** | **TESTED** | Allowlist (`restart_demo_service`), PID ownership validation, no `shell=True`. |
| **M1.E: Explicit Human Approval API** | **TESTED** | `POST /incidents/{id}/approve` & `POST /incidents/{id}/reject`. |
| **M1.F: Execution & Post-Action Health Verification** | **TESTED** | Grace period, verification retries; strictly marks `RESOLVED` or `FAILED`. |
| **M1.G: FastAPI OpsMate Management Server** | **TESTED** | Incidents, audit trails, system status endpoints. |
| **M1.H: Demo CLI Tooling & Repeatable Scripts** | **TESTED** | Shell scripts (`start`, `break`, `list`, `approve`, `reset`) + Makefile. |
| **Milestone 2: Runbooks, TF-IDF Retrieval, LLM Proposal** | **PLANNED** | Markdown runbooks, vector/TF-IDF retrieval, Gemini with deterministic fallback. |
| **Milestone 3: Streamlit Interactive Operations Dashboard** | **PLANNED** | Live health, incidents view, one-click human approval UI. |
| **Milestone 4: Chaos Scenarios, Polish & Hardening** | **PLANNED** | Memory leaks, partial disk fill, simulated network latency. |

*(Legend: **PLANNED** = scoped; **IMPLEMENTED-UNTESTED** = code written; **TESTED** = verified by automated pytest suite and manual run)*

---

## 2. Key Architectural Decisions & Trade-Offs

### 2.1 Sync vs. Async Monitoring Loop
- **Decision:** The monitor uses a dedicated lightweight background loop (runnable either as an `asyncio` task in the FastAPI lifespan or as a standalone CLI worker process `python -m opsmate.monitor`). Network probes use `httpx` with strict connect/read timeouts (default 1.0s).
- **Trade-off:** Running async network I/O prevents probe timeouts from blocking other server operations, while SQLite interactions are kept brief and transactional. Using a standalone process or lifespan task decouples health polling from incoming user HTTP requests.
- **Why this is simplest:** No external message brokers (Redis, RabbitMQ, Celery) are needed. SQLite handles concurrent access smoothly with WAL mode enabled.

### 2.2 Shared State between Monitor and API
- **Decision:** SQLite database (`data/opsmate.db`) configured with Write-Ahead Logging (`PRAGMA journal_mode=WAL;`) is the single source of truth for both the monitor and the API.
- **Trade-off:** In-memory shared state across processes is brittle and does not survive restarts. By storing all incident records, state transitions, and audit logs in SQLite, any process (API, CLI, monitor) observes the exact same state without complex IPC.
- **Anti-Flapping State:** Consecutive failure counts are tracked during active polling cycles and reset upon a successful `200 OK` or incident resolution.

### 2.3 Safe Process Management for the Demo Service
- **Decision:** OpsMate controls **only** the process it launches itself.
- **Enforcement:**
  1. The demo service is launched via `subprocess.Popen` using explicit argument lists (e.g. `[sys.executable, "-m", "opsmate.demo_service", "--port", "8001"]`). **`shell=True` is strictly forbidden.**
  2. The process PID is written to a designated PID file (`data/demo_service.pid`).
  3. Before sending any signal (`SIGTERM` or `SIGKILL`), the `restart_demo_service` action inspects `psutil.Process(pid)`. It verifies:
     - The process exists.
     - The process command-line contains `opsmate.demo_service`.
     - The process owner matches the current user.
  4. If a PID has been recycled by the OS and belongs to another program, OpsMate immediately aborts and logs a security violation.

### 2.4 Human Approval Representation
- **Decision:** Approval is modeled as a mandatory state transition in the database:
  - Detection/Rule generates a validated `ProposedAction` -> Incident state becomes `ACTION_PROPOSED`.
  - An operator must explicitly invoke `POST /incidents/{id}/approve` (or `/reject`).
  - Approval updates `state = 'APPROVED'`, records `approved_by` and `approved_at`, and appends an immutable record to the `audit_log`.
  - The policy engine validates this approval stamp before allowing execution. Nothing executes in `OPEN` or `ACTION_PROPOSED` states.

---

## 3. Milestone 1 Task Breakdown

1. **Environment & Dependencies:**
   - Initialize `.venv` with Python 3.11.
   - Create pinned `requirements.txt` (`fastapi`, `uvicorn`, `psutil`, `httpx`, `pytest`, `pydantic`).
   - Create `.env.example` and `.gitignore`.
2. **Database & State Machine:**
   - `opsmate/db.py`: SQLite connection factory with WAL mode, table creation (`incidents`, `audit_log`).
   - `opsmate/state_machine.py`: Explicit state enum and permitted transition validator.
   - `opsmate/models.py`: Pydantic models for incident payloads, audit entries, and action proposals.
3. **Demo Service:**
   - `opsmate/demo_service.py`: Minimal FastAPI service on localhost.
   - Endpoints: `GET /health`, `POST /break/error` (makes `/health` return 503), `POST /break/exit` (abrupt process termination), `POST /recover` (resets to 200).
4. **Action Registry & Deterministic Policy Engine:**
   - `opsmate/actions/registry.py`: Allowlisted action table mapping action IDs to concrete Python functions.
   - `opsmate/actions/restart.py`: Process-verified demo service restart handler.
   - `opsmate/policy.py`: Deterministic policy evaluator (`allow` vs `deny`) enforcing allowlist, target validation, approval status, and single-execution constraint.
5. **Execution & Verification Loop:**
   - `opsmate/executor.py`: Orchestrates policy evaluation -> execution -> verification retries -> state transition (`RESOLVED` or `FAILED`).
6. **Monitoring & Incident Detector:**
   - `opsmate/monitor.py`: Periodic probe of `/health`. Tracks consecutive failures, opens incident at threshold $N=3$, avoids duplicate open incidents.
7. **FastAPI Management API:**
   - `opsmate/api.py`: REST endpoints for incidents list, detail with audit trail, approve, reject, system status.
8. **Automated Pytest Suite:**
   - Test suites for detection, state machine, policy engine, API approval, execution/verification paths, and clean process teardown.
9. **Demo Scripts & Verification:**
   - CLI scripts in `scripts/` to run the end-to-end slice and verify zero orphaned processes.

---

## 4. Assumptions & Scope Guardrails

- **Localhost Only:** All services bind strictly to `127.0.0.1`.
- **Zero Shell Commands:** No dynamic shell command construction or execution.
- **No LLM in Milestone 1:** Remediation proposals are deterministically generated by an automated triage rule, outputting the exact schema that Milestone 2's LLM will produce.
- **Single Permitted Action:** Exactly one remediation action in M1: `restart_demo_service`.

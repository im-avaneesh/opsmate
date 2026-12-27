# OpsMate: System Architecture

> Local-First AIOps Prototype  
> Core Architectural Pattern: Propose → Verify Policy → Explicit Approval → Execute → Post-Verification → Audit

---

## 1. High-Level Architecture Diagram

```mermaid
flowchart TD
    subgraph TargetSystem["Target Managed Environment"]
        DS["Demo Service\n(FastAPI :8001)\nGET /health\nPOST /break/*"]
        PID["data/demo_service.pid"]
    end

    subgraph MonitoringLoop["Observability & Detection"]
        HC["Health Checker\n(Timeout & Error Aware)"]
        DET["Incident Detector\n(Sustained Threshold N=3)"]
        HC -->|"Polls GET /health"| DS
        HC -->|"Feeds probe result"| DET
    end

    subgraph StateAndAudit["Persistence & State Machine"]
        DB[("SQLite WAL DB\n(data/opsmate.db)")]
        INC[("incidents table")]
        AUD[("audit_log table")]
        DB --- INC
        DB --- AUD
    end

    subgraph ControlPlane["OpsMate Control Plane"]
        API["OpsMate API\n(FastAPI :8000)"]
        TRIAGE["Rule Triage Engine\n(Generates ProposedAction)"]
        POL["Deterministic Policy Engine\n(Allowlist, Target, Approval Checks)"]
        EXEC["Action Executor & Verifier\n(Runs Action -> Polls Health)"]
        REG["Action Registry\n('restart_demo_service')"]
    end

    subgraph HumanOperator["Human in the Loop"]
        OPERATOR(("Human Operator\n(Browser / CLI / cURL)"))
    end

    DET -->|"1. Open Incident"| INC
    DET -->|"1a. Log Detection"| AUD
    DET -->|"Triggers Triage"| TRIAGE
    TRIAGE -->|"2. Propose Action"| INC
    TRIAGE -->|"2a. Log Proposal"| AUD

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
├── .env.example              # Template configuration variables
├── .gitignore                # Git exclusions (venv, db, pid, logs)
├── Makefile                  # Demo convenience targets
├── requirements.txt          # Pinned Python package dependencies
├── README.md                 # Setup guide and demo walkthrough
├── docs/
│   ├── ARCHITECTURE.md       # Component breakdown, schema, data flow
│   ├── IMPLEMENTATION_PLAN.md# Milestones and progress tracker
│   ├── SAFETY.md             # Threat model and safety enforcement
│   └── LEARNING.md           # Educational primer for interview prep
├── opsmate/
│   ├── __init__.py
│   ├── config.py             # Config settings via dataclass / env
│   ├── db.py                 # SQLite WAL connection and migration helpers
│   ├── models.py             # Pydantic models (Incident, AuditEntry, Action)
│   ├── state_machine.py      # Incident state enum & transition rules
│   ├── demo_service.py       # Controlled localhost service to be monitored
│   ├── monitor.py            # Health probe loop and threshold detector
│   ├── policy.py             # Deterministic policy engine
│   ├── executor.py           # Action execution and post-verification logic
│   ├── api.py                # OpsMate FastAPI server
│   └── actions/
│       ├── __init__.py
│       ├── registry.py       # Allowlisted action mapping
│       └── restart.py        # Safe process restart implementation
├── scripts/
│   ├── start.sh              # Start demo service & OpsMate
│   ├── break_service.sh      # Simulate outage (503 or process crash)
│   ├── list_incidents.sh     # Inspect open incidents via API
│   ├── approve_incident.sh   # Send human approval to API
│   └── reset.sh              # Stop processes and clean up database
└── tests/
    ├── __init__.py
    ├── conftest.py           # Shared test fixtures (isolated SQLite, mocks)
    ├── test_state_machine.py # State transition validity tests
    ├── test_policy.py        # Allowlist, approval & target validation tests
    ├── test_detection.py     # Threshold, anti-flapping, duplicate prevention
    ├── test_executor.py      # Verified execution & post-verification paths
    ├── test_api.py           # API endpoint integration tests
    └── test_integration.py   # Full vertical slice with real process lifecycle
```

---

## 3. Database Schema (SQLite)

We use Python's standard library `sqlite3` configured with `PRAGMA journal_mode=WAL;` and foreign keys enabled.

### Table: `incidents`
Tracks the lifecycle of detected operational failures.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | TEXT | PRIMARY KEY | Unique UUID string (e.g. `inc-20261024-abcd`) |
| `service_name` | TEXT | NOT NULL | Target service identifier (e.g. `demo_service`) |
| `state` | TEXT | NOT NULL | Current state (must follow State Machine) |
| `failure_count` | INTEGER | NOT NULL | Number of consecutive failures that triggered it |
| `error_details` | TEXT | NOT NULL | Description of the observed error (e.g. `HTTP 503` or `ConnectionRefused`) |
| `proposed_action` | TEXT | NULL | JSON string representation of `ProposedAction` |
| `approved_by` | TEXT | NULL | Identity of human approver (e.g. `human:operator`) |
| `approved_at` | TEXT | NULL | ISO-8601 timestamp of human approval |
| `execution_result` | TEXT | NULL | JSON string recording exit code, stdout, stderr, or error message |
| `verification_result` | TEXT | NULL | JSON string recording post-action health verification probes |
| `created_at` | TEXT | NOT NULL | ISO-8601 timestamp when incident was detected |
| `updated_at` | TEXT | NOT NULL | ISO-8601 timestamp of last state transition |

### Table: `audit_log`
Immutable, append-only ledger of every critical system and human event.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Sequential event ID |
| `incident_id` | TEXT | REFERENCES `incidents(id)` | Associated incident |
| `timestamp` | TEXT | NOT NULL | ISO-8601 timestamp of event |
| `event_type` | TEXT | NOT NULL | Event classification (e.g. `INCIDENT_DETECTED`, `ACTION_PROPOSED`, `POLICY_EVALUATED`, `ACTION_APPROVED`, `EXECUTION_STARTED`, `EXECUTION_COMPLETED`, `VERIFICATION_PASSED`, `INCIDENT_RESOLVED`) |
| `actor` | TEXT | NOT NULL | Who triggered the event (`system:detector`, `system:triage`, `system:policy`, `human:operator`, `system:executor`) |
| `details` | TEXT | NOT NULL | JSON string containing context, reason, parameters, and results |

---

## 4. Incident State Machine

Transitions must strictly obey the following graph. Any transition not explicitly listed is rejected with an `InvalidStateTransitionError`.

```mermaid
stateDiagram-v2
    [*] --> OPEN: Consecutive failure threshold reached
    OPEN --> ACTION_PROPOSED: Triage rule creates proposal
    ACTION_PROPOSED --> APPROVED: Human calls POST /incidents/{id}/approve
    ACTION_PROPOSED --> REJECTED: Human calls POST /incidents/{id}/reject
    APPROVED --> EXECUTING: Policy Engine allows execution
    APPROVED --> FAILED: Policy Engine denies execution
    EXECUTING --> VERIFYING: Action script completes
    EXECUTING --> FAILED: Action execution raises fatal error
    VERIFYING --> RESOLVED: Post-verification probes pass (200 OK)
    VERIFYING --> FAILED: Post-verification probes fail after retries
    VERIFYING --> ESCALATED: Consecutive failed remediations
    REJECTED --> [*]
    RESOLVED --> [*]
    FAILED --> [*]
    ESCALATED --> [*]
```

### Allowed Transitions Map:
- `OPEN` → `ACTION_PROPOSED`
- `ACTION_PROPOSED` → `APPROVED`, `REJECTED`
- `APPROVED` → `EXECUTING`, `FAILED`
- `EXECUTING` → `VERIFYING`, `FAILED`
- `VERIFYING` → `RESOLVED`, `FAILED`, `ESCALATED`

---

## 5. API Endpoints Specification

### OpsMate Control Plane API (Port 8000)
All endpoints return JSON and use standard HTTP status codes.

| Method | Path | Request Body | Response Status | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | None | 200 OK | OpsMate server health check |
| `GET` | `/status` | None | 200 OK | Current status of OpsMate, monitored targets, and host metrics |
| `GET` | `/incidents` | Optional query params: `?state=...` | 200 OK | List incidents (most recent first) |
| `GET` | `/incidents/{id}` | None | 200 OK / 404 | Get incident details including the full chronologically ordered audit trail |
| `POST` | `/incidents/{id}/approve` | `{"approved_by": "operator", "notes": "Approved restart"}` | 200 OK / 400 / 404 / 409 | Human approval of proposed action. Transitions state to `APPROVED`, performs policy check, executes remediation, verifies health, and returns updated incident |
| `POST` | `/incidents/{id}/reject` | `{"rejected_by": "operator", "reason": "Not authorized"}` | 200 OK / 400 / 404 | Rejects proposed action and closes incident as `REJECTED` |

*Note: In Milestone 1, `POST /incidents/{id}/approve` synchronously evaluates policy, dispatches the approved action, and verifies recovery before returning the final state (`RESOLVED` or `FAILED`). There is no separate unapproved execution endpoint.*

### Controlled Demo Service Endpoints (Port 8001)
| Method | Path | Request Body / Query | Response Status | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | None | 200 OK / 503 | Service health check |
| `POST` | `/break/error` | `?reason=...` | 200 OK | Simulates transient 503 error (cleared on restart) |
| `POST` | `/break/persistent` | `?reason=...` | 200 OK | Simulates persistent failure via flag file (survives restart) |
| `POST` | `/break/exit` | None | 200 OK | Simulates abrupt process crash (`os._exit(1)`) |
| `POST` | `/recover` | None | 200 OK | Clears in-memory error and persistent flag |

---

## 6. Forward Compatibility with Future Milestones

- **Milestone 2 (Runbooks & LLM Proposal):**  
  The `opsmate/triage.py` module defines a clean protocol: `propose_action(incident: Incident) -> ProposedAction`. In Milestone 1, this is a deterministic rule. In Milestone 2, this protocol will be satisfied by an LLM-assisted investigator reading Markdown runbooks via TF-IDF search, outputting the exact same validated `ProposedAction` schema without altering the policy engine or executor.
- **Milestone 3 (Streamlit Dashboard):**  
  The Streamlit app will simply act as a graphical client to the `/incidents`, `/status`, and `/approve` REST endpoints defined here.
- **Milestone 4 (Hardening & Chaos):**  
  Fault injection scripts will target `/break/*` endpoints or process signals without altering the safety boundaries of OpsMate.

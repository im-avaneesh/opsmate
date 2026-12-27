# OpsMate

> **Local-First AIOps Prototype**  
> *Monitor → Detect → Investigate → Propose → Approve → Execute → Verify → Audit*  
> **Core Architectural Principle:** The LLM proposes; a deterministic policy engine decides. The LLM never has shell access and never executes arbitrary commands.

---

## 1. Prerequisites & Stack

- **OS:** macOS (Apple Silicon / Intel) or Linux
- **Python:** 3.10+ (Tested on Python 3.11.17)
- **Core Dependencies:** FastAPI, Uvicorn, SQLite3 (stdlib WAL mode), psutil, httpx, pytest, pydantic.
- **Safety Boundary:** All services bind strictly to `127.0.0.1`. No arbitrary shell commands, no `shell=True`, no dynamic command strings.

---

## 2. Quick Setup

```bash
# 1. Create virtual environment and install pinned dependencies
make setup
# Or manually:
# /opt/homebrew/bin/python3.11 -m venv .venv
# .venv/bin/pip install -r requirements.txt

# 2. Run the automated test suite (23 tests covering all safety & lifecycle rules)
make test
```

---

## 3. How to Demo Milestone 1 (Step-by-Step)

This demo demonstrates the full vertical slice:
`Demo service broken → OpsMate detects it → Incident opened → Action proposed → Human approves → Policy engine verifies → Restart executes → Health verified → Incident RESOLVED → Audit log complete`.

### Step 1: Start the Environment
In your terminal, start the demo service and OpsMate control plane:

```bash
make start
```
*Output:*
- Controlled Demo Service starts on `http://127.0.0.1:8001` (PID recorded in `data/demo_service.pid`).
- OpsMate API starts on `http://127.0.0.1:8000`.
- Background monitoring thread begins polling `GET http://127.0.0.1:8001/health`.

### Step 2: Break the Demo Service
Simulate an outage by forcing the service to return HTTP 503 (or use `make break-exit` for process crash):

```bash
make break-error
```

Check the health probe directly:
```bash
curl -i http://127.0.0.1:8001/health
# Returns: HTTP/1.1 503 Service Unavailable
```

### Step 3: Observe Incident Detection & Action Proposal
Wait ~6 seconds (3 consecutive failure probes spaced at 2s intervals):

```bash
make incidents
```
*Output:* You will see an open incident in state `ACTION_PROPOSED`:
```json
[
  {
    "id": "inc-a1b2c3d4",
    "service_name": "demo_service",
    "state": "ACTION_PROPOSED",
    "failure_count": 3,
    "error_details": "HTTP status 503",
    "proposed_action": {
      "action_id": "restart_demo_service",
      "target": "demo_service",
      "reason": "Target 'demo_service' failed 3 consecutive health probes..."
    },
    "approved_by": null,
    "execution_result": null
  }
]
```
Notice: **Nothing executes automatically.** The system is paused awaiting human approval.

### Step 4: Grant Human Approval
Approve the remediation action via the API:

```bash
make approve
```

*What happens under the hood in seconds:*
1. State machine transitions incident to `APPROVED` with `approved_by: "human:operator"`.
2. Deterministic **Policy Engine** evaluates the proposal:
   - Validates `restart_demo_service` is in the hardcoded allowlist.
   - Validates target matches `demo_service`.
   - Validates human approval is present.
   - Validates single-execution invariant.
3. State transitions to `EXECUTING`.
4. Executor inspects PID in `data/demo_service.pid`, confirms process belongs to `opsmate.demo_service`, terminates it, and spawns a fresh demo service subprocess.
5. State transitions to `VERIFYING`.
6. Executor polls `GET http://127.0.0.1:8001/health` with retries.
7. Service responds 200 OK! State transitions to `RESOLVED`.
8. Complete audit record written to `audit_log`.

### Step 5: Verify the Audit Trail
Inspect the complete incident audit trail via the REST API:

```bash
curl -s http://127.0.0.1:8000/incidents | python3 -m json.tool
```

You will see:
- State: `RESOLVED`
- `execution_result.success: true` (with new PID)
- `verification_result.verified_healthy: true`

To see the detailed chronological audit trail:
```bash
curl -s http://127.0.0.1:8000/incidents/<INCIDENT_ID> | python3 -m json.tool
```

The audit trail includes:
1. `INCIDENT_DETECTED` (Actor: `system:detector`)
2. `ACTION_PROPOSED` (Actor: `system:triage`)
3. `ACTION_APPROVED` (Actor: `human:operator`)
4. `POLICY_EVALUATED` (Actor: `system:policy`, Decision: `ALLOW`)
5. `EXECUTION_STARTED` (Actor: `system:executor`)
6. `EXECUTION_COMPLETED` (Actor: `system:executor`)
7. `VERIFICATION_PASSED` (Actor: `system:executor`)
8. `INCIDENT_RESOLVED` (Actor: `system:executor`)

### Step 6: Clean Reset
When finished with the demo, tear down all processes and reset:

```bash
make reset
```
This stops the API server, verifies demo service termination, removes PID files, and clears runtime databases.

---

## 4. Demonstrating Both Recovery Outcomes (Success & Failure)

OpsMate supports live demonstration of both the happy path and the failed recovery path.

### Scenario A: Successful Recovery Path (Transient Failure)
```bash
make reset
make start
make break-error       # Triggers transient 503 error
# Wait ~6 seconds for 3 consecutive failure probes
make incidents         # Shows incident in ACTION_PROPOSED
make approve           # Policy check -> restart -> verification passes -> RESOLVED
make reset             # Clean teardown
```

### Scenario B: Failed Recovery Path (Persistent Outage)
If a service has a persistent fault (e.g. invalid config or missing database) so that restarting does not fix it:
```bash
make reset
make start
make break-persistent  # Sets persistent fault flag that survives restart
# Wait ~6 seconds for 3 consecutive failure probes
make incidents         # Shows incident in ACTION_PROPOSED
make approve           # Policy check -> restart -> verification FAILS -> FAILED
# Notice: Incident transitions strictly to FAILED (never RESOLVED), no auto-retry loop!
curl -s http://127.0.0.1:8000/incidents | python3 -m json.tool
make reset             # Clean teardown
```

---

## 5. Project Documentation Directory

- [`PRD.md`](PRD.md): Product requirements document.
- [`Architecture.md`](Architecture.md) / [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): System architecture, components, SQLite WAL schema, state machine diagrams.
- [`Rules.md`](Rules.md) / [`docs/SAFETY.md`](docs/SAFETY.md): Threat model, allowlisted action design, PID safety checks, security rules.
- [`Phases.md`](Phases.md) / [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md): Milestone roadmap and status tracker.
- [`Design.md`](Design.md): Design patterns, structural decisions, and trade-offs.
- [`Memory.md`](Memory.md): Project memory, execution verification logs, and active constraints.
- [`docs/LEARNING.md`](docs/LEARNING.md): Conceptual guide and interview prep primer for AI Infrastructure / SRE roles.

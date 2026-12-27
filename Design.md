# OpsMate: Design Patterns & Architectural Decisions

---

## 1. Core Design Patterns

1. **Gatekeeper / Policy Engine Pattern:**  
   Proposals and executions are decoupled. An autonomous or algorithmic triage layer produces an advisory data model (`ProposedAction`). The deterministic `PolicyEngine` validates invariants (allowlist, target, approval, single execution) before execution is permitted.
2. **Finite State Machine (FSM):**  
   The lifecycle of an operational failure is modeled as explicit, unidirectional states. State mutations run inside SQLite `BEGIN IMMEDIATE` transactions, making invalid jumps or race conditions structurally impossible.
3. **Allowlist Command Registry:**  
   Execution is restricted to an immutable dictionary of concrete Python functions (`ACTION_REGISTRY`). No dynamic shell command interpolation or external script execution is permitted.
4. **Closed-Loop Verifier:**  
   Automation does not assume success upon command execution. An explicit post-verification phase polls target health metrics with retries, routing to `RESOLVED` on verified recovery or `FAILED` on persistent failure.
5. **Fail-Closed Process Isolation:**  
   Process management inspects PID existence, process command-line arguments, and process owner UID (`os.getuid()`). If any attribute is inaccessible or does not match, OpsMate aborts rather than risking signaling an unrelated process.

---

## 2. Key Architectural Decisions & Trade-Offs

- **SQLite WAL Mode vs. Message Broker:**  
  *Decision:* SQLite in Write-Ahead Logging mode (`PRAGMA journal_mode=WAL;`).  
  *Rationale:* Provides concurrent readers and transactional writers on local disk with zero external daemon dependencies (no Redis/Postgres needed).
- **Synchronous Inline Execution in Approval Endpoint:**  
  *Decision:* `POST /incidents/{id}/approve` triggers policy evaluation, execution, and verification inline before returning the final state.  
  *Rationale:* Guarantees atomic verification and immediate feedback for demo workflows while holding an execution lock against concurrent runs.
- **Persistent Fault Simulation via Flag File:**  
  *Decision:* `POST /break/persistent` writes `data/demo_service_fault.flag`, which `demo_service.py` inspects on startup.  
  *Rationale:* Provides a safe, deterministic way to demonstrate unrecoverable failures across process restarts without modifying system binaries or configurations.

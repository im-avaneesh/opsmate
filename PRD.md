# OpsMate: Product Requirements Document (PRD)

> **Status:** Milestone 1 Completed & Verified  
> **Canonical References:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | [`docs/SAFETY.md`](docs/SAFETY.md) | [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md)

---

## 1. Executive Summary & Vision

**OpsMate** is a local-first AIOps prototype designed to demonstrate safe, automated incident mitigation for web services.
The prototype embodies the fundamental SRE/AIOps closed-loop lifecycle:
$$\text{Monitor} \longrightarrow \text{Detect} \longrightarrow \text{Investigate} \longrightarrow \text{Propose} \longrightarrow \text{Approve} \longrightarrow \text{Execute} \longrightarrow \text{Verify} \longrightarrow \text{Audit}$$

### Core Invariant
**The LLM proposes; a deterministic policy engine decides.**  
The system operates without shell access, never uses `shell=True`, and never executes arbitrary command strings.

---

## 2. Target Persona & Environment

- **Target Persona:** SRE / AI Infrastructure Engineer graduate preparing for deep technical interviews.
- **Environment:** Localhost (`127.0.0.1`), macOS (Apple Silicon / Intel) or Linux.
- **Runtime Stack:** Python 3.11, FastAPI, Uvicorn, SQLite3 (WAL mode), psutil, httpx, pytest, Pydantic.
- **Non-Goals:** No Docker, Kubernetes, React frontends, cloud daemons, or unconstrained agent frameworks.

---

## 3. Functional Requirements (Milestone 1)

1. **Controlled Demo Service:**
   - Isolated HTTP service on localhost (`:8001`) with `GET /health`.
   - Dedicated failure endpoints: `/break/error` (transient 503), `/break/persistent` (file-backed 503 surviving restart), `/break/exit` (process crash), and `/recover`.
2. **Observability & Anti-Flapping Detection:**
   - Periodic health probe with strict connect/read timeouts.
   - Opens incident only after $N=3$ consecutive failures. Healthy heartbeat resets streak.
   - Suppresses duplicate incident creation for ongoing outages.
3. **Deterministic Triage & Proposal:**
   - Automated rule outputs typed `ProposedAction(action_id="restart_demo_service", target="demo_service")`.
4. **Human-in-the-Loop (HITL) Gate:**
   - Explicit `POST /incidents/{id}/approve` and `POST /incidents/{id}/reject`.
   - Zero execution without recorded human authorization.
5. **Deterministic Policy Engine:**
   - Enforces allowlist (`restart_demo_service`), target matching (`demo_service`), human approval verification, single execution constraint, and anti-injection identifier validation.
6. **Safe Process Lifecycle Management:**
   - Argument list execution (`subprocess.Popen([sys.executable, ...])`).
   - Process ownership validation via `proc.uids().real == os.getuid()` and cmdline inspection before sending termination signals. Fails closed.
7. **Closed-Loop Post-Verification:**
   - Polling health checks after remediation.
   - Transitions strictly to `RESOLVED` if healthy; transitions to `FAILED` if unhealthy. Never auto-retries.
8. **Append-Only Audit Trail:**
   - Chronological logging of all events (`INCIDENT_DETECTED` through `INCIDENT_RESOLVED` / `INCIDENT_FAILED`).

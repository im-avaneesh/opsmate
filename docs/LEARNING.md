# OpsMate: Concepts & Design Primer

> Plain-language explanations of the engineering concepts actually implemented in OpsMate.

---

## 1. Health Checks & Failure Modes
A health check is a request to a service asking whether it is working right now (`GET /health`). `IncidentDetector.probe()` handles three failure modes:
1. **Connection Refused / Network Error:** The process exited, the port is closed, or the socket cannot be reached.
2. **Timeout:** The process is reachable but slow or hung. Explicit timeouts (`PROBE_TIMEOUT_SECONDS`, default `1.0s`) prevent the monitoring loop from stalling forever.
3. **Non-200 Status Codes (e.g. HTTP 503):** The service answered but explicitly reported itself unhealthy.

Only HTTP `200` is treated as healthy; any non-`200` status or exception counts as a failed probe.

---

## 2. Flapping, Sustained Thresholds, and One Incident Per Outage
**Flapping** is when a service alternates rapidly between healthy and unhealthy. Opening an incident on the first missed probe creates noise from brief blips.

How OpsMate handles this in `opsmate/monitor.py`:
- **Consecutive failure threshold:** An incident opens only after `N` consecutive failures (default `3`, spaced `2.0s` apart). A healthy probe resets `consecutive_failures` to `0`.
- **One incident per outage:** After an incident reaches `FAILED` or `REJECTED`, continued failed probes in the same outage do not open another incident until a healthy probe arrives.
- **Fresh streak after `RESOLVED`:** When the last incident becomes `RESOLVED`, the next failed probe clears `_last_incident_id` and resets `consecutive_failures` to `1`, so `3` new consecutive failures are required to open a new incident.

---

## 3. Incident Lifecycle & Finite State Machine
An incident moves through explicit states defined in `opsmate/state_machine.py`:

- `OPEN` → `ACTION_PROPOSED`
- `ACTION_PROPOSED` → `APPROVED` or `REJECTED`
- `APPROVED` → `EXECUTING` or `FAILED`
- `EXECUTING` → `VERIFYING` or `FAILED`
- `VERIFYING` → `RESOLVED`, `FAILED`, or `ESCALATED`

Any transition outside `ALLOWED_TRANSITIONS` raises `InvalidStateTransitionError`. State updates execute inside SQLite `BEGIN IMMEDIATE` transactions.

When the API starts up, `recover_interrupted_incidents()` moves any incident left in `APPROVED`, `EXECUTING`, or `VERIFYING` from a previous run to `FAILED` with an `INCIDENT_INTERRUPTED` audit event, without re-running any restart. `ACTION_PROPOSED` incidents are left alone.

*(Note: `ESCALATED` exists in `ALLOWED_TRANSITIONS`, though `ActionExecutor` currently transitions failed verification only to `FAILED`.)*

---

## 4. Append-Only Audit Log (Application Code)
Every major step — detection, proposal, approval/rejection, policy decision, execution start/result, verification outcome, final status, and startup interruption — is appended to the `audit_log` table in SQLite with a timestamp, `event_type`, `actor`, and JSON `details`.

It is **append-only by application code**: `IncidentRepository` only provides `append_audit_log()` and `get_audit_trail()`. There are no SQLite triggers, separate permissions, or hash chains preventing someone with direct access to `data/opsmate.db` from altering or deleting rows.

---

## 5. Single-Execution Guard vs. Idempotency
An idempotent operation produces the same result whether run once or multiple times. Restarting a service is only loosely idempotent (running it twice still yields one running service, though it causes an extra disruption).

To avoid duplicate restarts for the same incident, OpsMate guards execution with:
- State checks (`POST /incidents/{id}/approve` returns `409 Conflict` unless state is `ACTION_PROPOSED`).
- `PolicyEngine` checking `incident.execution_result is None`.
- An in-process `threading.Lock` (`_EXECUTION_LOCK`) preventing two actions from running at the same time inside one OpsMate process.

---

## 6. Post-Action Verification (Closed-Loop Recovery)
Open-loop automation runs a restart and assumes the problem is fixed. Closed-loop automation checks afterward.

In `opsmate/executor.py`:
1. After `restart_demo_service` finishes, OpsMate waits `RESTART_GRACE_PERIOD_SECONDS` (default `1.5s`).
2. It calls `verify_service_health()`, making up to `VERIFY_RETRIES` (default `4`) `GET /health` requests separated by `VERIFY_INTERVAL_SECONDS` (default `1.0s`).
3. **As soon as the first HTTP `200` probe succeeds, it stops polling and marks the incident `RESOLVED`.**
4. If none of the up to 4 attempts return HTTP `200`, it marks the incident `FAILED` (never `RESOLVED`) and does **not** automatically retry the restart.

---

## 7. Allowlist vs. Blocklist
- **Blocklist:** Permit everything except listed bad inputs. Hard to maintain because unexpected strings or metacharacters slip through.
- **Allowlist:** Reject everything except explicitly listed entries. `ACTION_REGISTRY` maps only `"restart_demo_service"` to a fixed Python function, and `PolicyEngine` verifies both `action_id` and `target` against strict rules and `^[a-zA-Z0-9_\-]+$`.

---

## 8. PID Verification & Zombie Processes
When a process exits, the OS can reuse its PID for a completely unrelated program. Before signaling a live process, `stop_demo_service()` uses `psutil` to check:
1. `proc.is_running()` is `True`.
2. `proc.cmdline()` contains `opsmate.demo_service`.
3. `proc.uids().real == os.getuid()` on POSIX (or non-empty `proc.username()` fallback).

If any check fails or raises `AccessDenied`/`NoSuchProcess`/`ZombieProcess`, `is_demo_service_process()` returns `False` (fail closed), and `stop_demo_service()` raises `SAFETY ABORT` without sending a signal.

One edge case on Unix systems is **zombie processes**: if a child process started by OpsMate crashes on its own and OpsMate never called `wait()` on its `Popen` handle, the dead entry stays in the process table with status `STATUS_ZOMBIE`. `psutil.pid_exists()` still returns `True`, even though the process cannot be signaled and has no live command line. `stop_demo_service()` checks for `STATUS_ZOMBIE` (and catches `ZombieProcess`/`NoSuchProcess`) first, removes the stale PID file without signaling anything, and proceeds to start a fresh instance.

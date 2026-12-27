# OpsMate: Concepts & Interview Preparation Primer

> Plain-language explanations of key SRE, AIOps, and AI Infrastructure concepts implemented in OpsMate Milestone 1.  
> Read this to understand **why** each component is designed the way it is and how to speak about it in an interview.

---

## 1. Health Checks & Failure Modes
### Plain Language Explanation:
A health check is a probe sent to a service to ask: *"Are you capable of doing your job right now?"* In web services, this is usually an HTTP endpoint like `GET /health`.

There are three distinct failure modes a health checker must handle:
1. **Connection Refused / Network Error:** The process is dead, the port is closed, or a firewall is blocking.
2. **Timeout:** The process is alive, but it is locked, swapping memory, overloaded, or frozen in an infinite loop. An explicit connect and read timeout (e.g. 1.0s) is critical. Without timeouts, your monitoring thread freezes indefinitely.
3. **Non-200 Status Codes (e.g. HTTP 500, 502, 503):** The server responded, but it explicitly stated it is unhealthy (e.g., database pool exhausted or internal panic).

---

## 2. Flapping and Sustained-Threshold Detection
### Plain Language Explanation:
**Flapping** occurs when a metric or status rapidly oscillates between healthy and unhealthy (e.g. up for 2 seconds, down for 1 second, up for 2 seconds).

If an alerting system triggered an incident on every single missed heartbeat:
- A brief 100ms network blip or Garbage Collection pause would page on-call engineers at 3 AM.
- It would trigger an automated restart loop, making the instability worse.
- It causes alert fatigue.

### How OpsMate solves it:
OpsMate implements **Sustained-Threshold Detection**. An incident is opened **only after $N$ consecutive failures** (configurable, default $N=3$). If the service recovers before reaching $N$, the failure streak resets to zero without opening an incident. Furthermore, once an incident is open, OpsMate does **not** open duplicate incidents for the same ongoing failure.

---

## 3. Incident Lifecycle & Finite State Machines (FSM)
### Plain Language Explanation:
An incident is not just a row in a table; it is a workflow that moves through distinct, irreversible phases:
`OPEN` → `ACTION_PROPOSED` → `APPROVED` → `EXECUTING` → `VERIFYING` → `RESOLVED` (or `FAILED` / `REJECTED` / `ESCALATED`).

### Why an explicit state machine matters:
Without a state machine, race conditions and illegal states emerge:
- An action could execute before human approval.
- An action could be executed twice simultaneously.
- An incident could be marked `RESOLVED` while still in `EXECUTING`.

By enforcing state transitions in code, any invalid transition raises an error immediately, protecting system consistency.

---

## 4. Append-Only Audit Logs & Non-Repudiation
### Plain Language Explanation:
An audit log is an immutable, append-only chronological history of every significant event:
- Who detected the problem?
- What action was proposed, and why?
- Who evaluated the safety policy, and what was the ruling?
- Who clicked "Approve", and at what exact millisecond?
- What was the execution output and the post-verification status?

### Why it matters in Infrastructure & AIOps:
1. **Accountability (Non-Repudiation):** You can prove who approved a restart and why.
2. **Debugging Automation:** If an autonomous system restarts a service and causes data corruption, the audit log shows exactly what inputs led to that decision.
3. **Compliance:** Enterprise standards (SOC2, ISO 27001) require full auditability of all administrative actions.

---

## 5. Idempotency in Remediation
### Plain Language Explanation:
An operation is **idempotent** if applying it once has the same effect as applying it multiple times: $f(f(x)) = f(x)$.

In automated operations, network glitches or retries mean an action might be triggered more than once.
- **Non-idempotent:** "Increment server count by 1" (if run twice, you get 2 extra servers).
- **Idempotent:** "Ensure service is running on port 8001" (if it is already running and healthy, it stays running; if it is dead, it is started).

OpsMate guards against duplicate executions by tracking execution status per incident and using an execution lock.

---

## 6. Closed-Loop Automation: Post-Action Verification
### Plain Language Explanation:
Open-loop automation runs a command and assumes everything worked: *"I ran `restart`, so the service must be fixed."*
**Closed-loop automation** always verifies the result: *"I ran `restart`, now I will poll `/health` 3 times over 5 seconds. Only if all checks pass will I mark the incident RESOLVED."*

### Why this is critical for AIOps:
If a service failed due to a bad configuration file, restarting it will not fix it—it will crash again immediately. An open-loop system would close the incident and claim victory, leaving the outage hidden. A closed-loop system notices the post-verification failure and transitions to `FAILED` or `ESCALATED`, paging a human engineer.

---

## 7. Allowlist vs. Blocklist for AI Safety
### Plain Language Explanation:
- **Blocklist (Denylist):** Allow everything, except what is forbidden. (e.g. "Do not allow `rm -rf /` or `kill -9 1`").
- **Allowlist (Safelist):** Forbid everything, except what is explicitly permitted. (e.g. "Only allow `restart_demo_service` on target `demo_service`").

### Why blocklists always fail with LLMs:
Blocklists are trivially bypassed through character encodings, aliases, quotes, shell tricks (`rm -rf /*`, `python -c "import os; os.system('...')"`), or prompt injection.

With an **Allowlist**, the LLM or triage engine has **zero access to the shell**. It can only output a token like `"restart_demo_service"`. The deterministic policy engine checks whether this exact string is in a hardcoded dictionary. If it isn't, execution is impossible.

---

## 8. PID Verification & OS Process Safety
### Plain Language Explanation:
When an operating system process terminates, its Process ID (PID) is freed and can be reused by another completely unrelated process (e.g. Spotify, your browser, or an OS daemon).

If OpsMate stored PID 14205, and that process died, sending `kill(14205, SIGKILL)` 10 minutes later might kill an innocent program!

### How OpsMate defends against this:
Before sending any signal, OpsMate uses `psutil` to inspect the target process:
1. Is the PID currently running (`proc.is_running()`)?
2. Does `proc.cmdline()` explicitly contain `opsmate.demo_service`?
3. Does the process UID (`proc.uids().real`) match the current user (`os.getuid()`) on POSIX (or `proc.username()` fallback)?
If any check fails or process metadata raises `AccessDenied`, `NoSuchProcess`, or `ZombieProcess`, OpsMate fails closed and refuses to signal the process.

# OpsMate — Intelligent Service Monitoring and Recovery System

> **Project Owner:** Shrinandana I.  
> **Attribution:** Based on the open-source [im-avaneesh/opsmate](https://github.com/im-avaneesh/opsmate) prototype by Avaneesh. Original architecture, core recovery workflow, and documentation are preserved and credited.

[![Tests](https://github.com/im-avaneesh/opsmate/actions/workflows/tests.yml/badge.svg)](https://github.com/im-avaneesh/opsmate/actions/workflows/tests.yml)

A local incident detection and recovery prototype. OpsMate watches a small web service, opens an incident when it stays unhealthy, and proposes a restart. **Nothing runs until a person approves it.** After the restart, it checks that the service really recovered and records every step.

I built it to learn how monitoring and safe automated recovery work. It runs on one machine, monitors one demo service, and isn't meant for production.

**Stack:** Python 3.11, FastAPI, SQLite, psutil, httpx, pytest, plain HTML and JavaScript

![An incident waiting for human approval](docs/images/approval.png)

## How it works

```mermaid
flowchart LR
    A[Probe /health<br/>every 2s] --> B{3 failures<br/>in a row?}
    B -- No --> A
    B -- Yes --> C[Open incident,<br/>propose restart]
    C --> D{Human<br/>decision}
    D -- Reject --> R[REJECTED]
    D -- Approve --> E{Policy<br/>check}
    E -- Denied --> X[FAILED]
    E -- Allowed --> F[Restart<br/>service]
    F -- Error --> X
    F --> G{Healthy<br/>again?}
    G -- Yes --> H[RESOLVED]
    G -- No --> X
```

1. **Detect.** A background thread probes the service. One failed probe is ignored; three in a row open an incident.
2. **Propose.** A fixed rule proposes `restart_demo_service`. It is the only action OpsMate can run.
3. **Approve.** The incident waits for a person to approve or reject it.
4. **Check.** The policy engine confirms that the action and target are allowed, approval is recorded, and nothing has already run for this incident.
5. **Restart.** Before stopping a live process, OpsMate checks its command line and owner. If either doesn't match, it refuses.
6. **Verify.** It probes the service up to four times. The first HTTP 200 marks the incident `RESOLVED`; otherwise it becomes `FAILED`, with no automatic retry.

Each step is written to an audit log in SQLite.

### When the restart works

![A resolved incident showing the old and new process IDs and a passed health check](docs/images/resolved.png)

### When the restart doesn't fix it

Here the fault survives a restart. OpsMate reports the failure instead of assuming the restart worked.

![A failed incident with four failed health checks after the restart](docs/images/failed.png)

*These screenshots are from real local runs using the commands below.*

## Try it on Windows (PowerShell)

Requires Python 3.11 on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\start.ps1
```

Open <http://127.0.0.1:8000/dashboard>, then break the service from another PowerShell window:

| Command | What it simulates |
| :--- | :--- |
| `.\scripts\break_service.ps1 error` | HTTP 503 errors, fixed by a restart |
| `.\scripts\break_service.ps1 exit` | A process crash, fixed by a restart |
| `.\scripts\break_service.ps1 persistent` | A fault that survives a restart |

Inspect or approve incidents from CLI:

```powershell
.\scripts\list_incidents.ps1
.\scripts\approve_incident.ps1
.\scripts\reset.ps1   # stops processes and clears local DB/logs
```

Run tests:

```powershell
.\.venv\Scripts\pytest.exe -v
```

## Try it (macOS / Linux)

You need Python 3.11 on macOS or Linux, plus `make` and `curl`.

```bash
git clone https://github.com/im-avaneesh/opsmate.git
cd opsmate
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
make start
```

Open <http://127.0.0.1:8000/dashboard>, then break the service from another terminal:

| Command | What it simulates |
| :--- | :--- |
| `make break-error` | HTTP 503 errors, fixed by a restart |
| `make break-exit` | A process crash, fixed by a restart |
| `make break-persistent` | A fault that survives a restart |

After about six seconds an incident appears. Approve it in the dashboard, or run `make approve`.

Run `make reset` when you're done. It stops both processes and **deletes the local database and logs**.

## A bug worth mentioning

OpsMate could recover from the first crash but not the second.

After the first recovery, the service was a child process of OpsMate. When it crashed again, OpsMate hadn't collected its exit status, so it stayed in the process table as a **zombie**. Its PID still existed but its command line couldn't be read, so the safety check refused to continue.

The fix treats a zombie as already dead: send no signal, remove the old PID file and start a new process. Live processes still go through every check. [`test_second_crash_can_be_recovered`](tests/test_integration.py) reproduces it with real processes.

## Measured timings

`make measure` injects 20 crashes and 20 HTTP 503 faults into the real app, using temporary files and approving automatically. All 40 runs recovered.

| Fault | Fault → incident (median / p95) | Approval → resolved (median / p95) |
| :--- | :--- | :--- |
| Process crash | 5.23s / 6.12s | 2.04s / 2.05s |
| HTTP 503 | 5.36s / 6.05s | 2.23s / 2.28s |

These come from one run on my Mac and exclude the time a person takes to approve. They depend mainly on the settings: a 2s probe interval, a threshold of 3 failures and a 1.5s wait after restart.

## Tests

```bash
make test
```

The tests cover the state machine, policy rules, detection, process checks, API, and recovery using real processes. They use a temporary database and run on every push with GitHub Actions. [docs/SAFETY.md](docs/SAFETY.md) lists which safety rules are tested and which aren't.

## Known limitations

- It monitors one hardcoded demo service and supports one action.
- CPU, memory and disk readings never open an incident; the dashboard shows only CPU and memory.
- Approval has no authentication, so keep it on localhost.
- The approval request waits until the restart and verification finish.
- The execution lock is in memory, so run only one copy of OpsMate.
- An incident waiting for approval stays open even if the service recovers by itself.

## Project layout

| Path | Purpose |
| :--- | :--- |
| `opsmate/monitor.py` | Health probes and incident detection |
| `opsmate/policy.py` | Rules checked before any action |
| `opsmate/executor.py` | Runs the action and verifies recovery |
| `opsmate/actions/` | The allowlist and the restart code |
| `opsmate/state_machine.py` | Allowed incident states and transitions |
| `opsmate/db.py` | Incidents and audit log in SQLite |
| `opsmate/config.py` | Settings, changed with environment variables |
| `scripts/measure.py` | Timing measurements |

More detail: [architecture](docs/ARCHITECTURE.md), [safety rules](docs/SAFETY.md) and [concepts](docs/LEARNING.md).

---

Built in October 2026. Bug fixes, measurements and documentation were updated in December 2026.

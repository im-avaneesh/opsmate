#!/usr/bin/env python3
"""Measure OpsMate fault-to-incident and approval-to-resolved timings.

Runs the real FastAPI control plane (with background monitor loop) and demo
service using temporary files and free localhost ports, with default settings.
Approves incidents automatically via POST /incidents/{id}/approve for measurement only.
"""

import math
import os
from pathlib import Path
import random
import socket
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional, Tuple

# Ensure repository root is on sys.path when invoked as `python scripts/measure.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def find_free_port(exclude: Optional[set[int]] = None) -> int:
    """Pick an unused TCP port on 127.0.0.1."""
    blocked = exclude or set()
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            if port not in blocked:
                return port
    raise RuntimeError("Could not find a free localhost port")


# Configure isolated temp paths, free ports, and default timing settings
# BEFORE importing any opsmate module (opsmate.config reads env at import time).
_TEMP_DIR = tempfile.TemporaryDirectory(prefix="opsmate-measure-")
_TMP_PATH = Path(_TEMP_DIR.name)
API_PORT = find_free_port()
DEMO_PORT = find_free_port(exclude={API_PORT})
DB_PATH = _TMP_PATH / "opsmate.db"
PID_FILE = _TMP_PATH / "demo_service.pid"
FAULT_FILE = _TMP_PATH / "demo_service_fault.flag"

os.environ["OPSMATE_API_HOST"] = "127.0.0.1"
os.environ["OPSMATE_API_PORT"] = str(API_PORT)
os.environ["OPSMATE_DB_PATH"] = str(DB_PATH)
os.environ["DEMO_SERVICE_HOST"] = "127.0.0.1"
os.environ["DEMO_SERVICE_PORT"] = str(DEMO_PORT)
os.environ["DEMO_SERVICE_PID_FILE"] = str(PID_FILE)
os.environ["DEMO_SERVICE_FAULT_FILE"] = str(FAULT_FILE)

for _var in (
    "CHECK_INTERVAL_SECONDS",
    "PROBE_TIMEOUT_SECONDS",
    "CONSECUTIVE_FAILURES_THRESHOLD",
    "RESTART_GRACE_PERIOD_SECONDS",
    "VERIFY_RETRIES",
    "VERIFY_INTERVAL_SECONDS",
):
    os.environ.pop(_var, None)

import httpx  # noqa: E402
import psutil  # noqa: E402
from opsmate.actions.restart import is_demo_service_process, stop_demo_service  # noqa: E402
from opsmate.config import config  # noqa: E402

RUNS_PER_FAULT = 20
API_BASE = f"http://127.0.0.1:{API_PORT}"
DEMO_BASE = f"http://127.0.0.1:{DEMO_PORT}"
HEALTH_WAIT_TIMEOUT = 15.0
INCIDENT_WAIT_TIMEOUT = 25.0
APPROVE_TIMEOUT = 25.0
RANDOM_DELAY_MAX = 2.0
POLL_INTERVAL = 0.05


def percentile(values: List[float], p: float) -> float:
    """Compute percentile p (0-100) using linear interpolation on sorted values."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("Cannot compute percentile of an empty list")
    if len(ordered) == 1:
        return ordered[0]
    idx = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)


def wait_for_http_200(url: str, timeout: float = HEALTH_WAIT_TIMEOUT) -> bool:
    """Wait until url returns HTTP 200 or timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with httpx.Client(timeout=1.0) as client:
                if client.get(url).status_code == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def get_incident_ids(client: httpx.Client) -> set[str]:
    resp = client.get(f"{API_BASE}/incidents", timeout=5.0)
    resp.raise_for_status()
    return {item["id"] for item in resp.json()}


def wait_for_new_proposed_incident(
    client: httpx.Client, seen_ids: set[str], timeout: float = INCIDENT_WAIT_TIMEOUT
) -> Optional[Dict]:
    """Poll GET /incidents until a new ACTION_PROPOSED incident appears."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"{API_BASE}/incidents", timeout=5.0)
        resp.raise_for_status()
        for inc in resp.json():
            if inc["id"] not in seen_ids and inc["state"] == "ACTION_PROPOSED":
                return inc
        time.sleep(POLL_INTERVAL)
    return None


def run_trial(client: httpx.Client, fault_mode: str, trial_num: int, rng: random.Random) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """Run one trial. Returns (fault_to_incident_s, approval_to_resolved_s, error_msg)."""
    # Wait for a healthy probe before injecting the fault
    if not wait_for_http_200(f"{DEMO_BASE}/health", timeout=HEALTH_WAIT_TIMEOUT):
        return None, None, "Demo service was not healthy before fault injection"

    # Random delay across one full probe interval (0-2s) so faults hit arbitrary phases
    time.sleep(rng.uniform(0.0, RANDOM_DELAY_MAX))

    seen_ids = get_incident_ids(client)
    fault_url = f"{DEMO_BASE}/break/{fault_mode}"

    t_fault = time.monotonic()
    try:
        break_resp = client.post(fault_url, timeout=5.0)
        if break_resp.status_code != 200:
            return None, None, f"Fault injection returned HTTP {break_resp.status_code}"
    except Exception as e:
        return None, None, f"Fault injection error: {type(e).__name__}: {e}"

    try:
        incident = wait_for_new_proposed_incident(client, seen_ids, timeout=INCIDENT_WAIT_TIMEOUT)
    except Exception as e:
        return None, None, f"Error polling for incident: {type(e).__name__}: {e}"

    if incident is None:
        return None, None, f"Timed out after {INCIDENT_WAIT_TIMEOUT:.1f}s waiting for ACTION_PROPOSED incident"

    t_opened = time.monotonic()
    fault_to_incident = t_opened - t_fault
    inc_id = incident["id"]

    t_approve = time.monotonic()
    try:
        approve_resp = client.post(
            f"{API_BASE}/incidents/{inc_id}/approve",
            json={"approved_by": "human:measure-script", "notes": f"Automated measurement ({fault_mode} #{trial_num})"},
            timeout=APPROVE_TIMEOUT,
        )
    except Exception as e:
        return fault_to_incident, None, f"Approve request failed for {inc_id}: {type(e).__name__}: {e}"

    t_resolved = time.monotonic()
    if approve_resp.status_code != 200:
        return fault_to_incident, None, f"Approve returned HTTP {approve_resp.status_code} for {inc_id}: {approve_resp.text}"

    final_state = approve_resp.json().get("incident", {}).get("state")
    if final_state != "RESOLVED":
        return fault_to_incident, None, f"Incident {inc_id} ended in {final_state} (expected RESOLVED)"

    approval_to_resolved = t_resolved - t_approve
    return fault_to_incident, approval_to_resolved, None


def run_suite(client: httpx.Client, label: str, fault_mode: str, rng: random.Random) -> Dict:
    fault_to_inc: List[float] = []
    approve_to_res: List[float] = []
    failures: List[Tuple[int, str]] = []

    for trial in range(1, RUNS_PER_FAULT + 1):
        f2i, a2r, err = run_trial(client, fault_mode, trial, rng)
        if err is not None:
            failures.append((trial, err))
            print(f"  [{label}] Trial {trial}/{RUNS_PER_FAULT}: FAIL - {err}", flush=True)
        else:
            assert f2i is not None and a2r is not None
            fault_to_inc.append(f2i)
            approve_to_res.append(a2r)
            print(
                f"  [{label}] Trial {trial}/{RUNS_PER_FAULT}: OK "
                f"(fault->incident={f2i:.2f}s, approval->RESOLVED={a2r:.2f}s)",
                flush=True,
            )

    return {
        "label": label,
        "fault_mode": fault_mode,
        "total": RUNS_PER_FAULT,
        "successes": len(approve_to_res),
        "failures": failures,
        "fault_to_incident": fault_to_inc,
        "approval_to_resolved": approve_to_res,
    }


def print_summary(result: Dict) -> None:
    print(f"\n{result['label']} (n={result['total']}):")
    print(f"  Successes: {result['successes']}/{result['total']}")
    print(f"  Failures:  {len(result['failures'])}/{result['total']}")
    for trial, err in result["failures"]:
        print(f"    - Trial {trial}: {err}")

    if result["fault_to_incident"]:
        f2i = result["fault_to_incident"]
        print(
            f"  Fault -> incident opened:  "
            f"median={percentile(f2i, 50):.2f}s, p95={percentile(f2i, 95):.2f}s"
        )
    else:
        print("  Fault -> incident opened:  N/A (no successful runs)")

    if result["approval_to_resolved"]:
        a2r = result["approval_to_resolved"]
        print(
            f"  Approval -> RESOLVED:      "
            f"median={percentile(a2r, 50):.2f}s, p95={percentile(a2r, 95):.2f}s"
        )
    else:
        print("  Approval -> RESOLVED:      N/A (no successful runs)")


def cleanup_processes(api_proc: Optional[subprocess.Popen]) -> None:
    if api_proc is not None and api_proc.poll() is None:
        api_proc.terminate()
        try:
            api_proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            api_proc.kill()
            api_proc.wait(timeout=2.0)

    try:
        stop_demo_service(pid_file=PID_FILE)
    except Exception as e:
        print(f"[cleanup] Warning stopping demo service: {e}", file=sys.stderr)

    # Extra safety cleanup if PID file still points to a verified demo_service process
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            if psutil.pid_exists(pid):
                proc = psutil.Process(pid)
                if proc.status() != psutil.STATUS_ZOMBIE and is_demo_service_process(proc):
                    proc.kill()
                    proc.wait(timeout=2.0)
        except Exception:
            pass

    _TEMP_DIR.cleanup()


def main() -> int:
    rng = random.Random()
    env = os.environ.copy()
    api_proc: Optional[subprocess.Popen] = None

    print("OpsMate Recovery Timing Measurement")
    print(f"  Settings: probe_interval={config.check_interval_seconds}s, "
          f"threshold={config.consecutive_failures_threshold}, "
          f"grace_period={config.restart_grace_period_seconds}s, "
          f"verify_retries={config.verify_retries}, "
          f"verify_interval={config.verify_interval_seconds}s")
    print(f"  Trials: n={RUNS_PER_FAULT} per fault type "
          f"(random 0-{RANDOM_DELAY_MAX:.0f}s delay after healthy probe)")
    print("  Clock: time.monotonic()")
    print("  Percentiles: linear interpolation on sorted values")
    print(f"  Isolated ports: api={API_PORT}, demo={DEMO_PORT}")
    print("", flush=True)

    try:
        # Start demo service from a separate short-lived launcher process (like scripts/start.sh)
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from pathlib import Path; "
                    "from opsmate.actions.restart import start_demo_service; "
                    f"start_demo_service(host='127.0.0.1', port={DEMO_PORT}, pid_file=Path({str(PID_FILE)!r}))"
                ),
            ],
            check=True,
            env=env,
        )
        if not wait_for_http_200(f"{DEMO_BASE}/health"):
            print("ERROR: Demo service failed to become healthy.", file=sys.stderr)
            return 1

        # Start real OpsMate API (includes background monitor thread)
        api_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "opsmate.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(API_PORT),
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        if not wait_for_http_200(f"{API_BASE}/health"):
            print("ERROR: OpsMate API failed to become healthy.", file=sys.stderr)
            return 1

        with httpx.Client() as client:
            crash_results = run_suite(client, "Process crash (/break/exit)", "exit", rng)
            http503_results = run_suite(client, "HTTP 503 (/break/error)", "error", rng)

        print("\n=== Summary ===")
        print_summary(crash_results)
        print_summary(http503_results)
        return 0
    finally:
        cleanup_processes(api_proc)


if __name__ == "__main__":
    raise SystemExit(main())

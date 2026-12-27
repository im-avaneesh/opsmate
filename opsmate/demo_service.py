"""OpsMate Demo Service.

A tiny, controlled local HTTP service running on 127.0.0.1.
Exposes a GET /health endpoint and dedicated control endpoints (/break/error, /break/exit, /recover)
to reliably demonstrate failure detection, mitigation, and post-verification.
"""

import argparse
import os
from pathlib import Path
import sys
from typing import Optional, Tuple
import uvicorn
from fastapi import FastAPI, Response, status

from opsmate.models import utc_now_iso

app = FastAPI(title="OpsMate Controlled Demo Service")

FAULT_FILE = Path(
    os.getenv("DEMO_SERVICE_FAULT_FILE", "data/demo_service_fault.flag")
)

# Service state flags
SERVICE_STATE = {
    "is_healthy": True,
    "failure_reason": None,
}


def is_service_healthy() -> tuple[bool, Optional[str]]:
    """Check both in-memory state and persistent fault flag."""
    if FAULT_FILE.exists():
        try:
            with open(FAULT_FILE, "r", encoding="utf-8") as f:
                reason = f.read().strip()
            return False, reason or "Persistent failure flag active"
        except Exception:
            return False, "Persistent failure flag active"
    if not SERVICE_STATE["is_healthy"]:
        return False, SERVICE_STATE["failure_reason"] or "Simulated outage"
    return True, None


@app.get("/health")
def health(response: Response):
    """Health check endpoint.

    Returns HTTP 200 when healthy, or HTTP 503 when broken.
    """
    healthy, reason = is_service_healthy()
    if healthy:
        return {
            "status": "healthy",
            "service": "demo_service",
            "pid": os.getpid(),
            "timestamp": utc_now_iso(),
        }
    else:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "unhealthy",
            "service": "demo_service",
            "error": reason or "Simulated outage",
            "pid": os.getpid(),
            "timestamp": utc_now_iso(),
        }


@app.post("/break/error")
def break_with_error(reason: str = "Simulated 503 Service Unavailable"):
    """Trigger an error state so /health returns 503."""
    SERVICE_STATE["is_healthy"] = False
    SERVICE_STATE["failure_reason"] = reason
    return {
        "status": "broken",
        "mode": "503_error",
        "reason": reason,
        "pid": os.getpid(),
    }


@app.post("/break/persistent")
def break_persistent(
    reason: str = "Simulated persistent failure (survives restart)",
):
    """Trigger a persistent fault that survives process restart by writing a local flag file."""
    FAULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FAULT_FILE, "w", encoding="utf-8") as f:
        f.write(reason)
    SERVICE_STATE["is_healthy"] = False
    SERVICE_STATE["failure_reason"] = reason
    return {
        "status": "broken",
        "mode": "persistent",
        "reason": reason,
        "pid": os.getpid(),
        "fault_file": str(FAULT_FILE),
    }


@app.post("/break/exit")
def break_with_exit():
    """Trigger an abrupt crash (process exit), closing the listening port."""

    def abrupt_exit():
        # Using os._exit prevents any graceful cleanup, simulating an unhandled segfault or OOM
        os._exit(1)

    # Schedule exit after responding
    import threading

    threading.Timer(0.1, abrupt_exit).start()
    return {"status": "exiting", "pid": os.getpid()}


@app.post("/recover")
def recover():
    """Manually recover the service back to 200 OK (clears in-memory and persistent flags)."""
    SERVICE_STATE["is_healthy"] = True
    SERVICE_STATE["failure_reason"] = None
    if FAULT_FILE.exists():
        try:
            FAULT_FILE.unlink(missing_ok=True)
        except OSError:
            pass
    return {"status": "recovered", "pid": os.getpid()}


def write_pid_file(pid_path: Path) -> None:
    """Safely record the current process PID."""
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    with open(pid_path, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def main():
    parser = argparse.ArgumentParser(
        description="Run OpsMate Controlled Demo Service"
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host interface (strictly 127.0.0.1)",
    )
    parser.add_argument(
        "--port", type=int, default=8001, help="Port to listen on"
    )
    parser.add_argument(
        "--pid-file",
        type=str,
        default=None,
        help="Path to write the demo service PID file",
    )
    parser.add_argument(
        "--fault-file",
        type=str,
        default=None,
        help="Path to persistent fault flag file",
    )
    args = parser.parse_args()

    # Enforce localhost only for safety
    if args.host not in ("127.0.0.1", "localhost"):
        print(
            "ERROR: Demo service must bind to 127.0.0.1 only for safety.",
            file=sys.stderr,
        )
        sys.exit(1)

    global FAULT_FILE
    if args.fault_file:
        FAULT_FILE = Path(args.fault_file)

    if args.pid_file:
        write_pid_file(Path(args.pid_file))

    print(
        f"[demo_service] Starting on http://{args.host}:{args.port} (PID: {os.getpid()})"
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

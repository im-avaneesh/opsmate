"""Safe restart implementation for the OpsMate-managed demo service.

Safety Guarantees:
- Never uses shell=True.
- Inspects PID via psutil to guarantee the process belongs to demo_service.
- Never terminates or signals any process not verified as opsmate.demo_service.
"""

import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, Optional
import psutil

from opsmate.config import config
from opsmate.models import ExecutionResult


# Track spawned subprocess handles so exited children can be reaped cleanly
_SPAWNED_PROCS: list[subprocess.Popen] = []


def _reap_finished_children() -> None:
    """Poll and drop finished Popen handles to avoid leaked handles/zombies."""
    remaining: list[subprocess.Popen] = []
    for proc in _SPAWNED_PROCS:
        if proc.poll() is None:
            remaining.append(proc)
    _SPAWNED_PROCS[:] = remaining


def _is_demo_service_cmdline(cmdline: list[str]) -> bool:
    """Verify cmdline invokes the demo_service module via '-m opsmate.demo_service'."""
    for idx in range(len(cmdline) - 1):
        if cmdline[idx] == "-m" and cmdline[idx + 1] == "opsmate.demo_service":
            return True
    return False


def is_demo_service_process(proc: psutil.Process) -> bool:
    """Verify that a psutil process handle matches the OpsMate demo service.

    Safety Guarantees:
    - Verifies process is currently running.
    - Verifies command-line explicitly contains '-m opsmate.demo_service'.
    - Verifies process ownership matches current user (UID on POSIX, username on Windows).
    - Fails closed on any metadata access error or missing attribute.
    """
    try:
        if not proc.is_running():
            return False

        # 1. Verify command-line arguments strictly
        cmdline = proc.cmdline()
        if not cmdline or not _is_demo_service_cmdline(cmdline):
            return False

        # 2. Verify process ownership where supported (fail closed)
        if hasattr(os, "getuid"):
            try:
                proc_uids = proc.uids()
                if proc_uids is None or proc_uids.real != os.getuid():
                    return False
            except (AttributeError, psutil.AccessDenied, psutil.NoSuchProcess):
                return False
        else:
            try:
                proc_username = proc.username()
                current_username = psutil.Process().username()
                if (
                    not proc_username
                    or not current_username
                    or proc_username.lower() != current_username.lower()
                ):
                    return False
            except (AttributeError, psutil.AccessDenied, psutil.NoSuchProcess):
                return False

        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False
    except Exception:
        return False


def stop_demo_service(
    pid_file: Optional[Path] = None, timeout: float = 3.0
) -> Dict[str, Any]:
    """Stop the running demo service if and only if it is verified.

    Returns status details dictionary.
    """
    _reap_finished_children()
    target_pid_file = pid_file or config.demo_service_pid_file
    if not target_pid_file.exists():
        return {
            "stopped": False,
            "reason": "No PID file found (process may be dead already)",
        }

    try:
        with open(target_pid_file, "r", encoding="utf-8") as f:
            pid_str = f.read().strip()
        if not pid_str:
            return {"stopped": False, "reason": "Empty PID file"}
        pid = int(pid_str)
    except Exception as e:
        return {"stopped": False, "reason": f"Failed to read PID file: {e}"}

    if not psutil.pid_exists(pid):
        # Process already died (e.g. from /break/exit)
        try:
            target_pid_file.unlink(missing_ok=True)
        except OSError:
            pass
        return {"stopped": True, "reason": f"PID {pid} was already terminated"}

    try:
        proc = psutil.Process(pid)
        status = proc.status()
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        try:
            target_pid_file.unlink(missing_ok=True)
        except OSError:
            pass
        return {"stopped": True, "reason": f"PID {pid} already dead"}

    if status == psutil.STATUS_ZOMBIE:
        # Unreaped crashed child: cannot be signaled and is already dead.
        try:
            target_pid_file.unlink(missing_ok=True)
        except OSError:
            pass
        return {"stopped": True, "reason": f"PID {pid} is a zombie (already exited)"}

    # Strict Safety Check: Verify this PID actually belongs to opsmate.demo_service
    if not is_demo_service_process(proc):
        raise RuntimeError(
            f"SAFETY ABORT: PID {pid} is running but failed ownership or identity verification! "
            f"Refusing to signal unverified process {proc.name()}."
        )

    # Gracefully terminate
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except psutil.TimeoutExpired:
        # Force kill if grace period expires
        proc.kill()
        proc.wait(timeout=1.0)

    try:
        target_pid_file.unlink(missing_ok=True)
    except OSError:
        pass

    return {"stopped": True, "old_pid": pid}


def start_demo_service(
    host: Optional[str] = None,
    port: Optional[int] = None,
    pid_file: Optional[Path] = None,
) -> int:
    """Spawn a new demo service subprocess using argument lists (no shell=True)."""
    target_host = host or config.demo_service_host
    target_port = port or config.demo_service_port
    target_pid_file = pid_file or config.demo_service_pid_file
    target_pid_file.parent.mkdir(parents=True, exist_ok=True)

    # Explicit argument list; shell=False is default
    cmd = [
        sys.executable,
        "-m",
        "opsmate.demo_service",
        "--host",
        target_host,
        "--port",
        str(target_port),
        "--pid-file",
        str(target_pid_file.resolve()),
    ]

    # Spawn process detached so OpsMate manages its lifecycle cleanly across platforms
    _reap_finished_children()
    popen_kwargs: Dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        )

    proc = subprocess.Popen(cmd, **popen_kwargs)
    _SPAWNED_PROCS.append(proc)

    # Write PID file directly as well to ensure synchronization
    with open(target_pid_file, "w", encoding="utf-8") as f:
        f.write(str(proc.pid))

    # Give process 0.5s to bind to the port
    time.sleep(0.5)
    return proc.pid


def restart_demo_service(
    target: str,
    parameters: Optional[Dict[str, Any]] = None,
    pid_file: Optional[Path] = None,
    port: Optional[int] = None,
) -> ExecutionResult:
    """Allowlisted remediation action: Restart the demo service.

    1. Stops existing demo service process (verifying PID identity).
    2. Starts a fresh demo service process on the configured port.
    """
    if target != config.demo_service_name:
        raise ValueError(
            f"restart_demo_service can only target '{config.demo_service_name}', got '{target}'"
        )

    target_pid_file = pid_file or config.demo_service_pid_file
    target_port = port or config.demo_service_port

    stop_info = stop_demo_service(pid_file=target_pid_file)
    new_pid = start_demo_service(port=target_port, pid_file=target_pid_file)

    return ExecutionResult(
        success=True,
        action_id="restart_demo_service",
        target=target,
        message=f"Successfully restarted {target} (New PID: {new_pid})",
        details={
            "stop_info": stop_info,
            "new_pid": new_pid,
            "port": target_port,
        },
    )

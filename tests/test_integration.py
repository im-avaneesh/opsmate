"""Real end-to-end integration test.

Tests the complete vertical slice with actual OS processes:
1. Spawns real demo service on dynamic port
2. Breaks service via HTTP POST /break/error
3. Sustained threshold detection triggers incident
4. Action proposal verified
5. Explicit human approval granted
6. Policy engine evaluates and allows restart
7. Subprocess restart executes with PID verification
8. Post-action verification probes pass
9. Incident transitions to RESOLVED
10. Complete audit trail verified
11. Teardown ensures ZERO orphaned processes remain
"""

import os
from pathlib import Path
import subprocess
import sys
import time
import httpx
import psutil
import pytest

from opsmate.actions.restart import (
    is_demo_service_process,
    restart_demo_service,
    start_demo_service,
    stop_demo_service,
)
from opsmate.db import IncidentRepository
from opsmate.executor import ActionExecutor
from opsmate.models import Incident, ProposedAction
from opsmate.monitor import IncidentDetector
from opsmate.policy import PolicyEngine
from opsmate.state_machine import IncidentState
from tests.conftest import find_free_port


def wait_for_health(url: str, timeout: float = 20.0) -> bool:
    """Poll URL until 200 OK or timeout expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with httpx.Client(timeout=0.5) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def test_full_lifecycle_real_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end integration test with real subprocesses and port binding."""
    port = find_free_port()
    pid_file = tmp_path / "integration_demo_service.pid"
    db_file = tmp_path / "integration_opsmate.db"
    fault_file = tmp_path / "integration_demo_service.flag"
    health_url = f"http://127.0.0.1:{port}/health"

    # Isolate DEMO_SERVICE_FAULT_FILE so workspace data/*.flag does not pollute the test
    monkeypatch.setenv("DEMO_SERVICE_FAULT_FILE", str(fault_file))

    repo = IncidentRepository(db_path=db_file)
    policy = PolicyEngine(target_service_name="demo_service")
    executor = ActionExecutor(repository=repo, policy=policy)

    initial_pid = None
    new_pid = None

    try:
        # 1. Start the actual demo service
        initial_pid = start_demo_service(port=port, pid_file=pid_file)
        assert wait_for_health(health_url), "Demo service failed to become healthy on startup"
        assert psutil.pid_exists(initial_pid), f"PID {initial_pid} not alive"

        # 2. Break the demo service via its control endpoint
        break_url = f"http://127.0.0.1:{port}/break/error"
        with httpx.Client(timeout=1.0) as client:
            resp = client.post(break_url)
            assert resp.status_code == 200

        # Verify it now returns 503
        with httpx.Client(timeout=1.0) as client:
            resp = client.get(health_url)
            assert resp.status_code == 503

        # 3. Detection with threshold N=3
        detector = IncidentDetector(
            repository=repo,
            threshold=3,
            health_url=health_url,
            timeout=0.5,
        )

        # Probes 1 and 2
        assert detector.check_and_detect() is None
        assert detector.check_and_detect() is None

        # Probe 3 triggers incident creation
        incident = detector.check_and_detect()
        assert incident is not None
        assert incident.state == IncidentState.ACTION_PROPOSED
        assert incident.proposed_action.action_id == "restart_demo_service"

        # 4. Human Approval
        approved_incident = repo.transition_state(
            incident.id,
            IncidentState.APPROVED,
            approved_by="human:senior_sre",
            approved_at="2026-10-24T12:00:00Z",
        )
        assert approved_incident.state == IncidentState.APPROVED

        # 5. Execution and Verification
        # Configure executor action to use the dynamic port and pid_file
        def dynamic_restart(target: str, parameters: dict):
            return restart_demo_service(
                target=target,
                parameters=parameters,
                pid_file=pid_file,
                port=port,
            )

        from unittest.mock import patch
        from opsmate.actions.registry import ACTION_REGISTRY

        with patch.dict(ACTION_REGISTRY, {"restart_demo_service": dynamic_restart}):
            # Patch verification URL to point to dynamic port
            with patch.object(
                executor,
                "verify_service_health",
                side_effect=lambda: ActionExecutor.verify_service_health(
                    executor,
                    health_url=health_url,
                    retries=15,
                    interval=0.5,
                ),
            ):
                final_incident = executor.execute_and_verify(incident.id)

        # 6. Verify Resolution
        assert final_incident.state == IncidentState.RESOLVED
        assert final_incident.verification_result.verified_healthy is True

        # Verify old process was stopped and new process is running
        with open(pid_file, "r") as f:
            new_pid = int(f.read().strip())

        assert new_pid != initial_pid, "PID did not change on restart"
        assert not psutil.pid_exists(initial_pid), f"Old PID {initial_pid} was not terminated"
        assert psutil.pid_exists(new_pid), f"New PID {new_pid} is not alive"

        # Verify new service responds 200 OK
        with httpx.Client(timeout=1.0) as client:
            resp = client.get(health_url)
            assert resp.status_code == 200

        # 7. Audit Trail Integrity
        audit_trail = repo.get_audit_trail(incident.id)
        event_types = [e.event_type for e in audit_trail]
        assert "INCIDENT_DETECTED" in event_types
        assert "ACTION_PROPOSED" in event_types
        assert "POLICY_EVALUATED" in event_types
        assert "EXECUTION_STARTED" in event_types
        assert "EXECUTION_COMPLETED" in event_types
        assert "VERIFICATION_PASSED" in event_types
        assert "INCIDENT_RESOLVED" in event_types

    finally:
        # Clean teardown: stop any running demo service process
        stop_demo_service(pid_file=pid_file)

        # Verify no orphaned processes remain
        time.sleep(0.5)
        if initial_pid and psutil.pid_exists(initial_pid):
            p = psutil.Process(initial_pid)
            if is_demo_service_process(p):
                p.kill()
        if new_pid and psutil.pid_exists(new_pid):
            p = psutil.Process(new_pid)
            if is_demo_service_process(p):
                p.kill()

        if initial_pid:
            assert not psutil.pid_exists(initial_pid), f"Orphaned initial PID {initial_pid}"
        if new_pid:
            assert not psutil.pid_exists(new_pid), f"Orphaned new PID {new_pid}"


def _wait_until_exited_or_zombie(pid: int, timeout: float = 3.0) -> None:
    """Wait until a crashed process either disappears or becomes a zombie."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not psutil.pid_exists(pid):
            return
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return
        time.sleep(0.05)


def test_second_crash_can_be_recovered(tmp_path: Path):
    """Starting the first service from a separate short-lived process:
    1. First crash is reaped by PID 1 -> first recovery succeeds.
    2. Second crash stays a zombie under OpsMate -> second recovery must still succeed.
    """
    port = find_free_port()
    pid_file = tmp_path / "zombie_demo_service.pid"
    health_url = f"http://127.0.0.1:{port}/health"
    break_exit_url = f"http://127.0.0.1:{port}/break/exit"

    pids: list[int] = []
    try:
        # Start the first service from a separate short-lived process (like make start)
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from pathlib import Path; "
                    "from opsmate.actions.restart import start_demo_service; "
                    f"start_demo_service(port={port}, pid_file=Path({str(pid_file)!r}))"
                ),
            ],
            check=True,
            env=os.environ.copy(),
        )
        assert wait_for_health(health_url), "Initial demo service failed to start healthy"
        pid_1 = int(pid_file.read_text(encoding="utf-8").strip())
        pids.append(pid_1)

        # First crash
        with httpx.Client(timeout=1.0) as client:
            assert client.post(break_exit_url).status_code == 200
        _wait_until_exited_or_zombie(pid_1)

        # First recovery should pass
        res1 = restart_demo_service(target="demo_service", pid_file=pid_file, port=port)
        assert res1.success is True
        assert wait_for_health(health_url), "First recovery failed to become healthy"
        pid_2 = int(pid_file.read_text(encoding="utf-8").strip())
        assert pid_2 != pid_1
        pids.append(pid_2)

        # Second crash (pid_2 is a direct child of this process, so it becomes a zombie)
        with httpx.Client(timeout=1.0) as client:
            assert client.post(break_exit_url).status_code == 200
        _wait_until_exited_or_zombie(pid_2)

        # Second recovery must handle the zombie PID and succeed
        res2 = restart_demo_service(target="demo_service", pid_file=pid_file, port=port)
        assert res2.success is True
        assert wait_for_health(health_url), "Second recovery failed to become healthy"
        pid_3 = int(pid_file.read_text(encoding="utf-8").strip())
        assert pid_3 != pid_2
        pids.append(pid_3)
    finally:
        try:
            stop_demo_service(pid_file=pid_file)
        except Exception:
            pass
        for pid in pids:
            try:
                if psutil.pid_exists(pid):
                    p = psutil.Process(pid)
                    if p.status() != psutil.STATUS_ZOMBIE and is_demo_service_process(p):
                        p.kill()
                        p.wait(timeout=1.0)
            except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.TimeoutExpired):
                pass

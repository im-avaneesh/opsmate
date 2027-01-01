"""Tests for the demonstrable persistent failure and unrecoverable remediation scenario."""

from pathlib import Path
import time
import httpx
import psutil
import pytest

from opsmate.actions.restart import (
    restart_demo_service,
    start_demo_service,
    stop_demo_service,
)
from opsmate.config import Config
from opsmate.db import IncidentRepository
from opsmate.executor import ActionExecutor
from opsmate.monitor import IncidentDetector
from opsmate.policy import PolicyEngine
from opsmate.state_machine import IncidentState
from tests.conftest import find_free_port


def wait_for_service(url: str, expected_status: int = 200, timeout: float = 20.0) -> bool:
    """Poll URL until expected HTTP status code is received or timeout expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with httpx.Client(timeout=0.5) as client:
                resp = client.get(url)
                if resp.status_code == expected_status:
                    return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def test_persistent_failure_recovery_fails_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify that when a persistent failure is triggered, restarting fails post-verification,

    transitions the incident to FAILED (never RESOLVED), and logs appropriate audit entries.
    """
    port = find_free_port()
    pid_file = tmp_path / "failed_demo.pid"
    db_file = tmp_path / "failed_opsmate.db"
    fault_file = tmp_path / "demo_service_fault.flag"
    health_url = f"http://127.0.0.1:{port}/health"

    # Set fault file in environment for all subprocesses in this test
    monkeypatch.setenv("DEMO_SERVICE_FAULT_FILE", str(fault_file))

    repo = IncidentRepository(db_path=db_file)
    policy = PolicyEngine(target_service_name="demo_service")
    executor = ActionExecutor(repository=repo, policy=policy)

    initial_pid = None
    new_pid = None

    try:
        # 1. Start demo service
        initial_pid = start_demo_service(port=port, pid_file=pid_file)

        assert wait_for_service(health_url, 200), "Demo service failed to start healthy"

        # 2. Trigger persistent failure
        break_url = f"http://127.0.0.1:{port}/break/persistent?reason=Permanent+database+corruption"
        with httpx.Client(timeout=1.0) as client:
            resp = client.post(break_url)
            assert resp.status_code == 200
            assert fault_file.exists()

        # Verify service returns 503
        with httpx.Client(timeout=1.0) as client:
            resp = client.get(health_url)
            assert resp.status_code == 503
            assert "Permanent database corruption" in resp.text

        # 3. Detection with threshold N=3
        detector = IncidentDetector(
            repository=repo,
            threshold=3,
            health_url=health_url,
            timeout=0.5,
        )

        detector.check_and_detect()
        detector.check_and_detect()
        incident = detector.check_and_detect()

        assert incident is not None
        assert incident.state == IncidentState.ACTION_PROPOSED

        # 4. Human Approval
        repo.transition_state(
            incident.id,
            IncidentState.APPROVED,
            approved_by="human:operator",
            approved_at="2026-10-24T12:00:00Z",
        )

        # 5. Execute action and verify
        # Configure action to restart using the same port, pid_file and environment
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
            with patch.object(
                executor,
                "verify_service_health",
                side_effect=lambda: ActionExecutor.verify_service_health(
                    executor,
                    health_url=health_url,
                    retries=3,
                    interval=0.2,
                ),
            ):
                final_incident = executor.execute_and_verify(incident.id)

        # 6. Verify that outcome is strictly FAILED and NEVER RESOLVED
        assert final_incident.state == IncidentState.FAILED
        assert final_incident.state != IncidentState.RESOLVED
        assert final_incident.verification_result is not None
        assert final_incident.verification_result.verified_healthy is False

        # Verify that new process was spawned (restart did run), but failed verification
        with open(pid_file, "r") as f:
            new_pid = int(f.read().strip())
        assert new_pid != initial_pid

        # 7. Audit Trail Verification
        audit = repo.get_audit_trail(incident.id)
        event_types = [e.event_type for e in audit]

        assert "INCIDENT_DETECTED" in event_types
        assert "ACTION_PROPOSED" in event_types
        assert "POLICY_EVALUATED" in event_types
        assert "EXECUTION_STARTED" in event_types
        assert "EXECUTION_COMPLETED" in event_types
        assert "VERIFICATION_FAILED" in event_types
        assert "INCIDENT_FAILED" in event_types
        assert "INCIDENT_RESOLVED" not in event_types

    finally:
        stop_demo_service(pid_file=pid_file)
        if fault_file.exists():
            fault_file.unlink(missing_ok=True)

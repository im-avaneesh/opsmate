"""Safety invariant and regression tests for Phase 0 & Phase 1 hardening."""

import ast
from pathlib import Path
import sqlite3
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

import opsmate.api as api_module
from opsmate.actions.restart import _is_demo_service_cmdline
from opsmate.db import IncidentRepository, get_connection
from opsmate.executor import ActionExecutor, ExecutionLockBusyError
from opsmate.models import AuditEntry, Incident, ProposedAction
from opsmate.monitor import HealthProbeResult, IncidentDetector, set_latest_probe
from opsmate.policy import PolicyEngine, _EXECUTION_LOCK
from opsmate.state_machine import IncidentState


def _seed_proposed(repo: IncidentRepository, incident_id: str) -> Incident:
    inc = Incident(
        id=incident_id,
        service_name="demo_service",
        state=IncidentState.OPEN,
        failure_count=3,
        error_details="HTTP status 503",
    )
    repo.create_incident(inc)
    return repo.transition_state(
        incident_id,
        IncidentState.ACTION_PROPOSED,
        proposed_action=ProposedAction(
            action_id="restart_demo_service",
            target="demo_service",
            reason="Health check failed",
        ),
    )


def test_sr1_no_shell_true_or_dynamic_exec_in_package():
    """SR-1: Verify opsmate package never uses shell=True, eval(), or exec()."""
    pkg_root = Path(__file__).resolve().parent.parent / "opsmate"
    for py_file in pkg_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                    pytest.fail(f"Forbidden call '{node.func.id}()' in {py_file}")
                for kw in node.keywords:
                    if (
                        kw.arg == "shell"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is True
                    ):
                        pytest.fail(f"Forbidden shell=True in {py_file}")


def test_sr7_execution_lock_rejects_concurrent_run(temp_repo: IncidentRepository):
    """SR-7: ActionExecutor refuses to execute while _EXECUTION_LOCK is already held."""
    inc = _seed_proposed(temp_repo, "inc-lock-01")
    temp_repo.transition_state(
        inc.id,
        IncidentState.APPROVED,
        approved_by="human:operator",
        approved_at="2027-01-01T00:00:00+00:00",
    )
    executor = ActionExecutor(repository=temp_repo, policy=PolicyEngine("demo_service"))

    assert _EXECUTION_LOCK.acquire(blocking=False)
    try:
        assert executor.is_busy() is True
        with pytest.raises(ExecutionLockBusyError):
            executor.execute_and_verify(inc.id)
    finally:
        _EXECUTION_LOCK.release()


def test_sr8_dashboard_escapes_untrusted_strings():
    """SR-8: Verify dashboard escapes dynamic incident fields and avoids raw inc.id interpolation."""
    html = (
        Path(__file__).resolve().parent.parent / "opsmate" / "static" / "index.html"
    ).read_text(encoding="utf-8")
    assert "escapeHtml(inc.error_details" in html
    assert "escapeHtml(inc.state)" in html
    assert "data-incident-id=" in html
    assert "badge-escalated" in html
    assert "hostDisk" in html


def test_sr10_audit_log_triggers_block_update_and_delete(temp_db_path: Path):
    """SR-10: SQLite triggers enforce append-only immutability on audit_log."""
    repo = IncidentRepository(db_path=temp_db_path)
    inc = _seed_proposed(repo, "inc-audit-01")
    entry = repo.append_audit_log(
        AuditEntry(
            incident_id=inc.id,
            event_type="INCIDENT_DETECTED",
            actor="system:detector",
            details={"reason": "test"},
        )
    )
    conn = get_connection(temp_db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "UPDATE audit_log SET actor = 'tampered' WHERE id = ?",
                (entry.id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_log WHERE id = ?", (entry.id,))
    finally:
        conn.close()


def test_strict_demo_service_cmdline_matching():
    """Loose substring mentions must not satisfy cmdline verification."""
    assert _is_demo_service_cmdline(["python", "-m", "opsmate.demo_service", "--port", "8001"])
    assert not _is_demo_service_cmdline(["notepad.exe", "opsmate.demo_service"])
    assert not _is_demo_service_cmdline(["python", "-c", "print('opsmate.demo_service')"])


def test_monitor_persists_outage_suppression_across_restart(temp_repo: IncidentRepository):
    """After a FAILED incident and OpsMate restart, continued failures do not open duplicates."""
    inc = _seed_proposed(temp_repo, "inc-old-failed")
    temp_repo.transition_state(inc.id, IncidentState.APPROVED, approved_by="human:op")
    temp_repo.transition_state(inc.id, IncidentState.FAILED)

    # Fresh detector simulates an OpsMate process restart
    new_detector = IncidentDetector(repository=temp_repo, threshold=3)
    new_detector.probe = lambda: HealthProbeResult(healthy=False, status_code=503, error="HTTP 503")

    for _ in range(5):
        assert new_detector.check_and_detect() is None

    assert len(temp_repo.list_incidents()) == 1


def test_monitor_logs_self_recovery_without_auto_resolving(temp_repo: IncidentRepository):
    """Healthy probe during ACTION_PROPOSED logs SERVICE_SELF_RECOVERED once without skipping approval."""
    inc = _seed_proposed(temp_repo, "inc-self-rec")
    detector = IncidentDetector(repository=temp_repo, threshold=3)
    detector.probe = lambda: HealthProbeResult(healthy=True, status_code=200, latency_ms=5.0)

    assert detector.check_and_detect() is None
    assert detector.check_and_detect() is None  # Should only log once

    updated = temp_repo.get_incident(inc.id)
    assert updated is not None
    assert updated.state == IncidentState.ACTION_PROPOSED
    events = [e.event_type for e in temp_repo.get_audit_trail(inc.id)]
    assert events.count("SERVICE_SELF_RECOVERED") == 1


def test_detector_accepts_zero_timeout_without_fallback(temp_repo: IncidentRepository):
    """Explicit 0 / 0.0 numeric overrides must not silently fall back to defaults."""
    detector = IncidentDetector(repository=temp_repo, threshold=0, timeout=0.0)
    assert detector.threshold == 0
    assert detector.timeout == 0.0


def test_api_status_uses_cache_and_exposes_port_and_filter(temp_repo: IncidentRepository):
    """GET /status returns cached probe + port; GET /incidents filters by state."""
    _seed_proposed(temp_repo, "inc-filter-1")

    orig_repo = api_module.repository
    orig_executor = api_module.executor
    api_module.repository = temp_repo
    api_module.executor.repo = temp_repo
    try:
        set_latest_probe(HealthProbeResult(healthy=True, status_code=200, latency_ms=12.5))
        with TestClient(api_module.app, raise_server_exceptions=True) as client:
            with patch.object(IncidentDetector, "probe", side_effect=AssertionError("Should use cache")):
                resp = client.get("/status")
            assert resp.status_code == 200
            data = resp.json()
            assert data["demo_service_health"]["healthy"] is True
            assert data["demo_service_port"] is not None
            assert "disk_percent" in data["host_metrics"]

            filtered = client.get("/incidents?state=ACTION_PROPOSED")
            assert filtered.status_code == 200
            assert len(filtered.json()) == 1

            empty = client.get("/incidents?state=RESOLVED")
            assert empty.status_code == 200
            assert empty.json() == []
    finally:
        api_module.repository = orig_repo
        api_module.executor = orig_executor


def test_api_approve_returns_409_when_executor_busy(temp_repo: IncidentRepository):
    """POST /incidents/{id}/approve returns 409 and leaves incident ACTION_PROPOSED if lock is held."""
    inc = _seed_proposed(temp_repo, "inc-busy-01")

    orig_repo = api_module.repository
    orig_executor = api_module.executor
    api_module.repository = temp_repo
    api_module.executor.repo = temp_repo
    try:
        assert _EXECUTION_LOCK.acquire(blocking=False)
        try:
            with TestClient(api_module.app, raise_server_exceptions=True) as client:
                resp = client.post(
                    f"/incidents/{inc.id}/approve",
                    json={"approved_by": "human:alice"},
                )
                assert resp.status_code == 409
                assert temp_repo.get_incident(inc.id).state == IncidentState.ACTION_PROPOSED
        finally:
            _EXECUTION_LOCK.release()
    finally:
        api_module.repository = orig_repo
        api_module.executor = orig_executor

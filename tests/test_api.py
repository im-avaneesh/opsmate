"""API integration tests for OpsMate FastAPI endpoints."""

from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import pytest

from opsmate.actions.registry import ACTION_REGISTRY
import opsmate.api as api_module
from opsmate.api import app
from opsmate.db import IncidentRepository
from opsmate.models import (
    ExecutionResult,
    Incident,
    ProposedAction,
    VerificationProbe,
    VerificationResult,
)
from opsmate.state_machine import IncidentState


@pytest.fixture
def client(temp_repo: IncidentRepository):
    """Create a TestClient with repository and executor wired to temp_repo."""
    # Temporarily monkeypatch module-level repository and executor
    orig_repo = api_module.repository
    orig_executor = api_module.executor

    api_module.repository = temp_repo
    api_module.executor.repo = temp_repo

    with TestClient(app, raise_server_exceptions=True) as test_client:
        yield test_client

    api_module.repository = orig_repo
    api_module.executor = orig_executor


def test_api_health(client: TestClient):
    """GET /health returns 200 OK."""
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_api_approve_success_flow(client: TestClient, temp_repo: IncidentRepository):
    """POST /incidents/{id}/approve successfully transitions and resolves incident."""
    # Seed an incident in ACTION_PROPOSED
    incident = Incident(
        id="inc-api-01",
        service_name="demo_service",
        state=IncidentState.OPEN,
        failure_count=3,
        error_details="HTTP 503",
    )
    temp_repo.create_incident(incident)
    temp_repo.transition_state(
        incident.id,
        IncidentState.ACTION_PROPOSED,
        proposed_action=ProposedAction(
            action_id="restart_demo_service",
            target="demo_service",
            reason="Service failed",
        ),
    )

    mock_exec = ExecutionResult(
        success=True,
        action_id="restart_demo_service",
        target="demo_service",
        message="Service restarted",
    )
    mock_verif = VerificationResult(
        verified_healthy=True,
        total_attempts=1,
        probes=[VerificationProbe(attempt=1, healthy=True, status_code=200)],
        summary="Service verified healthy",
    )

    with patch.dict(ACTION_REGISTRY, {"restart_demo_service": lambda **kw: mock_exec}):
        with patch.object(api_module.executor, "verify_service_health", return_value=mock_verif):
            with patch("time.sleep", return_value=None):
                resp = client.post(
                    f"/incidents/{incident.id}/approve",
                    json={"approved_by": "human:alice", "notes": "Approved restart"},
                )

    assert resp.status_code == 200
    data = resp.json()
    assert data["incident"]["state"] == "RESOLVED"
    assert data["incident"]["approved_by"] == "human:alice"

    # Verify audit trail in response
    audit = data["audit_trail"]
    event_types = [e["event_type"] for e in audit]
    assert "ACTION_APPROVED" in event_types
    assert "POLICY_EVALUATED" in event_types
    assert "INCIDENT_RESOLVED" in event_types


def test_api_reject_flow(client: TestClient, temp_repo: IncidentRepository):
    """POST /incidents/{id}/reject closes incident as REJECTED without executing."""
    incident = Incident(
        id="inc-api-reject",
        service_name="demo_service",
        state=IncidentState.OPEN,
        failure_count=3,
        error_details="HTTP 503",
    )
    temp_repo.create_incident(incident)
    temp_repo.transition_state(
        incident.id,
        IncidentState.ACTION_PROPOSED,
        proposed_action=ProposedAction(
            action_id="restart_demo_service",
            target="demo_service",
            reason="Service failed",
        ),
    )

    resp = client.post(
        f"/incidents/{incident.id}/reject",
        json={"rejected_by": "human:bob", "reason": "Maintenance window active"},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["incident"]["state"] == "REJECTED"

    # Verify audit trail
    audit = data["audit_trail"]
    event_types = [e["event_type"] for e in audit]
    assert "ACTION_REJECTED" in event_types
    assert "EXECUTION_STARTED" not in event_types


def test_api_approve_twice_returns_409(client: TestClient, temp_repo: IncidentRepository):
    """Approving an already approved/resolved incident returns 409 Conflict."""
    incident = Incident(
        id="inc-api-twice",
        service_name="demo_service",
        state=IncidentState.OPEN,
        failure_count=3,
        error_details="HTTP 503",
    )
    temp_repo.create_incident(incident)
    temp_repo.transition_state(
        incident.id,
        IncidentState.ACTION_PROPOSED,
        proposed_action=ProposedAction(
            action_id="restart_demo_service",
            target="demo_service",
            reason="Service failed",
        ),
    )

    mock_exec = ExecutionResult(
        success=True,
        action_id="restart_demo_service",
        target="demo_service",
        message="Service restarted",
    )
    mock_verif = VerificationResult(
        verified_healthy=True,
        total_attempts=1,
        probes=[VerificationProbe(attempt=1, healthy=True, status_code=200)],
        summary="Service verified healthy",
    )

    with patch.dict(ACTION_REGISTRY, {"restart_demo_service": lambda **kw: mock_exec}):
        with patch.object(api_module.executor, "verify_service_health", return_value=mock_verif):
            with patch("time.sleep", return_value=None):
                resp1 = client.post(
                    f"/incidents/{incident.id}/approve",
                    json={"approved_by": "human:alice"},
                )
                assert resp1.status_code == 200

                # Second approve attempt
                resp2 = client.post(
                    f"/incidents/{incident.id}/approve",
                    json={"approved_by": "human:alice"},
                )
                assert resp2.status_code == 409
                assert "Only incidents in 'ACTION_PROPOSED' can be approved" in resp2.json()["detail"]


def test_api_approve_nonexistent_returns_404(client: TestClient):
    """Approving a nonexistent incident returns 404 Not Found."""
    resp = client.post(
        "/incidents/inc-does-not-exist/approve",
        json={"approved_by": "human:alice"},
    )
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()


def test_dashboard_endpoint_serves_html(client: TestClient):
    """GET /dashboard serves the dashboard HTML file with 200 OK."""
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "OpsMate" in resp.text
    assert "Control Plane Dashboard" in resp.text
    assert "handleApprove" in resp.text


def test_root_redirects_to_dashboard(client: TestClient):
    """GET / redirects to /dashboard."""
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code in (307, 302)
    assert resp.headers["location"] == "/dashboard"


def test_dashboard_missing_file_returns_404(client: TestClient, tmp_path: Path):
    """GET /dashboard returns 404 when HTML file is not found."""
    missing_path = tmp_path / "nonexistent.html"
    with patch.object(api_module, "DASHBOARD_FILE", missing_path):
        resp = client.get("/dashboard")
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()


def test_startup_marks_interrupted_incidents_failed_and_leaves_proposed(
    temp_repo: IncidentRepository,
):
    """On API startup (before the monitor starts), APPROVED/EXECUTING/VERIFYING
    incidents move to FAILED with INCIDENT_INTERRUPTED, without re-running restart,
    while ACTION_PROPOSED is left untouched.
    """

    def seed(incident_id: str, target_state: IncidentState) -> None:
        temp_repo.create_incident(
            Incident(
                id=incident_id,
                service_name="demo_service",
                state=IncidentState.OPEN,
                failure_count=3,
                error_details="HTTP 503",
            )
        )
        temp_repo.transition_state(
            incident_id,
            IncidentState.ACTION_PROPOSED,
            proposed_action=ProposedAction(
                action_id="restart_demo_service",
                target="demo_service",
                reason="Service failed",
            ),
        )
        if target_state in (
            IncidentState.APPROVED,
            IncidentState.EXECUTING,
            IncidentState.VERIFYING,
        ):
            temp_repo.transition_state(
                incident_id,
                IncidentState.APPROVED,
                approved_by="human:operator",
                approved_at="2026-10-24T12:00:00Z",
            )
        if target_state in (IncidentState.EXECUTING, IncidentState.VERIFYING):
            temp_repo.transition_state(incident_id, IncidentState.EXECUTING)
        if target_state == IncidentState.VERIFYING:
            temp_repo.transition_state(incident_id, IncidentState.VERIFYING)

    seed("inc-int-approved", IncidentState.APPROVED)
    seed("inc-int-executing", IncidentState.EXECUTING)
    seed("inc-int-verifying", IncidentState.VERIFYING)
    seed("inc-int-proposed", IncidentState.ACTION_PROPOSED)

    states_when_monitor_started = {}

    def fake_monitor_loop(interval, stop_event):
        for inc_id in (
            "inc-int-approved",
            "inc-int-executing",
            "inc-int-verifying",
            "inc-int-proposed",
        ):
            states_when_monitor_started[inc_id] = temp_repo.get_incident(inc_id).state

    restart_called = False

    def spy_restart(**kw):
        nonlocal restart_called
        restart_called = True

    orig_repo = api_module.repository
    orig_executor = api_module.executor
    api_module.repository = temp_repo
    api_module.executor.repo = temp_repo
    try:
        with patch.object(api_module, "run_monitor_loop", side_effect=fake_monitor_loop):
            with patch.dict(ACTION_REGISTRY, {"restart_demo_service": spy_restart}):
                with TestClient(app, raise_server_exceptions=True):
                    pass
    finally:
        api_module.repository = orig_repo
        api_module.executor = orig_executor

    assert restart_called is False

    for inc_id in ("inc-int-approved", "inc-int-executing", "inc-int-verifying"):
        assert states_when_monitor_started[inc_id] == IncidentState.FAILED
        inc = temp_repo.get_incident(inc_id)
        assert inc is not None
        assert inc.state == IncidentState.FAILED
        events = [e.event_type for e in temp_repo.get_audit_trail(inc_id)]
        assert "INCIDENT_INTERRUPTED" in events

    assert states_when_monitor_started["inc-int-proposed"] == IncidentState.ACTION_PROPOSED
    proposed_inc = temp_repo.get_incident("inc-int-proposed")
    assert proposed_inc is not None
    assert proposed_inc.state == IncidentState.ACTION_PROPOSED
    assert "INCIDENT_INTERRUPTED" not in [
        e.event_type for e in temp_repo.get_audit_trail("inc-int-proposed")
    ]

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

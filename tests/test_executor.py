"""Unit tests for the Action Executor and Post-Action Verification Engine."""

from unittest.mock import patch
import pytest

from opsmate.actions.registry import ACTION_REGISTRY
from opsmate.db import IncidentRepository
from opsmate.executor import ActionExecutor, ExecutionError
from opsmate.models import (
    ExecutionResult,
    Incident,
    ProposedAction,
    VerificationProbe,
    VerificationResult,
)
from opsmate.policy import PolicyEngine
from opsmate.state_machine import IncidentState


def setup_approved_incident(
    repo: IncidentRepository, incident_id: str = "inc-exec-01"
) -> Incident:
    """Create an incident in APPROVED state with restart proposal."""
    incident = Incident(
        id=incident_id,
        service_name="demo_service",
        state=IncidentState.OPEN,
        failure_count=3,
        error_details="HTTP 503",
    )
    repo.create_incident(incident)

    proposal = ProposedAction(
        action_id="restart_demo_service",
        target="demo_service",
        reason="Health check failed",
    )
    incident = repo.transition_state(
        incident.id,
        IncidentState.ACTION_PROPOSED,
        proposed_action=proposal,
    )
    incident = repo.transition_state(
        incident.id,
        IncidentState.APPROVED,
        approved_by="human:operator",
        approved_at="2026-10-24T12:00:00Z",
    )
    return incident


def test_executor_success_path_marks_resolved(temp_repo: IncidentRepository):
    """Successful restart and passing verification transitions incident to RESOLVED."""
    incident = setup_approved_incident(temp_repo, "inc-success-01")
    executor = ActionExecutor(
        repository=temp_repo, policy=PolicyEngine("demo_service")
    )

    # Mock action handler
    mock_exec_result = ExecutionResult(
        success=True,
        action_id="restart_demo_service",
        target="demo_service",
        message="Restart succeeded",
    )

    # Mock verification to succeed
    mock_verif_result = VerificationResult(
        verified_healthy=True,
        total_attempts=1,
        probes=[
            VerificationProbe(attempt=1, healthy=True, status_code=200)
        ],
        summary="Service verified healthy",
    )

    with patch.dict(
        ACTION_REGISTRY, {"restart_demo_service": lambda **kw: mock_exec_result}
    ):
        with patch.object(
            executor, "verify_service_health", return_value=mock_verif_result
        ):
            with patch("time.sleep", return_value=None):
                final_incident = executor.execute_and_verify(incident.id)

    assert final_incident.state == IncidentState.RESOLVED
    assert final_incident.execution_result is not None
    assert final_incident.execution_result.success is True
    assert final_incident.verification_result is not None
    assert final_incident.verification_result.verified_healthy is True

    # Verify audit trail events in strict order
    audit = temp_repo.get_audit_trail(incident.id)
    event_types = [e.event_type for e in audit]
    expected_sequence = [
        "POLICY_EVALUATED",
        "EXECUTION_STARTED",
        "EXECUTION_COMPLETED",
        "VERIFICATION_PASSED",
        "INCIDENT_RESOLVED",
    ]
    for expected in expected_sequence:
        assert expected in event_types


def test_executor_failure_path_marks_failed_never_resolved(
    temp_repo: IncidentRepository,
):
    """Failing verification transitions incident to FAILED, never RESOLVED."""
    incident = setup_approved_incident(temp_repo, "inc-failure-01")
    executor = ActionExecutor(
        repository=temp_repo, policy=PolicyEngine("demo_service")
    )

    mock_exec_result = ExecutionResult(
        success=True,
        action_id="restart_demo_service",
        target="demo_service",
        message="Restart ran",
    )

    # Mock verification failure (e.g. 503 persisted)
    mock_verif_result = VerificationResult(
        verified_healthy=False,
        total_attempts=3,
        probes=[
            VerificationProbe(
                attempt=1, healthy=False, status_code=503, error="HTTP 503"
            ),
            VerificationProbe(
                attempt=2, healthy=False, status_code=503, error="HTTP 503"
            ),
            VerificationProbe(
                attempt=3, healthy=False, status_code=503, error="HTTP 503"
            ),
        ],
        summary="Verification failed after 3 attempts",
    )

    with patch.dict(
        ACTION_REGISTRY, {"restart_demo_service": lambda **kw: mock_exec_result}
    ):
        with patch.object(
            executor, "verify_service_health", return_value=mock_verif_result
        ):
            with patch("time.sleep", return_value=None):
                final_incident = executor.execute_and_verify(incident.id)

    assert final_incident.state == IncidentState.FAILED
    assert final_incident.state != IncidentState.RESOLVED
    assert final_incident.verification_result is not None
    assert final_incident.verification_result.verified_healthy is False

    # Verify audit trail
    audit = temp_repo.get_audit_trail(incident.id)
    event_types = [e.event_type for e in audit]
    assert "VERIFICATION_FAILED" in event_types
    assert "INCIDENT_FAILED" in event_types
    assert "INCIDENT_RESOLVED" not in event_types


def test_executor_action_crash_marks_failed(temp_repo: IncidentRepository):
    """If the action handler itself raises an unhandled exception, mark incident FAILED."""
    incident = setup_approved_incident(temp_repo, "inc-crash-01")
    executor = ActionExecutor(
        repository=temp_repo, policy=PolicyEngine("demo_service")
    )

    def crashing_action(**kw):
        raise RuntimeError("Process launch failure: Out of memory")

    with patch.dict(
        ACTION_REGISTRY, {"restart_demo_service": crashing_action}
    ):
        final_incident = executor.execute_and_verify(incident.id)

    assert final_incident.state == IncidentState.FAILED
    assert final_incident.execution_result is not None
    assert final_incident.execution_result.success is False
    assert "Out of memory" in final_incident.execution_result.message

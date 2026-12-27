"""Unit tests for the monitoring and incident detection engine."""

from opsmate.db import IncidentRepository
from opsmate.models import Incident
from opsmate.monitor import HealthProbeResult, IncidentDetector
from opsmate.state_machine import IncidentState


def test_no_incident_below_threshold(temp_repo: IncidentRepository):
    """Detector does not open an incident if failures are below threshold (N=3)."""
    detector = IncidentDetector(repository=temp_repo, threshold=3)

    # 1st failure
    detector.probe = lambda: HealthProbeResult(
        healthy=False, status_code=503, error="HTTP 503"
    )
    inc = detector.check_and_detect()
    assert inc is None
    assert detector.consecutive_failures == 1
    assert len(temp_repo.list_incidents()) == 0

    # 2nd failure
    inc = detector.check_and_detect()
    assert inc is None
    assert detector.consecutive_failures == 2
    assert len(temp_repo.list_incidents()) == 0


def test_incident_opened_at_threshold(temp_repo: IncidentRepository):
    """Detector opens an incident and proposes an action exactly at threshold (N=3)."""
    detector = IncidentDetector(repository=temp_repo, threshold=3)
    detector.probe = lambda: HealthProbeResult(
        healthy=False, status_code=503, error="HTTP 503"
    )

    # 1st and 2nd failures
    detector.check_and_detect()
    detector.check_and_detect()

    # 3rd failure reaches threshold
    incident = detector.check_and_detect()
    assert incident is not None
    assert incident.state == IncidentState.ACTION_PROPOSED
    assert incident.failure_count == 3
    assert incident.proposed_action is not None
    assert incident.proposed_action.action_id == "restart_demo_service"
    assert incident.proposed_action.target == "demo_service"

    # Verify audit log entries
    audit = temp_repo.get_audit_trail(incident.id)
    event_types = [e.event_type for e in audit]
    assert "INCIDENT_DETECTED" in event_types
    assert "ACTION_PROPOSED" in event_types


def test_no_duplicate_incident_for_ongoing_failure(
    temp_repo: IncidentRepository,
):
    """Detector does not open duplicate incidents for an ongoing unresolved outage."""
    detector = IncidentDetector(repository=temp_repo, threshold=3)
    detector.probe = lambda: HealthProbeResult(
        healthy=False, status_code=503, error="HTTP 503"
    )

    # Reach threshold (3 failures)
    inc1 = detector.check_and_detect()
    inc1 = detector.check_and_detect()
    inc1 = detector.check_and_detect()
    assert inc1 is not None

    # 4th, 5th, 6th consecutive failures
    inc2 = detector.check_and_detect()
    inc3 = detector.check_and_detect()

    assert inc2 is None
    assert inc3 is None

    # Total incidents in DB must still be exactly 1
    all_incidents = temp_repo.list_incidents()
    assert len(all_incidents) == 1
    assert all_incidents[0].id == inc1.id


def test_healthy_probe_resets_failure_streak(temp_repo: IncidentRepository):
    """A healthy probe resets the consecutive failure streak (anti-flapping)."""
    detector = IncidentDetector(repository=temp_repo, threshold=3)

    # 2 failures
    detector.probe = lambda: HealthProbeResult(
        healthy=False, status_code=503, error="HTTP 503"
    )
    detector.check_and_detect()
    detector.check_and_detect()
    assert detector.consecutive_failures == 2

    # 1 healthy heartbeat
    detector.probe = lambda: HealthProbeResult(healthy=True, status_code=200)
    inc = detector.check_and_detect()
    assert inc is None
    assert detector.consecutive_failures == 0

    # 1 more failure should start from 1, NOT trigger at 3
    detector.probe = lambda: HealthProbeResult(
        healthy=False, status_code=503, error="HTTP 503"
    )
    inc = detector.check_and_detect()
    assert inc is None
    assert detector.consecutive_failures == 1
    assert len(temp_repo.list_incidents()) == 0

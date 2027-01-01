"""OpsMate Control Plane API.

Provides REST endpoints for incident management, human approval workflows,
audit trail retrieval, and system status inspection.
"""

from contextlib import asynccontextmanager
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse
import httpx

from opsmate.config import config
from opsmate.db import IncidentRepository
from opsmate.executor import ActionExecutor, ExecutionLockBusyError
from opsmate.models import (
    ApproveRequest,
    AuditEntry,
    Incident,
    RejectRequest,
    StatusResponse,
    utc_now_iso,
)
from opsmate.monitor import (
    IncidentDetector,
    get_latest_probe,
    get_system_metrics,
    run_monitor_loop,
)
from opsmate.state_machine import IncidentState, InvalidStateTransitionError

# Module-level instances
repository = IncidentRepository()
executor = ActionExecutor(repository=repository)
monitor_stop_event = threading.Event()
monitor_thread: Optional[threading.Thread] = None


INTERRUPTED_STATES = (
    IncidentState.APPROVED,
    IncidentState.EXECUTING,
    IncidentState.VERIFYING,
)


def recover_interrupted_incidents(repo: IncidentRepository) -> List[Incident]:
    """Mark any in-flight incidents from a previous process run as FAILED.

    Never re-runs a restart automatically. Leaves OPEN and ACTION_PROPOSED alone.
    """
    recovered: List[Incident] = []
    for state in INTERRUPTED_STATES:
        for incident in repo.list_incidents(state=state):
            updated = repo.transition_state(incident.id, IncidentState.FAILED)
            repo.append_audit_log(
                AuditEntry(
                    incident_id=incident.id,
                    event_type="INCIDENT_INTERRUPTED",
                    actor="system:startup",
                    details={
                        "previous_state": state.value,
                        "reason": "OpsMate restarted while incident was in progress",
                    },
                )
            )
            recovered.append(updated)
    return recovered


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Recover interrupted incidents, start background monitor, and stop on shutdown."""
    global monitor_thread
    recover_interrupted_incidents(repository)
    monitor_stop_event.clear()
    monitor_thread = threading.Thread(
        target=run_monitor_loop,
        args=(config.check_interval_seconds, monitor_stop_event),
        daemon=True,
    )
    monitor_thread.start()
    yield
    # Shutdown
    monitor_stop_event.set()
    if monitor_thread and monitor_thread.is_alive():
        monitor_thread.join(timeout=2.0)


app = FastAPI(
    title="OpsMate Control Plane API",
    version="0.1.0",
    description="Rule-based local incident mitigation & policy enforcement API",
    lifespan=lifespan,
)


STATIC_DIR = Path(__file__).parent / "static"
DASHBOARD_FILE = STATIC_DIR / "index.html"


@app.get("/", include_in_schema=False)
def root_redirect():
    """Redirect root access to the operational dashboard."""
    return RedirectResponse(url="/dashboard")


@app.get("/dashboard", response_class=HTMLResponse)
def get_dashboard():
    """Serve the OpsMate single-page operational dashboard."""
    if not DASHBOARD_FILE.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard frontend file not found.",
        )
    return HTMLResponse(content=DASHBOARD_FILE.read_text(encoding="utf-8"))


@app.get("/health")
def api_health():
    """OpsMate API health status."""
    return {"status": "ok", "service": "opsmate_api", "timestamp": utc_now_iso()}


@app.get("/status", response_model=StatusResponse)
def system_status():
    """System status including demo service reachability and host metrics."""
    max_cache_age = max(config.check_interval_seconds * 3, 10.0)
    probe_result = get_latest_probe(max_age_seconds=max_cache_age)
    if probe_result is None:
        detector = IncidentDetector(repository=repository)
        probe_result = detector.probe()

    active_incident = repository.get_active_incident_for_service(
        config.demo_service_name
    )

    demo_health_info = {
        "healthy": probe_result.healthy,
        "status_code": probe_result.status_code,
        "error": probe_result.error,
        "latency_ms": round(probe_result.latency_ms, 2),
    }

    return StatusResponse(
        opsmate_status="operational",
        monitored_service=config.demo_service_name,
        demo_service_port=config.demo_service_port,
        demo_service_health=demo_health_info,
        active_incidents_count=1 if active_incident else 0,
        host_metrics=get_system_metrics(),
    )


@app.get("/incidents", response_model=List[Incident])
def list_incidents(
    state: Optional[IncidentState] = Query(
        None, description="Filter incidents by state"
    ),
):
    """List all incidents ordered by creation time (descending)."""
    return repository.list_incidents(state=state)


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: str):
    """Retrieve an incident along with its full audit trail."""
    incident = repository.get_incident(incident_id)
    if not incident:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )
    audit_trail = repository.get_audit_trail(incident_id)
    return {
        "incident": incident,
        "audit_trail": audit_trail,
    }


@app.post("/incidents/{incident_id}/approve")
def approve_incident(incident_id: str, request: ApproveRequest):
    """Approve a proposed remediation action and trigger execution & verification."""
    incident = repository.get_incident(incident_id)
    if not incident:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )

    if incident.state != IncidentState.ACTION_PROPOSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot approve incident in state '{incident.state.value}'. "
                f"Only incidents in '{IncidentState.ACTION_PROPOSED.value}' can be approved."
            ),
        )

    if executor.is_busy():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another remediation action is currently executing. Try again shortly.",
        )

    # Transition to APPROVED
    approved_at = utc_now_iso()
    try:
        incident = repository.transition_state(
            incident.id,
            IncidentState.APPROVED,
            approved_by=request.approved_by,
            approved_at=approved_at,
        )
    except InvalidStateTransitionError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(e)
        )

    # Append to audit log
    repository.append_audit_log(
        AuditEntry(
            incident_id=incident.id,
            event_type="ACTION_APPROVED",
            actor=request.approved_by,
            details={
                "notes": request.notes,
                "action_id": incident.proposed_action.action_id,  # type: ignore
                "target": incident.proposed_action.target,  # type: ignore
            },
        )
    )

    # Trigger policy evaluation, execution, and verification
    try:
        updated_incident = executor.execute_and_verify(incident.id)
    except ExecutionLockBusyError as e:
        repository.transition_state(incident.id, IncidentState.FAILED)
        repository.append_audit_log(
            AuditEntry(
                incident_id=incident.id,
                event_type="INCIDENT_FAILED",
                actor="system:executor",
                details={"reason": str(e)},
            )
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(e)
        )
    audit_trail = repository.get_audit_trail(incident.id)

    return {
        "message": f"Incident {incident.id} approved and processed",
        "incident": updated_incident,
        "audit_trail": audit_trail,
    }


@app.post("/incidents/{incident_id}/reject")
def reject_incident(incident_id: str, request: RejectRequest):
    """Reject a proposed remediation action. Closes incident as REJECTED without executing anything."""
    incident = repository.get_incident(incident_id)
    if not incident:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )

    if incident.state != IncidentState.ACTION_PROPOSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot reject incident in state '{incident.state.value}'. "
                f"Only incidents in '{IncidentState.ACTION_PROPOSED.value}' can be rejected."
            ),
        )

    # Transition to REJECTED
    try:
        incident = repository.transition_state(
            incident.id,
            IncidentState.REJECTED,
        )
    except InvalidStateTransitionError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(e)
        )

    # Record rejection in audit log
    repository.append_audit_log(
        AuditEntry(
            incident_id=incident.id,
            event_type="ACTION_REJECTED",
            actor=request.rejected_by,
            details={
                "reason": request.reason,
                "proposed_action": incident.proposed_action.model_dump()  # type: ignore
                if incident.proposed_action
                else None,
            },
        )
    )

    audit_trail = repository.get_audit_trail(incident.id)
    return {
        "message": f"Incident {incident.id} rejected and closed",
        "incident": incident,
        "audit_trail": audit_trail,
    }

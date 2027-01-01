"""Pydantic data models for OpsMate.

Provides schema validation for action proposals, audit entries, and incidents.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from opsmate.state_machine import IncidentState


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


class ProposedAction(BaseModel):
    """Structured remediation action proposal.

    Produced by the rule-based detector so proposals are validated against a fixed schema.
    """

    action_id: str = Field(
        ...,
        description="Predefined action identifier (e.g. 'restart_demo_service')",
    )
    target: str = Field(
        ...,
        description="Exact identifier of the target system (e.g. 'demo_service')",
    )
    reason: str = Field(
        ...,
        description="Human-readable justification for why this action is proposed",
    )
    parameters: Dict[str, Any] = Field(
        default_factory=dict,
        description="Optional action parameters (strictly validated by action handler)",
    )


class PolicyDecision(BaseModel):
    """Deterministic ruling returned by the Policy Engine."""

    allowed: bool
    reason: str
    rule_name: str
    timestamp: str = Field(default_factory=utc_now_iso)


class ExecutionResult(BaseModel):
    """Result of executing an allowlisted action."""

    success: bool
    action_id: str
    target: str
    message: str
    timestamp: str = Field(default_factory=utc_now_iso)
    details: Dict[str, Any] = Field(default_factory=dict)


class VerificationProbe(BaseModel):
    """Result of an individual post-action verification probe."""

    attempt: int
    healthy: bool
    status_code: Optional[int] = None
    response_time_ms: Optional[float] = None
    error: Optional[str] = None
    timestamp: str = Field(default_factory=utc_now_iso)


class VerificationResult(BaseModel):
    """Aggregated outcome of post-action health verification."""

    verified_healthy: bool
    total_attempts: int
    probes: List[VerificationProbe]
    summary: str


class AuditEntry(BaseModel):
    """Entry in the append-only audit trail."""

    id: Optional[int] = None
    incident_id: str
    timestamp: str = Field(default_factory=utc_now_iso)
    event_type: str
    actor: str
    details: Dict[str, Any] = Field(default_factory=dict)


class Incident(BaseModel):
    """Full operational incident model."""

    id: str
    service_name: str
    state: IncidentState
    failure_count: int
    error_details: str
    proposed_action: Optional[ProposedAction] = None
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    execution_result: Optional[ExecutionResult] = None
    verification_result: Optional[VerificationResult] = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


# API Request & Response Models


class ApproveRequest(BaseModel):
    approved_by: str = Field(
        default="human:operator",
        description="Identity of the operator granting approval",
    )
    notes: Optional[str] = Field(
        default="Approved via OpsMate API",
        description="Operator approval notes",
    )


class RejectRequest(BaseModel):
    rejected_by: str = Field(
        default="human:operator",
        description="Identity of the operator rejecting the proposal",
    )
    reason: str = Field(
        ...,
        description="Reason for rejecting the proposed remediation action",
    )


class SystemMetrics(BaseModel):
    cpu_percent: float
    memory_percent: float
    disk_percent: float


class StatusResponse(BaseModel):
    opsmate_status: str
    monitored_service: str
    demo_service_port: Optional[int] = None
    demo_service_health: Dict[str, Any]
    active_incidents_count: int
    host_metrics: SystemMetrics
    timestamp: str = Field(default_factory=utc_now_iso)

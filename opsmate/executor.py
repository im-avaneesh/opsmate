"""Action Executor & Post-Action Verification Engine.

Orchestrates:
1. Deterministic Policy Evaluation
2. State transition: APPROVED -> EXECUTING
3. Dispatch to allowlisted action handler
4. State transition: EXECUTING -> VERIFYING
5. Post-Action Health Verification probes
6. Final state transition: VERIFYING -> RESOLVED (or FAILED)
7. Audit trail recording for every stage
"""

import time
from typing import Optional
import httpx

from opsmate.actions.registry import get_action_handler
from opsmate.config import config
from opsmate.db import IncidentRepository
from opsmate.models import (
    AuditEntry,
    ExecutionResult,
    Incident,
    VerificationProbe,
    VerificationResult,
    utc_now_iso,
)
from opsmate.policy import _EXECUTION_LOCK, PolicyEngine, policy_engine
from opsmate.state_machine import IncidentState


class ExecutionError(Exception):
    """Raised when an error occurs during policy evaluation or action execution."""


class ExecutionLockBusyError(ExecutionError):
    """Raised when another remediation action already holds the execution lock."""


class ActionExecutor:
    """Safely executes allowlisted actions and verifies system recovery."""

    def __init__(
        self,
        repository: Optional[IncidentRepository] = None,
        policy: Optional[PolicyEngine] = None,
    ):
        self.repo = repository or IncidentRepository()
        self.policy = policy or policy_engine

    def is_busy(self) -> bool:
        """Return True if another remediation action is currently executing."""
        return _EXECUTION_LOCK.locked()

    def verify_service_health(
        self,
        health_url: Optional[str] = None,
        retries: Optional[int] = None,
        interval: Optional[float] = None,
    ) -> VerificationResult:
        """Poll the target health endpoint across several retry attempts."""
        url = health_url if health_url is not None else config.demo_service_health_url
        max_attempts = retries if retries is not None else config.verify_retries
        sleep_interval = (
            interval if interval is not None else config.verify_interval_seconds
        )

        probes = []
        is_healthy = False

        for attempt in range(1, max_attempts + 1):
            start = time.perf_counter()
            try:
                with httpx.Client(timeout=config.probe_timeout_seconds) as client:
                    resp = client.get(url)
                    elapsed = (time.perf_counter() - start) * 1000
                    if resp.status_code == 200:
                        probes.append(
                            VerificationProbe(
                                attempt=attempt,
                                healthy=True,
                                status_code=resp.status_code,
                                response_time_ms=round(elapsed, 2),
                            )
                        )
                        is_healthy = True
                        break
                    else:
                        probes.append(
                            VerificationProbe(
                                attempt=attempt,
                                healthy=False,
                                status_code=resp.status_code,
                                response_time_ms=round(elapsed, 2),
                                error=f"HTTP {resp.status_code}",
                            )
                        )
            except Exception as e:
                elapsed = (time.perf_counter() - start) * 1000
                probes.append(
                    VerificationProbe(
                        attempt=attempt,
                        healthy=False,
                        response_time_ms=round(elapsed, 2),
                        error=f"{type(e).__name__}: {str(e)}",
                    )
                )

            if attempt < max_attempts:
                time.sleep(sleep_interval)

        summary = (
            f"Service verified healthy after {len(probes)} attempt(s)"
            if is_healthy
            else f"Verification failed after {len(probes)} attempt(s)"
        )

        return VerificationResult(
            verified_healthy=is_healthy,
            total_attempts=len(probes),
            probes=probes,
            summary=summary,
        )

    def execute_and_verify(self, incident_id: str) -> Incident:
        """Execute the approved action for the incident and verify recovery."""
        incident = self.repo.get_incident(incident_id)
        if not incident:
            raise ExecutionError(f"Incident {incident_id} not found")

        # 1. Deterministic Policy Check
        decision = self.policy.evaluate(incident, check_lock=False)

        # Audit the policy decision
        self.repo.append_audit_log(
            AuditEntry(
                incident_id=incident.id,
                event_type="POLICY_EVALUATED",
                actor="system:policy",
                details={
                    "allowed": decision.allowed,
                    "reason": decision.reason,
                    "rule_name": decision.rule_name,
                },
            )
        )

        if not decision.allowed:
            # Policy denied execution
            self.repo.transition_state(incident.id, IncidentState.FAILED)
            self.repo.append_audit_log(
                AuditEntry(
                    incident_id=incident.id,
                    event_type="INCIDENT_FAILED",
                    actor="system:policy",
                    details={"reason": f"Policy denied: {decision.reason}"},
                )
            )
            return self.repo.get_incident(incident.id)  # type: ignore

        # 2. Acquire concurrency lock
        if not _EXECUTION_LOCK.acquire(blocking=False):
            raise ExecutionLockBusyError(
                "Execution lock is currently held by another task"
            )

        try:
            # 3. Transition to EXECUTING
            incident = self.repo.transition_state(
                incident.id, IncidentState.EXECUTING
            )
            self.repo.append_audit_log(
                AuditEntry(
                    incident_id=incident.id,
                    event_type="EXECUTION_STARTED",
                    actor="system:executor",
                    details={
                        "action_id": incident.proposed_action.action_id,  # type: ignore
                        "target": incident.proposed_action.target,  # type: ignore
                    },
                )
            )

            # 4. Dispatch and execute action handler
            handler = get_action_handler(incident.proposed_action.action_id)  # type: ignore
            if not handler:
                raise ExecutionError(
                    f"No handler found for action {incident.proposed_action.action_id}"  # type: ignore
                )

            exec_result: ExecutionResult
            try:
                exec_result = handler(
                    target=incident.proposed_action.target,  # type: ignore
                    parameters=incident.proposed_action.parameters,  # type: ignore
                )
            except Exception as e:
                exec_result = ExecutionResult(
                    success=False,
                    action_id=incident.proposed_action.action_id,  # type: ignore
                    target=incident.proposed_action.target,  # type: ignore
                    message=f"Action execution crashed: {e}",
                    details={"error": str(e), "error_type": type(e).__name__},
                )

            # 5. Transition to VERIFYING or FAILED if execution crashed
            if not exec_result.success:
                incident = self.repo.transition_state(
                    incident.id,
                    IncidentState.FAILED,
                    execution_result=exec_result,
                )
                self.repo.append_audit_log(
                    AuditEntry(
                        incident_id=incident.id,
                        event_type="INCIDENT_FAILED",
                        actor="system:executor",
                        details={"execution_result": exec_result.model_dump()},
                    )
                )
                return incident

            incident = self.repo.transition_state(
                incident.id,
                IncidentState.VERIFYING,
                execution_result=exec_result,
            )
            self.repo.append_audit_log(
                AuditEntry(
                    incident_id=incident.id,
                    event_type="EXECUTION_COMPLETED",
                    actor="system:executor",
                    details={"execution_result": exec_result.model_dump()},
                )
            )

            # 6. Grace period wait for process initialization
            time.sleep(config.restart_grace_period_seconds)

            # 7. Post-action verification probes
            verif_result = self.verify_service_health()

            if verif_result.verified_healthy:
                incident = self.repo.transition_state(
                    incident.id,
                    IncidentState.RESOLVED,
                    verification_result=verif_result,
                )
                self.repo.append_audit_log(
                    AuditEntry(
                        incident_id=incident.id,
                        event_type="VERIFICATION_PASSED",
                        actor="system:executor",
                        details={"summary": verif_result.summary},
                    )
                )
                self.repo.append_audit_log(
                    AuditEntry(
                        incident_id=incident.id,
                        event_type="INCIDENT_RESOLVED",
                        actor="system:executor",
                        details={"resolved": True},
                    )
                )
            else:
                incident = self.repo.transition_state(
                    incident.id,
                    IncidentState.FAILED,
                    verification_result=verif_result,
                )
                self.repo.append_audit_log(
                    AuditEntry(
                        incident_id=incident.id,
                        event_type="VERIFICATION_FAILED",
                        actor="system:executor",
                        details={
                            "summary": verif_result.summary,
                            "probes": [p.model_dump() for p in verif_result.probes],
                        },
                    )
                )
                self.repo.append_audit_log(
                    AuditEntry(
                        incident_id=incident.id,
                        event_type="INCIDENT_FAILED",
                        actor="system:executor",
                        details={"reason": "Service remained unhealthy post-remediation"},
                    )
                )

            return incident

        finally:
            _EXECUTION_LOCK.release()

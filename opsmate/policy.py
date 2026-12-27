"""Deterministic Policy Engine for OpsMate.

A rule-based detector proposes actions; the Policy Engine decides.
Deterministically validates proposals against strict safety invariants:
1. Action ID must be in the predefined allowlist.
2. Target must strictly match the permitted service.
3. Incident must be in the APPROVED state.
4. Human approval must be recorded.
5. Exactly one action execution per incident.
6. Target/action strings must be clean (no shell injection characters).
"""

import re
import threading
from typing import Optional

from opsmate.actions.registry import is_action_allowed
from opsmate.config import config
from opsmate.models import Incident, PolicyDecision, ProposedAction
from opsmate.state_machine import IncidentState

# Global execution lock to prevent concurrent remediations
_EXECUTION_LOCK = threading.Lock()

# Strict regex pattern for safe identifiers (alphanumeric, underscores, hyphens only)
SAFE_IDENTIFIER_PATTERN = re.compile(r"^[a-zA-Z0-9_\-]+$")


def is_safe_identifier(val: str) -> bool:
    """Return True if val contains only safe characters, preventing injection attempts."""
    if not val or len(val) > 100:
        return False
    return bool(SAFE_IDENTIFIER_PATTERN.match(val))


class PolicyEngine:
    """Evaluates proposed actions against deterministic safety policies."""

    def __init__(self, target_service_name: Optional[str] = None):
        self.allowed_target = target_service_name or config.demo_service_name

    def evaluate(
        self,
        incident: Incident,
        proposed_action: Optional[ProposedAction] = None,
        check_lock: bool = True,
    ) -> PolicyDecision:
        """Evaluate whether an action is permitted to execute.

        Returns PolicyDecision(allowed=True/False, reason=..., rule_name=...).
        """
        action = proposed_action or incident.proposed_action
        if not action:
            return PolicyDecision(
                allowed=False,
                reason="No remediation action has been proposed for this incident",
                rule_name="RULE_PROPOSAL_REQUIRED",
            )

        # 1. Clean identifier validation (anti-injection)
        if not is_safe_identifier(action.action_id):
            return PolicyDecision(
                allowed=False,
                reason=f"Action ID '{action.action_id}' contains unsafe characters or invalid syntax",
                rule_name="RULE_SAFE_IDENTIFIER",
            )

        if not is_safe_identifier(action.target):
            return PolicyDecision(
                allowed=False,
                reason=f"Target identifier '{action.target}' contains unsafe characters or invalid syntax",
                rule_name="RULE_SAFE_IDENTIFIER",
            )

        # 2. Allowlist Check
        if not is_action_allowed(action.action_id):
            return PolicyDecision(
                allowed=False,
                reason=f"Action ID '{action.action_id}' is not in the predefined action allowlist",
                rule_name="RULE_ALLOWLIST_CHECK",
            )

        # 3. Target Identity Check
        if action.target != self.allowed_target:
            return PolicyDecision(
                allowed=False,
                reason=f"Target '{action.target}' does not match permitted service '{self.allowed_target}'",
                rule_name="RULE_TARGET_VALIDATION",
            )

        # 4. State Machine Requirement: Must be APPROVED
        if incident.state != IncidentState.APPROVED:
            return PolicyDecision(
                allowed=False,
                reason=f"Incident is in state '{incident.state.value}'. Only APPROVED incidents may execute",
                rule_name="RULE_APPROVAL_STATE_REQUIRED",
            )

        # 5. Human Approval Verification
        if not incident.approved_by or not incident.approved_by.strip():
            return PolicyDecision(
                allowed=False,
                reason="Incident lacks a recorded human approver identity",
                rule_name="RULE_HUMAN_APPROVER_REQUIRED",
            )

        # 6. Single Remediation Guard: At most one execution per incident
        if incident.execution_result is not None:
            return PolicyDecision(
                allowed=False,
                reason="An action has already been executed for this incident. Repeated execution is disallowed",
                rule_name="RULE_SINGLE_REMEDIATION_PER_INCIDENT",
            )

        # 7. Concurrency Lock Check
        if check_lock and _EXECUTION_LOCK.locked():
            return PolicyDecision(
                allowed=False,
                reason="Another remediation action is currently executing. Concurrent execution is denied",
                rule_name="RULE_CONCURRENCY_LOCK",
            )

        return PolicyDecision(
            allowed=True,
            reason="All safety policy invariants satisfied. Execution permitted",
            rule_name="RULE_ALL_POLICIES_PASSED",
        )


# Global policy engine instance
policy_engine = PolicyEngine()

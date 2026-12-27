"""Unit tests for the deterministic Policy Engine."""

from opsmate.models import ExecutionResult, Incident, ProposedAction
from opsmate.policy import PolicyEngine
from opsmate.state_machine import IncidentState


def create_sample_incident(
    state: IncidentState = IncidentState.APPROVED,
    approved_by: str = "human:operator",
    action_id: str = "restart_demo_service",
    target: str = "demo_service",
    execution_result: bool = False,
) -> Incident:
    exec_res = None
    if execution_result:
        exec_res = ExecutionResult(
            success=True,
            action_id=action_id,
            target=target,
            message="Already executed",
        )

    return Incident(
        id="inc-test-01",
        service_name="demo_service",
        state=state,
        failure_count=3,
        error_details="HTTP 503",
        approved_by=approved_by,
        execution_result=exec_res,
        proposed_action=ProposedAction(
            action_id=action_id,
            target=target,
            reason="Service failure",
        ),
    )


def test_policy_allows_valid_approved_proposal():
    """Policy allows valid action, target, approval, and state."""
    engine = PolicyEngine(target_service_name="demo_service")
    incident = create_sample_incident()
    decision = engine.evaluate(incident)

    assert decision.allowed is True
    assert decision.rule_name == "RULE_ALL_POLICIES_PASSED"


def test_policy_denies_unknown_action():
    """Policy denies any action not present in the allowlist."""
    engine = PolicyEngine(target_service_name="demo_service")
    incident = create_sample_incident(action_id="reboot_host")
    decision = engine.evaluate(incident)

    assert decision.allowed is False
    assert decision.rule_name == "RULE_ALLOWLIST_CHECK"
    assert "not in the predefined action allowlist" in decision.reason


def test_policy_denies_wrong_target():
    """Policy denies actions targeting unapproved services."""
    engine = PolicyEngine(target_service_name="demo_service")
    incident = create_sample_incident(target="production_database")
    decision = engine.evaluate(incident)

    assert decision.allowed is False
    assert decision.rule_name == "RULE_TARGET_VALIDATION"
    assert "does not match permitted service" in decision.reason


def test_policy_denies_unapproved_state():
    """Policy denies execution if incident is not in APPROVED state."""
    engine = PolicyEngine(target_service_name="demo_service")

    # In ACTION_PROPOSED
    incident = create_sample_incident(state=IncidentState.ACTION_PROPOSED)
    decision = engine.evaluate(incident)
    assert decision.allowed is False
    assert decision.rule_name == "RULE_APPROVAL_STATE_REQUIRED"

    # In OPEN
    incident_open = create_sample_incident(state=IncidentState.OPEN)
    decision_open = engine.evaluate(incident_open)
    assert decision_open.allowed is False
    assert decision_open.rule_name == "RULE_APPROVAL_STATE_REQUIRED"


def test_policy_denies_missing_human_approver():
    """Policy denies execution if approved_by is missing or empty."""
    engine = PolicyEngine(target_service_name="demo_service")
    incident = create_sample_incident(approved_by="")
    decision = engine.evaluate(incident)

    assert decision.allowed is False
    assert decision.rule_name == "RULE_HUMAN_APPROVER_REQUIRED"


def test_policy_denies_second_execution():
    """Policy denies repeated executions on the same incident."""
    engine = PolicyEngine(target_service_name="demo_service")
    incident = create_sample_incident(execution_result=True)
    decision = engine.evaluate(incident)

    assert decision.allowed is False
    assert decision.rule_name == "RULE_SINGLE_REMEDIATION_PER_INCIDENT"
    assert "An action has already been executed" in decision.reason


def test_policy_denies_shell_injection_strings():
    """Policy rejects action or target containing command injection characters."""
    engine = PolicyEngine(target_service_name="demo_service")

    injection_actions = [
        "restart_demo_service; rm -rf /",
        "restart_demo_service && reboot",
        "`curl attacker.com`",
        "$(whoami)",
        "restart_demo_service|cat /etc/passwd",
    ]

    for malicious_action in injection_actions:
        incident = create_sample_incident(action_id=malicious_action)
        decision = engine.evaluate(incident)
        assert decision.allowed is False
        assert decision.rule_name == "RULE_SAFE_IDENTIFIER"

    injection_targets = [
        "demo_service; cat /etc/shadow",
        "demo_service $(id)",
        "demo_service > /dev/null",
    ]

    for malicious_target in injection_targets:
        incident = create_sample_incident(target=malicious_target)
        decision = engine.evaluate(incident)
        assert decision.allowed is False
        assert decision.rule_name == "RULE_SAFE_IDENTIFIER"

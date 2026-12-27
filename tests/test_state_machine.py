"""Unit tests for the incident state machine."""

import pytest
from opsmate.state_machine import (
    IncidentState,
    InvalidStateTransitionError,
    is_active,
    is_terminal,
    validate_transition,
)


def test_valid_transitions_succeed():
    """Verify standard happy-path and terminal state transitions."""
    # Standard lifecycle
    validate_transition(IncidentState.OPEN, IncidentState.ACTION_PROPOSED)
    validate_transition(IncidentState.ACTION_PROPOSED, IncidentState.APPROVED)
    validate_transition(IncidentState.APPROVED, IncidentState.EXECUTING)
    validate_transition(IncidentState.EXECUTING, IncidentState.VERIFYING)
    validate_transition(IncidentState.VERIFYING, IncidentState.RESOLVED)

    # Alternate valid branches
    validate_transition(IncidentState.ACTION_PROPOSED, IncidentState.REJECTED)
    validate_transition(IncidentState.APPROVED, IncidentState.FAILED)
    validate_transition(IncidentState.EXECUTING, IncidentState.FAILED)
    validate_transition(IncidentState.VERIFYING, IncidentState.FAILED)
    validate_transition(IncidentState.VERIFYING, IncidentState.ESCALATED)


def test_invalid_transitions_raise():
    """Verify that jumping states or illegal flows raise InvalidStateTransitionError."""
    # Cannot jump from OPEN directly to RESOLVED or EXECUTING
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(IncidentState.OPEN, IncidentState.RESOLVED)

    with pytest.raises(InvalidStateTransitionError):
        validate_transition(IncidentState.OPEN, IncidentState.EXECUTING)

    # Cannot jump from ACTION_PROPOSED directly to EXECUTING (must be APPROVED first)
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(
            IncidentState.ACTION_PROPOSED, IncidentState.EXECUTING
        )

    # Cannot transition out of terminal states
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(IncidentState.RESOLVED, IncidentState.OPEN)

    with pytest.raises(InvalidStateTransitionError):
        validate_transition(
            IncidentState.REJECTED, IncidentState.ACTION_PROPOSED
        )

    with pytest.raises(InvalidStateTransitionError):
        validate_transition(IncidentState.FAILED, IncidentState.APPROVED)


def test_state_predicates():
    """Verify active and terminal state categorizations."""
    assert is_active(IncidentState.OPEN) is True
    assert is_active(IncidentState.ACTION_PROPOSED) is True
    assert is_active(IncidentState.APPROVED) is True
    assert is_active(IncidentState.EXECUTING) is True
    assert is_active(IncidentState.VERIFYING) is True

    assert is_active(IncidentState.RESOLVED) is False
    assert is_active(IncidentState.REJECTED) is False
    assert is_active(IncidentState.FAILED) is False

    assert is_terminal(IncidentState.RESOLVED) is True
    assert is_terminal(IncidentState.REJECTED) is True
    assert is_terminal(IncidentState.FAILED) is True
    assert is_terminal(IncidentState.ESCALATED) is True
    assert is_terminal(IncidentState.OPEN) is False

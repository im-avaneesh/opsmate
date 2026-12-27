"""Incident Lifecycle State Machine.

Enforces strict, deterministic state transitions for operational incidents.
No incident can skip steps (e.g. going straight from OPEN to RESOLVED).
"""

from enum import Enum
from typing import Dict, Set


class IncidentState(str, Enum):
    OPEN = "OPEN"
    ACTION_PROPOSED = "ACTION_PROPOSED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RESOLVED = "RESOLVED"
    FAILED = "FAILED"
    ESCALATED = "ESCALATED"


class InvalidStateTransitionError(Exception):
    """Raised when an illegal state machine transition is attempted."""

    def __init__(self, current_state: IncidentState, next_state: IncidentState):
        self.current_state = current_state
        self.next_state = next_state
        super().__init__(
            f"Invalid incident state transition from '{current_state.value}' to '{next_state.value}'"
        )


# Mapping of each state to its allowed successor states
ALLOWED_TRANSITIONS: Dict[IncidentState, Set[IncidentState]] = {
    IncidentState.OPEN: {IncidentState.ACTION_PROPOSED},
    IncidentState.ACTION_PROPOSED: {
        IncidentState.APPROVED,
        IncidentState.REJECTED,
    },
    IncidentState.APPROVED: {IncidentState.EXECUTING, IncidentState.FAILED},
    IncidentState.REJECTED: set(),  # Terminal state
    IncidentState.EXECUTING: {IncidentState.VERIFYING, IncidentState.FAILED},
    IncidentState.VERIFYING: {
        IncidentState.RESOLVED,
        IncidentState.FAILED,
        IncidentState.ESCALATED,
    },
    IncidentState.RESOLVED: set(),  # Terminal state
    IncidentState.FAILED: set(),  # Terminal state
    IncidentState.ESCALATED: set(),  # Terminal state
}

# Active states represent an unresolved, ongoing incident workflow
ACTIVE_STATES: Set[IncidentState] = {
    IncidentState.OPEN,
    IncidentState.ACTION_PROPOSED,
    IncidentState.APPROVED,
    IncidentState.EXECUTING,
    IncidentState.VERIFYING,
}

TERMINAL_STATES: Set[IncidentState] = {
    IncidentState.RESOLVED,
    IncidentState.REJECTED,
    IncidentState.FAILED,
    IncidentState.ESCALATED,
}


def validate_transition(
    current_state: IncidentState, next_state: IncidentState
) -> None:
    """Validate that moving from current_state to next_state is legally permitted.

    Raises InvalidStateTransitionError if the transition is not in ALLOWED_TRANSITIONS.
    """
    allowed = ALLOWED_TRANSITIONS.get(current_state, set())
    if next_state not in allowed:
        raise InvalidStateTransitionError(current_state, next_state)


def is_active(state: IncidentState) -> bool:
    """Return True if the incident is currently in an active, unresolved state."""
    return state in ACTIVE_STATES


def is_terminal(state: IncidentState) -> bool:
    """Return True if the incident has reached a final terminal state."""
    return state in TERMINAL_STATES

"""Predefined Action Registry for OpsMate.

Only actions registered in this module can ever be executed by OpsMate.
No arbitrary commands or scripts can be registered.
"""

from typing import Any, Callable, Dict, List, Optional
from opsmate.actions.restart import restart_demo_service
from opsmate.models import ExecutionResult

# Fixed registry mapping action IDs to concrete Python functions
ACTION_REGISTRY: Dict[str, Callable[..., ExecutionResult]] = {
    "restart_demo_service": restart_demo_service,
}


def is_action_allowed(action_id: str) -> bool:
    """Return True if action_id exists in the predefined registry."""
    return action_id in ACTION_REGISTRY


def get_action_handler(
    action_id: str,
) -> Optional[Callable[..., ExecutionResult]]:
    """Return the executable handler for an allowed action ID, or None."""
    return ACTION_REGISTRY.get(action_id)


def list_allowed_actions() -> List[str]:
    """Return list of all registered action IDs."""
    return sorted(list(ACTION_REGISTRY.keys()))

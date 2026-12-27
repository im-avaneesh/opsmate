"""Shared pytest fixtures for OpsMate tests."""

import atexit
import os
from pathlib import Path
import socket
import tempfile
import pytest


def find_free_port() -> int:
    """Find a random free TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Configure isolated paths and a free port BEFORE any opsmate import,
# because opsmate.config.config reads environment variables at import time.
_TEST_SESSION_DIR = tempfile.TemporaryDirectory(prefix="opsmate-tests-")
atexit.register(_TEST_SESSION_DIR.cleanup)
_TEST_SESSION_PATH = Path(_TEST_SESSION_DIR.name)

os.environ["OPSMATE_DB_PATH"] = str(_TEST_SESSION_PATH / "opsmate.db")
os.environ["DEMO_SERVICE_PID_FILE"] = str(_TEST_SESSION_PATH / "demo_service.pid")
os.environ["DEMO_SERVICE_FAULT_FILE"] = str(_TEST_SESSION_PATH / "demo_service_fault.flag")
os.environ["DEMO_SERVICE_PORT"] = str(find_free_port())

from opsmate.config import Config  # noqa: E402
from opsmate.db import IncidentRepository, init_db  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_demo_fault_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Ensure tests never pick up lingering data/demo_service_fault.flag from workspace demos."""
    test_fault_file = tmp_path / "isolated_demo_service_fault.flag"
    monkeypatch.setenv("DEMO_SERVICE_FAULT_FILE", str(test_fault_file))


@pytest.fixture
def temp_db_path(tmp_path: Path) -> Path:
    """Return a temporary SQLite database path."""
    db_file = tmp_path / "test_opsmate.db"
    init_db(db_file)
    return db_file


@pytest.fixture
def temp_repo(temp_db_path: Path) -> IncidentRepository:
    """Return an IncidentRepository instance bound to a temporary database."""
    return IncidentRepository(db_path=temp_db_path)


@pytest.fixture
def test_config(tmp_path: Path) -> Config:
    """Return a Config instance using temporary files and directories."""
    return Config(
        db_path=tmp_path / "opsmate.db",
        demo_service_pid_file=tmp_path / "demo_service.pid",
        check_interval_seconds=0.1,
        probe_timeout_seconds=0.2,
        consecutive_failures_threshold=3,
        restart_grace_period_seconds=0.1,
        verify_retries=2,
        verify_interval_seconds=0.1,
    )

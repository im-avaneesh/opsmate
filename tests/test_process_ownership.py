"""Focused tests for process ownership and identity verification in OpsMate."""

from collections import namedtuple
import os
from pathlib import Path
from unittest.mock import MagicMock, patch
import psutil
import pytest

from opsmate.actions.restart import is_demo_service_process, stop_demo_service

UidTuple = namedtuple("uids", ["real", "effective", "saved"])


def test_is_demo_service_process_valid_current_user():
    """Verify True when process is running, cmdline contains demo_service, and owner is current user."""
    mock_proc = MagicMock(spec=psutil.Process)
    mock_proc.is_running.return_value = True
    mock_proc.cmdline.return_value = [
        "/path/to/.venv/bin/python",
        "-m",
        "opsmate.demo_service",
        "--port",
        "8001",
    ]
    if hasattr(os, "getuid"):
        mock_proc.uids.return_value = UidTuple(
            real=os.getuid(), effective=os.getuid(), saved=os.getuid()
        )
    else:
        mock_proc.username.return_value = psutil.Process().username()

    assert is_demo_service_process(mock_proc) is True


def test_is_demo_service_process_incorrect_cmdline():
    """Verify False when process cmdline does not contain opsmate.demo_service."""
    mock_proc = MagicMock(spec=psutil.Process)
    mock_proc.is_running.return_value = True
    mock_proc.cmdline.return_value = ["/bin/bash", "-c", "echo hello"]
    if hasattr(os, "getuid"):
        mock_proc.uids.return_value = UidTuple(
            real=os.getuid(), effective=os.getuid(), saved=os.getuid()
        )

    assert is_demo_service_process(mock_proc) is False

    # Empty cmdline
    mock_proc.cmdline.return_value = []
    assert is_demo_service_process(mock_proc) is False


def test_is_demo_service_process_different_owner():
    """Verify False when process owner is a different user (UID mismatch)."""
    mock_proc = MagicMock(spec=psutil.Process)
    mock_proc.is_running.return_value = True
    mock_proc.cmdline.return_value = [
        "/usr/bin/python3",
        "-m",
        "opsmate.demo_service",
    ]

    if hasattr(os, "getuid"):
        different_uid = os.getuid() + 9999
        mock_proc.uids.return_value = UidTuple(
            real=different_uid, effective=different_uid, saved=different_uid
        )
        assert is_demo_service_process(mock_proc) is False
    else:
        mock_proc.username.return_value = "DOMAIN\\different_unrelated_user"
        assert is_demo_service_process(mock_proc) is False


def test_is_demo_service_process_not_running():
    """Verify False if is_running returns False."""
    mock_proc = MagicMock(spec=psutil.Process)
    mock_proc.is_running.return_value = False
    mock_proc.cmdline.return_value = ["python", "-m", "opsmate.demo_service"]
    if hasattr(os, "getuid"):
        mock_proc.uids.return_value = UidTuple(
            real=os.getuid(), effective=os.getuid(), saved=os.getuid()
        )

    assert is_demo_service_process(mock_proc) is False


def test_is_demo_service_process_inaccessible_metadata():
    """Verify fail-closed (False) when process metadata raises AccessDenied, NoSuchProcess, or ZombieProcess."""
    mock_proc = MagicMock(spec=psutil.Process)
    mock_proc.is_running.return_value = True

    # AccessDenied on cmdline
    mock_proc.cmdline.side_effect = psutil.AccessDenied(pid=1234)
    assert is_demo_service_process(mock_proc) is False

    # Reset cmdline, test AccessDenied on uids
    mock_proc.cmdline.side_effect = None
    mock_proc.cmdline.return_value = ["python", "-m", "opsmate.demo_service"]
    if hasattr(os, "getuid"):
        mock_proc.uids.side_effect = psutil.AccessDenied(pid=1234)
        assert is_demo_service_process(mock_proc) is False

        mock_proc.uids.side_effect = psutil.ZombieProcess(pid=1234)
        assert is_demo_service_process(mock_proc) is False

        mock_proc.uids.side_effect = psutil.NoSuchProcess(pid=1234)
        assert is_demo_service_process(mock_proc) is False


def test_stop_demo_service_refuses_to_signal_unverified_process(tmp_path: Path):
    """Ensure stop_demo_service aborts with RuntimeError and NEVER signals an unverified process."""
    fake_pid = 99999
    pid_file = tmp_path / "demo.pid"
    pid_file.write_text(str(fake_pid))

    mock_proc = MagicMock(spec=psutil.Process)
    mock_proc.name.return_value = "unrelated_process"
    mock_proc.is_running.return_value = True
    mock_proc.cmdline.return_value = ["/usr/bin/some_daemon"]

    with patch("psutil.pid_exists", return_value=True):
        with patch("psutil.Process", return_value=mock_proc):
            with pytest.raises(RuntimeError) as exc_info:
                stop_demo_service(pid_file=pid_file)

            assert "SAFETY ABORT" in str(exc_info.value)
            # Ensure no signals were sent
            mock_proc.terminate.assert_not_called()
            mock_proc.kill.assert_not_called()

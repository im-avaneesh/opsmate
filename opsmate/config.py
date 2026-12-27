"""Configuration management for OpsMate.

Loads configuration from environment variables with sensible defaults.
All network endpoints are restricted to localhost (127.0.0.1) by default.
"""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Config:
    # OpsMate Control API
    api_host: str = os.getenv("OPSMATE_API_HOST", "127.0.0.1")
    api_port: int = int(os.getenv("OPSMATE_API_PORT", "8000"))
    db_path: Path = Path(os.getenv("OPSMATE_DB_PATH", "data/opsmate.db"))

    # Monitored Demo Service
    demo_service_name: str = "demo_service"
    demo_service_host: str = os.getenv("DEMO_SERVICE_HOST", "127.0.0.1")
    demo_service_port: int = int(os.getenv("DEMO_SERVICE_PORT", "8001"))
    demo_service_pid_file: Path = Path(
        os.getenv("DEMO_SERVICE_PID_FILE", "data/demo_service.pid")
    )
    demo_service_fault_file: Path = Path(
        os.getenv("DEMO_SERVICE_FAULT_FILE", "data/demo_service_fault.flag")
    )

    # Health Checking & Detection
    check_interval_seconds: float = float(
        os.getenv("CHECK_INTERVAL_SECONDS", "2.0")
    )
    probe_timeout_seconds: float = float(
        os.getenv("PROBE_TIMEOUT_SECONDS", "1.0")
    )
    consecutive_failures_threshold: int = int(
        os.getenv("CONSECUTIVE_FAILURES_THRESHOLD", "3")
    )

    # Execution & Verification
    restart_grace_period_seconds: float = float(
        os.getenv("RESTART_GRACE_PERIOD_SECONDS", "1.5")
    )
    verify_retries: int = int(os.getenv("VERIFY_RETRIES", "4"))
    verify_interval_seconds: float = float(
        os.getenv("VERIFY_INTERVAL_SECONDS", "1.0")
    )

    @property
    def demo_service_health_url(self) -> str:
        return f"http://{self.demo_service_host}:{self.demo_service_port}/health"

    @property
    def demo_service_base_url(self) -> str:
        return f"http://{self.demo_service_host}:{self.demo_service_port}"


# Global default configuration instance
config = Config()

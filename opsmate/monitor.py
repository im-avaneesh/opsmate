"""Monitoring and Incident Detection Engine.

Polls the target service, counts consecutive failures, prevents flapping,
and opens an incident only after reaching the sustained threshold.
Does not open duplicate incidents for an ongoing unresolved outage.
"""

from pathlib import Path
import threading
import time
from typing import Dict, Optional, Tuple
import uuid
import httpx
import psutil

from opsmate.config import config
from opsmate.db import IncidentRepository
from opsmate.models import (
    AuditEntry,
    Incident,
    ProposedAction,
    SystemMetrics,
    utc_now_iso,
)
from opsmate.state_machine import IncidentState


def get_system_metrics() -> SystemMetrics:
    """Collect local host metrics using psutil."""
    disk_root = Path.cwd().anchor or "/"
    return SystemMetrics(
        cpu_percent=psutil.cpu_percent(interval=None),
        memory_percent=psutil.virtual_memory().percent,
        disk_percent=psutil.disk_usage(disk_root).percent,
    )


class HealthProbeResult:
    """Represents the outcome of an individual health probe."""

    def __init__(
        self,
        healthy: bool,
        status_code: Optional[int] = None,
        error: Optional[str] = None,
        latency_ms: float = 0.0,
        timestamp: Optional[float] = None,
    ):
        self.healthy = healthy
        self.status_code = status_code
        self.error = error
        self.latency_ms = latency_ms
        self.timestamp = timestamp if timestamp is not None else time.monotonic()


_PROBE_CACHE_LOCK = threading.Lock()
_LATEST_PROBE_RESULT: Optional[HealthProbeResult] = None


def set_latest_probe(result: HealthProbeResult) -> None:
    """Store the most recent probe result from the background monitor loop."""
    global _LATEST_PROBE_RESULT
    with _PROBE_CACHE_LOCK:
        _LATEST_PROBE_RESULT = result


def get_latest_probe(max_age_seconds: float = 10.0) -> Optional[HealthProbeResult]:
    """Return the cached probe result if it exists and is newer than max_age_seconds."""
    with _PROBE_CACHE_LOCK:
        result = _LATEST_PROBE_RESULT
    if result is None:
        return None
    if time.monotonic() - result.timestamp > max_age_seconds:
        return None
    return result


class IncidentDetector:
    """Monitors service health and triggers incident opening on sustained failures."""

    def __init__(
        self,
        repository: Optional[IncidentRepository] = None,
        threshold: Optional[int] = None,
        health_url: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        self.repo = repository or IncidentRepository()
        self.threshold = (
            threshold if threshold is not None else config.consecutive_failures_threshold
        )
        self.health_url = (
            health_url if health_url is not None else config.demo_service_health_url
        )
        self.timeout = (
            timeout if timeout is not None else config.probe_timeout_seconds
        )
        self.consecutive_failures = 0
        self.last_error: Optional[str] = None
        self._last_incident_id: Optional[str] = None
        self._has_seen_healthy = False
        self._self_recovery_logged: set[str] = set()

    def probe(self) -> HealthProbeResult:
        """Execute a single health probe against the target URL."""
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.get(self.health_url)
                elapsed = (time.perf_counter() - start) * 1000
                if resp.status_code == 200:
                    return HealthProbeResult(
                        healthy=True,
                        status_code=resp.status_code,
                        latency_ms=elapsed,
                    )
                else:
                    return HealthProbeResult(
                        healthy=False,
                        status_code=resp.status_code,
                        error=f"HTTP status {resp.status_code}",
                        latency_ms=elapsed,
                    )
        except Exception as e:
            elapsed = (time.perf_counter() - start) * 1000
            return HealthProbeResult(
                healthy=False,
                error=f"{type(e).__name__}: {str(e)}",
                latency_ms=elapsed,
            )

    def check_and_detect(self) -> Optional[Incident]:
        """Perform a single check cycle and open/triage an incident if threshold reached.

        Returns the newly created Incident if one was opened, else None.
        """
        result = self.probe()
        set_latest_probe(result)

        if result.healthy:
            # Notify operators via audit log if an ACTION_PROPOSED incident self-recovered
            active = self.repo.get_active_incident_for_service(
                config.demo_service_name
            )
            if (
                active is not None
                and active.state == IncidentState.ACTION_PROPOSED
                and active.id not in self._self_recovery_logged
            ):
                self.repo.append_audit_log(
                    AuditEntry(
                        incident_id=active.id,
                        event_type="SERVICE_SELF_RECOVERED",
                        actor="system:detector",
                        details={
                            "note": "Target returned HTTP 200 while awaiting human decision",
                            "latency_ms": round(result.latency_ms, 2),
                        },
                    )
                )
                self._self_recovery_logged.add(active.id)

            # Recovery / Healthy heartbeat: reset streak and allow a future outage
            self.consecutive_failures = 0
            self.last_error = None
            self._last_incident_id = None
            self._has_seen_healthy = True
            return None

        # Failure recorded
        self.consecutive_failures += 1
        self.last_error = result.error or "Unknown failure"

        # Restore outage suppression across OpsMate restarts before a healthy probe is seen
        if self._last_incident_id is None and not self._has_seen_healthy:
            latest = self.repo.get_latest_incident_for_service(
                config.demo_service_name
            )
            if latest is not None and latest.state in (
                IncidentState.FAILED,
                IncidentState.REJECTED,
            ):
                self._last_incident_id = latest.id

        if self._last_incident_id is not None:
            last = self.repo.get_incident(self._last_incident_id)
            if last is not None and last.state == IncidentState.RESOLVED:
                # Previous incident was resolved; start a fresh failure streak
                # with this failed probe counting as 1.
                self._last_incident_id = None
                self.consecutive_failures = 1

        # Check if threshold reached
        if self.consecutive_failures >= self.threshold:
            # Check if there is already an active incident to avoid duplicates
            existing = self.repo.get_active_incident_for_service(
                config.demo_service_name
            )
            if existing:
                # An incident is already in progress for this ongoing outage
                return None
            if self._last_incident_id is not None:
                # Allow only one incident per outage until a healthy probe or RESOLVED
                return None

            # Open a new incident!
            incident_id = f"inc-{uuid.uuid4().hex[:8]}"
            incident = Incident(
                id=incident_id,
                service_name=config.demo_service_name,
                state=IncidentState.OPEN,
                failure_count=self.consecutive_failures,
                error_details=self.last_error,
            )
            self.repo.create_incident(incident)

            # Audit detection
            self.repo.append_audit_log(
                AuditEntry(
                    incident_id=incident.id,
                    event_type="INCIDENT_DETECTED",
                    actor="system:detector",
                    details={
                        "consecutive_failures": self.consecutive_failures,
                        "error_details": self.last_error,
                        "threshold": self.threshold,
                    },
                )
            )

            # Deterministic Triage Rule: Propose restart_demo_service
            proposal = ProposedAction(
                action_id="restart_demo_service",
                target=config.demo_service_name,
                reason=(
                    f"Target '{config.demo_service_name}' failed {self.consecutive_failures} "
                    f"consecutive health probes with error: {self.last_error}"
                ),
                parameters={"port": config.demo_service_port},
            )

            # Transition to ACTION_PROPOSED
            incident = self.repo.transition_state(
                incident.id,
                IncidentState.ACTION_PROPOSED,
                proposed_action=proposal,
            )

            # Audit proposal
            self.repo.append_audit_log(
                AuditEntry(
                    incident_id=incident.id,
                    event_type="ACTION_PROPOSED",
                    actor="system:triage",
                    details=proposal.model_dump(),
                )
            )

            self._last_incident_id = incident.id
            return incident

        return None


def run_monitor_loop(interval: Optional[float] = None, stop_event=None):
    """Run continuous monitoring loop."""
    check_interval = (
        interval if interval is not None else config.check_interval_seconds
    )
    detector = IncidentDetector()
    print(
        f"[monitor] Starting health checker for {detector.health_url} (Interval: {check_interval}s, Threshold: {detector.threshold})"
    )

    while True:
        if stop_event and stop_event.is_set():
            break
        try:
            opened = detector.check_and_detect()
            if opened:
                print(
                    f"[monitor] Opened incident {opened.id} (Proposed: {opened.proposed_action.action_id})"  # type: ignore
                )
        except Exception as e:
            print(f"[monitor] Error in check cycle: {e}")

        time.sleep(check_interval)


if __name__ == "__main__":
    run_monitor_loop()

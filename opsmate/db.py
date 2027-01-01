"""Database layer for OpsMate using standard library sqlite3.

Implements Write-Ahead Logging (WAL) for concurrency, foreign key enforcement,
and transactional state transitions with append-only audit logging.
"""

import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional

from opsmate.config import config
from opsmate.models import (
    AuditEntry,
    ExecutionResult,
    Incident,
    ProposedAction,
    VerificationResult,
    utc_now_iso,
)
from opsmate.state_machine import (
    ACTIVE_STATES,
    IncidentState,
    validate_transition,
)


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Return an open sqlite3 connection configured with WAL mode."""
    target_path = db_path or config.db_path
    target_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(
        str(target_path),
        timeout=10.0,
        isolation_level=None,  # Autocommit mode; we manage transactions explicitly
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    """Initialize SQLite database tables if they do not exist."""
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY,
                service_name TEXT NOT NULL,
                state TEXT NOT NULL,
                failure_count INTEGER NOT NULL,
                error_details TEXT NOT NULL,
                proposed_action TEXT,
                approved_by TEXT,
                approved_at TEXT,
                execution_result TEXT,
                verification_result TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor TEXT NOT NULL,
                details TEXT NOT NULL,
                FOREIGN KEY (incident_id) REFERENCES incidents (id) ON DELETE CASCADE
            );
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_incidents_service_state 
            ON incidents (service_name, state);
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_audit_incident_id 
            ON audit_log (incident_id, id);
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
            BEFORE UPDATE ON audit_log
            BEGIN
                SELECT RAISE(ABORT, 'audit_log is append-only');
            END;
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
            BEFORE DELETE ON audit_log
            BEGIN
                SELECT RAISE(ABORT, 'audit_log is append-only');
            END;
            """
        )
        conn.execute("COMMIT;")
    except Exception:
        conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def _row_to_incident(row: sqlite3.Row) -> Incident:
    """Helper to convert a sqlite3.Row into an Incident Pydantic model."""
    proposed_action = None
    if row["proposed_action"]:
        proposed_action = ProposedAction.model_validate_json(
            row["proposed_action"]
        )

    execution_result = None
    if row["execution_result"]:
        execution_result = ExecutionResult.model_validate_json(
            row["execution_result"]
        )

    verification_result = None
    if row["verification_result"]:
        verification_result = VerificationResult.model_validate_json(
            row["verification_result"]
        )

    return Incident(
        id=row["id"],
        service_name=row["service_name"],
        state=IncidentState(row["state"]),
        failure_count=row["failure_count"],
        error_details=row["error_details"],
        proposed_action=proposed_action,
        approved_by=row["approved_by"],
        approved_at=row["approved_at"],
        execution_result=execution_result,
        verification_result=verification_result,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class IncidentRepository:
    """Data access object for managing incidents and audit log records."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or config.db_path
        init_db(self.db_path)

    def create_incident(self, incident: Incident) -> Incident:
        """Insert a newly detected incident."""
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                INSERT INTO incidents (
                    id, service_name, state, failure_count, error_details,
                    proposed_action, approved_by, approved_at,
                    execution_result, verification_result, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    incident.id,
                    incident.service_name,
                    incident.state.value,
                    incident.failure_count,
                    incident.error_details,
                    incident.proposed_action.model_dump_json()
                    if incident.proposed_action
                    else None,
                    incident.approved_by,
                    incident.approved_at,
                    incident.execution_result.model_dump_json()
                    if incident.execution_result
                    else None,
                    incident.verification_result.model_dump_json()
                    if incident.verification_result
                    else None,
                    incident.created_at,
                    incident.updated_at,
                ),
            )
            conn.execute("COMMIT;")
            return incident
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        """Fetch an incident by its unique ID."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.execute(
                "SELECT * FROM incidents WHERE id = ?", (incident_id,)
            )
            row = cursor.fetchone()
            if not row:
                return None
            return _row_to_incident(row)
        finally:
            conn.close()

    def get_active_incident_for_service(
        self, service_name: str
    ) -> Optional[Incident]:
        """Return the active incident for a service, if any exists."""
        conn = get_connection(self.db_path)
        try:
            placeholders = ",".join("?" for _ in ACTIVE_STATES)
            query = f"""
                SELECT * FROM incidents 
                WHERE service_name = ? AND state IN ({placeholders})
                ORDER BY created_at DESC LIMIT 1
            """
            cursor = conn.execute(
                query, [service_name] + [s.value for s in ACTIVE_STATES]
            )
            row = cursor.fetchone()
            if not row:
                return None
            return _row_to_incident(row)
        finally:
            conn.close()

    def get_latest_incident_for_service(
        self, service_name: str
    ) -> Optional[Incident]:
        """Return the most recently created incident for a service, regardless of state."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM incidents
                WHERE service_name = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (service_name,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return _row_to_incident(row)
        finally:
            conn.close()

    def list_incidents(
        self, state: Optional[IncidentState] = None
    ) -> List[Incident]:
        """List all incidents ordered from newest to oldest."""
        conn = get_connection(self.db_path)
        try:
            if state:
                cursor = conn.execute(
                    "SELECT * FROM incidents WHERE state = ? ORDER BY created_at DESC",
                    (state.value,),
                )
            else:
                cursor = conn.execute(
                    "SELECT * FROM incidents ORDER BY created_at DESC"
                )
            rows = cursor.fetchall()
            return [_row_to_incident(r) for r in rows]
        finally:
            conn.close()

    def transition_state(
        self,
        incident_id: str,
        new_state: IncidentState,
        *,
        proposed_action: Optional[ProposedAction] = None,
        approved_by: Optional[str] = None,
        approved_at: Optional[str] = None,
        execution_result: Optional[ExecutionResult] = None,
        verification_result: Optional[VerificationResult] = None,
    ) -> Incident:
        """Safely transition an incident's state, enforcing state machine rules."""
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute(
                "SELECT * FROM incidents WHERE id = ?", (incident_id,)
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"Incident {incident_id} not found")

            current_incident = _row_to_incident(row)
            validate_transition(current_incident.state, new_state)

            now = utc_now_iso()
            p_action_str = (
                proposed_action.model_dump_json()
                if proposed_action is not None
                else row["proposed_action"]
            )
            app_by = approved_by if approved_by is not None else row["approved_by"]
            app_at = approved_at if approved_at is not None else row["approved_at"]
            exec_str = (
                execution_result.model_dump_json()
                if execution_result is not None
                else row["execution_result"]
            )
            verif_str = (
                verification_result.model_dump_json()
                if verification_result is not None
                else row["verification_result"]
            )

            conn.execute(
                """
                UPDATE incidents SET
                    state = ?,
                    proposed_action = ?,
                    approved_by = ?,
                    approved_at = ?,
                    execution_result = ?,
                    verification_result = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_state.value,
                    p_action_str,
                    app_by,
                    app_at,
                    exec_str,
                    verif_str,
                    now,
                    incident_id,
                ),
            )
            updated_row = conn.execute(
                "SELECT * FROM incidents WHERE id = ?", (incident_id,)
            ).fetchone()
            conn.execute("COMMIT;")
            return _row_to_incident(updated_row)
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def append_audit_log(self, entry: AuditEntry) -> AuditEntry:
        """Append an entry to the audit_log table."""
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute(
                """
                INSERT INTO audit_log (incident_id, timestamp, event_type, actor, details)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    entry.incident_id,
                    entry.timestamp,
                    entry.event_type,
                    entry.actor,
                    json.dumps(entry.details),
                ),
            )
            entry.id = cursor.lastrowid
            conn.execute("COMMIT;")
            return entry
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def get_audit_trail(self, incident_id: str) -> List[AuditEntry]:
        """Fetch all audit records for an incident in chronological order."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.execute(
                "SELECT * FROM audit_log WHERE incident_id = ? ORDER BY id ASC",
                (incident_id,),
            )
            rows = cursor.fetchall()
            return [
                AuditEntry(
                    id=r["id"],
                    incident_id=r["incident_id"],
                    timestamp=r["timestamp"],
                    event_type=r["event_type"],
                    actor=r["actor"],
                    details=json.loads(r["details"]),
                )
                for r in rows
            ]
        finally:
            conn.close()

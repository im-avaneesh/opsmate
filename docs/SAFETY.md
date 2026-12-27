# OpsMate: Safety Model & Rules

> **Core Principle:** A rule-based detector proposes an action; a deterministic policy engine decides whether it may run. Nothing executes arbitrary shell commands.

OpsMate is a local prototype intended for demonstration on `127.0.0.1`. It has no authentication on the API or dashboard and is not designed for public exposure.

---

## 1. Threat Model

The safety controls address these risks for a local automated-remediation prototype:

1. **Unsafe Action or Injection Strings:** Unexpected action IDs, target names, or shell metacharacters reaching execution.
2. **Signaling the Wrong Process:** A recycled PID causing `SIGTERM`/`SIGKILL` to hit an unrelated process.
3. **Flapping & Duplicate Actions:** Opening repeated incidents for one outage or running multiple restarts for the same incident.
4. **False-Positive Resolution:** Marking an incident `RESOLVED` even though the service is still unhealthy after restart.
5. **Unapproved or Interrupted Execution:** Running a restart without human sign-off, or silently re-running a restart after OpsMate itself restarts.

---

## 2. Safety Rules, Enforcement, and Test Coverage

| Rule # | Requirement | How It Is Enforced in Code | Automated Test Coverage |
| :--- | :--- | :--- | :--- |
| **SR-1** | **No Arbitrary Shell Execution** | `opsmate/actions/restart.py` spawns processes with an explicit list (`[sys.executable, "-m", "opsmate.demo_service", ...]`) and default `shell=False`. No `shell=True`, `eval()`, or `exec()` is used in the codebase. | **Not covered by an automated test.** (No test inspects subprocess arguments or statically scans for `shell=True`.) |
| **SR-2** | **Allowlist-Only Actions** | `ACTION_REGISTRY` in `opsmate/actions/registry.py` contains only `restart_demo_service`. `PolicyEngine.evaluate()` checks `is_safe_identifier()` and `is_action_allowed()`. | `tests/test_policy.py::test_policy_denies_unknown_action`, `tests/test_policy.py::test_policy_denies_shell_injection_strings`. |
| **SR-3** | **Strict Target Validation** | `PolicyEngine.evaluate()` requires `action.target == self.allowed_target` (`demo_service`) after `is_safe_identifier()`. `restart_demo_service()` also rejects mismatched targets with `ValueError`. | `tests/test_policy.py::test_policy_denies_wrong_target`, `tests/test_policy.py::test_policy_denies_shell_injection_strings`. |
| **SR-4** | **Verified Process Ownership (and Zombie Handling)** | Before signaling a live PID, `stop_demo_service()` calls `is_demo_service_process(proc)`, checking `proc.is_running()`, `"opsmate.demo_service"` in `proc.cmdline()`, and `proc.uids().real == os.getuid()` on POSIX (or non-empty `proc.username()` fallback), failing closed on metadata errors and raising `RuntimeError("SAFETY ABORT: ...")`. Zombies (`STATUS_ZOMBIE` / `ZombieProcess`) are treated as already dead: no signal is sent and the PID file is removed. | `tests/test_process_ownership.py` (`test_is_demo_service_process_valid_current_user`, `test_is_demo_service_process_incorrect_cmdline`, `test_is_demo_service_process_different_owner`, `test_is_demo_service_process_not_running`, `test_is_demo_service_process_inaccessible_metadata`, `test_stop_demo_service_refuses_to_signal_unverified_process`) and `tests/test_integration.py::test_second_crash_can_be_recovered`. |
| **SR-5** | **Explicit Human Approval** | `PolicyEngine.evaluate()` requires `incident.state == IncidentState.APPROVED` and a non-empty `incident.approved_by`. The API only accepts approval in `ACTION_PROPOSED`. Note: the API does not authenticate callers. | `tests/test_policy.py::test_policy_denies_unapproved_state`, `tests/test_policy.py::test_policy_denies_missing_human_approver`, `tests/test_api.py::test_api_reject_flow`. |
| **SR-6** | **Single Remediation Per Incident** | `PolicyEngine.evaluate()` denies execution if `incident.execution_result is not None`. The API returns HTTP 409 when approving an incident not in `ACTION_PROPOSED`. | `tests/test_policy.py::test_policy_denies_second_execution`, `tests/test_api.py::test_api_approve_twice_returns_409`. |
| **SR-7** | **Single-Process Execution Lock** | `ActionExecutor.execute_and_verify()` acquires the module-level `threading.Lock` (`_EXECUTION_LOCK`) non-blockingly and raises `ExecutionError` if already held. `PolicyEngine.evaluate(..., check_lock=True)` also checks `_EXECUTION_LOCK.locked()`. This lock only protects within a single OpsMate process. | **Not covered by an automated test.** (No test asserts concurrent execution is rejected while `_EXECUTION_LOCK` is held.) |
| **SR-8** | **Untrusted Output Handling** | Error strings and probe outputs are stored as JSON strings in SQLite and never passed to a shell or evaluated as code. The dashboard renders values through `escapeHtml()`. | **Not covered by an automated test.** (No test exercises escaping of untrusted error strings in audit logs or HTML.) |
| **SR-9** | **Mandatory Post-Action Verification** | `ALLOWED_TRANSITIONS` prevents moving directly from `EXECUTING` to `RESOLVED`. `ActionExecutor` sleeps for `restart_grace_period_seconds` (default 1.5s) and polls `/health` up to `verify_retries` (default 4) times. The first HTTP 200 marks `RESOLVED`; otherwise it marks `FAILED` without auto-retry. | `tests/test_state_machine.py::test_invalid_transitions_raise`, `tests/test_executor.py::test_executor_failure_path_marks_failed_never_resolved`, `tests/test_executor.py::test_executor_action_crash_marks_failed`, `tests/test_failed_recovery.py::test_persistent_failure_recovery_fails_verification`. |
| **SR-10** | **Append-Only Audit Log (Application Code)** | `IncidentRepository` only provides `append_audit_log()` and `get_audit_trail()`; it has no update or delete methods for `audit_log`. There are no SQLite triggers or cryptographic checks protecting rows from direct database modification. | Presence of key events is checked in `tests/test_executor.py::test_executor_success_path_marks_resolved`, `tests/test_executor.py::test_executor_failure_path_marks_failed_never_resolved`, `tests/test_failed_recovery.py::test_persistent_failure_recovery_fails_verification`, `tests/test_integration.py::test_full_lifecycle_real_subprocess`, `tests/test_api.py::test_api_approve_success_flow`, `tests/test_api.py::test_api_reject_flow`, and `tests/test_api.py::test_startup_marks_interrupted_incidents_failed_and_leaves_proposed`. **Append-only enforcement at the DB level is not implemented or tested.** |
| **SR-11** | **No Auto-Retry of Interrupted Incidents** | On API startup (before the monitor starts), `recover_interrupted_incidents()` transitions `APPROVED`, `EXECUTING`, and `VERIFYING` incidents to `FAILED` with an `INCIDENT_INTERRUPTED` audit entry. It never re-runs the restart. | `tests/test_api.py::test_startup_marks_interrupted_incidents_failed_and_leaves_proposed`. |
| **SR-12** | **One Incident Per Outage** | `IncidentDetector` suppresses repeat incidents after `FAILED` or `REJECTED` in the same outage until a healthy probe arrives. After `RESOLVED`, the next failed probe resets the failure streak to `1`, requiring `threshold` (default 3) new failures. | `tests/test_detection.py::test_no_incident_below_threshold`, `tests/test_detection.py::test_no_duplicate_incident_for_ongoing_failure`, `tests/test_detection.py::test_no_repeat_incident_after_failed_in_same_outage`, `tests/test_detection.py::test_no_repeat_incident_after_rejected_in_same_outage`, `tests/test_detection.py::test_new_outage_after_healthy_probe_opens_incident`, `tests/test_detection.py::test_new_failure_after_resolved_requires_three_new_failures`. |

---

## 3. Allowlisted Action Model

Proposals are typed Pydantic models (`opsmate/models.py`):

```python
class ProposedAction(BaseModel):
    action_id: str
    target: str
    reason: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
```

`PolicyEngine.evaluate()` evaluates these rules in order:

```text
1. proposal exists                              -> RULE_PROPOSAL_REQUIRED
2. action_id and target match ^[a-zA-Z0-9_\-]+$ -> RULE_SAFE_IDENTIFIER (length 1..100)
3. action_id in ACTION_REGISTRY                 -> RULE_ALLOWLIST_CHECK
4. target == allowed_target ("demo_service")    -> RULE_TARGET_VALIDATION
5. incident.state == APPROVED                   -> RULE_APPROVAL_STATE_REQUIRED
6. incident.approved_by is non-empty            -> RULE_HUMAN_APPROVER_REQUIRED
7. incident.execution_result is None            -> RULE_SINGLE_REMEDIATION_PER_INCIDENT
8. lock not held (when check_lock=True)         -> RULE_CONCURRENCY_LOCK
```

Note that `ActionExecutor.execute_and_verify()` passes `check_lock=False` to `evaluate()` and then acquires `_EXECUTION_LOCK` itself via `acquire(blocking=False)`, raising `ExecutionError` if another action is running.

---

## 4. Local Isolation Boundaries

- **Localhost binding:** `demo_service.py` enforces `--host` in `("127.0.0.1", "localhost")`. `scripts/start.sh` and `opsmate/config.py` default both services to `127.0.0.1` (`api.py` itself does not enforce the host flag if started manually with another `--host`).
- **Workspace paths:** Runtime files live in `data/` (`opsmate.db`, `demo_service.pid`, `opsmate_api.pid`, `demo_service_fault.flag`) and `logs/`. All are gitignored.
- **No system services or privileges:** OpsMate never interacts with `launchd`, `systemd`, or `sudo`.

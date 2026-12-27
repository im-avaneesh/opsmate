# OpsMate: Safety & Operational Rules

> **Canonical Specification:** [`docs/SAFETY.md`](docs/SAFETY.md)

---

## 1. Safety Invariants (SR-1 through SR-10)

| Rule | Short Description | Enforcement Mechanism |
| :--- | :--- | :--- |
| **SR-1: No Arbitrary Shell** | `shell=True`, `eval()`, and `exec()` are forbidden. | Explicit argument lists (`[sys.executable, ...]`). Verified by static audit and tests. |
| **SR-2: Allowlist-Only Actions** | Only predefined action IDs can execute. | `ActionRegistry` dictionary check in `PolicyEngine`. |
| **SR-3: Strict Target Identity** | Actions cannot target arbitrary hosts or services. | Target identifier must strictly match `"demo_service"`. |
| **SR-4: Verified Process Ownership** | OpsMate never signals unverified processes. | `is_demo_service_process()` asserts running state, `opsmate.demo_service` in cmdline, and `proc.uids().real == os.getuid()`. Fails closed. |
| **SR-5: Mandatory Human Approval** | Zero autonomous remediation without human sign-off. | Policy requires `incident.state == APPROVED` and non-empty `approved_by`. |
| **SR-6: Single Remediation Guard** | Exactly one action allowed per incident. | Policy rejects execution if `incident.execution_result` is not null. |
| **SR-7: Execution Mutual Exclusion** | No concurrent remediations permitted. | Global thread lock `_EXECUTION_LOCK` in executor. |
| **SR-8: Untrusted Data Handling** | External logs/errors treated as raw strings. | Escaped and stored in JSON fields; never parsed as shell commands. |
| **SR-9: Closed-Loop Post-Verification** | Remediation must be verified before resolution. | Polling `/health`; transitions to `RESOLVED` on 200, `FAILED` otherwise. |
| **SR-10: Immutable Audit Ledger** | Complete accountability and non-repudiation. | Append-only `audit_log` table storing all events chronologically. |

For the complete threat model and testing proofs, consult [`docs/SAFETY.md`](docs/SAFETY.md).

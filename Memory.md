# OpsMate: Engineering Memory & Context

> **Project:** OpsMate — Local-First AIOps Prototype  
> **Environment:** macOS 27.0.1 (arm64, Apple Silicon), Python 3.11.17  
> **Last Updated:** October 24, 2026

---

## 1. Project Context & Current State

- **Goal:** Local-first prototype demonstrating:
  `Monitor → Detect → Investigate → Propose → Approve → Execute → Verify → Audit`
- **Core Principle:** The LLM proposes; a deterministic policy engine decides. Zero shell access, zero `shell=True`.
- **Milestone 1 Status:** **100% COMPLETED, AUDITED, AND VERIFIED.**
- **Test Suite Status:** 30 automated pytest tests passing cleanly across 6 test modules in ~17s.

---

## 2. Audit Fixes Implemented (Post-M1 Review)

1. **Fix 1: Process Ownership Verification (`opsmate/actions/restart.py`)**  
   - Implemented POSIX process ownership validation in `is_demo_service_process()` asserting `proc.uids().real == os.getuid()`.
   - Added fail-closed exception handling for `AccessDenied`, `NoSuchProcess`, and `ZombieProcess`.
   - Added 6 dedicated unit tests in `tests/test_process_ownership.py` verifying current user, incorrect cmdline, mismatched UID, not running, inaccessible metadata, and refusal to signal unverified PIDs.
2. **Fix 2: Documentation Alignment & Root-Level Specifications**  
   - Corrected `docs/ARCHITECTURE.md` API specification: removed phantom `POST /incidents/{id}/execute` endpoint and documented synchronous execution within `POST /incidents/{id}/approve`.
   - Updated `docs/SAFETY.md` and `docs/LEARNING.md` to reflect the exact process ownership check (`proc.uids().real == os.getuid()`).
   - Created synchronized root-level documentation files: `PRD.md`, `Architecture.md`, `Rules.md`, `Phases.md`, `Design.md`, and `Memory.md`.
3. **Fix 3: Demonstrable Failed-Recovery Scenario**  
   - Implemented persistent failure mechanism in `opsmate/demo_service.py` via `POST /break/persistent` writing `data/demo_service_fault.flag`.
   - Restarting the demo service leaves the persistent fault intact, causing post-action verification to fail.
   - Executor safely transitions incident to `FAILED` (never `RESOLVED`) and writes `VERIFICATION_FAILED` and `INCIDENT_FAILED` to the audit log without retrying.
   - Added automated integration test in `tests/test_failed_recovery.py` and CLI command `./scripts/break_service.sh persistent`.

---

## 3. Verified Demo Commands & Outcomes

### Demo A: Successful Recovery Path
```bash
./scripts/reset.sh
./scripts/start.sh
./scripts/break_service.sh error
# Wait 6s for detection
./scripts/list_incidents.sh    # State: ACTION_PROPOSED
./scripts/approve_incident.sh  # State: RESOLVED (verified 200 OK)
./scripts/reset.sh
```

### Demo B: Failed Recovery Path (Unrecoverable Outage)
```bash
./scripts/reset.sh
./scripts/start.sh
./scripts/break_service.sh persistent
# Wait 6s for detection
./scripts/list_incidents.sh    # State: ACTION_PROPOSED
./scripts/approve_incident.sh  # State: FAILED (verification failed, never resolved)
./scripts/reset.sh
```

---

## 4. Active Constraints & Boundaries

- Zero external shell commands.
- All network operations bound strictly to `127.0.0.1`.
- Milestone 2 (TF-IDF runbook retrieval, Gemini integration) must not be started until explicitly requested.

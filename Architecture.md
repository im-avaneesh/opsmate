# OpsMate: Architecture Overview

> **Canonical Specification:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

---

## 1. System Topology

OpsMate operates two distinct processes bound strictly to `127.0.0.1`:
1. **Target Managed System (Demo Service - `:8001`):** Microservice controlled and tracked by OpsMate via PID files and process verification.
2. **Control Plane (OpsMate API & Monitor - `:8000`):** FastAPI control plane hosting the background monitor thread, SQLite WAL persistence layer, deterministic policy engine, and action executor.

---

## 2. Core Architectural Components

- **Monitoring & Detector ([`opsmate/monitor.py`](opsmate/monitor.py)):** Health probes with configurable failure thresholds ($N=3$) and duplicate suppression.
- **SQLite WAL Database ([`opsmate/db.py`](opsmate/db.py)):** Shared single source of truth for incidents and append-only audit trail.
- **Incident State Machine ([`opsmate/state_machine.py`](opsmate/state_machine.py)):** Strict directed acyclic graph enforcing illegal transition rejection (`OPEN` $\to$ `ACTION_PROPOSED` $\to$ `APPROVED` $\to$ `EXECUTING` $\to$ `VERIFYING` $\to$ `RESOLVED` / `FAILED`).
- **Policy Engine ([`opsmate/policy.py`](opsmate/policy.py)):** Deterministic gatekeeper validating allowlist, target, approval, and concurrency locks.
- **Action Registry ([`opsmate/actions/registry.py`](opsmate/actions/registry.py)):** Allowlist mapping `"restart_demo_service"` to a fixed Python function.
- **Action Executor ([`opsmate/executor.py`](opsmate/executor.py)):** Closed-loop runner executing restarts and polling post-verification health probes.

For full schemas, Mermaid diagrams, and forward compatibility notes for M2/M3, consult the canonical [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

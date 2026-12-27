# OpsMate: Development Phases & Milestone Roadmap

> **Canonical Specification:** [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md)

---

## Roadmap Overview

| Milestone | Scope & Deliverables | Status |
| :--- | :--- | :--- |
| **Milestone 1: The First Vertical Slice** | Demo service (:8001), health monitor, SQLite WAL DB, FSM, Policy Engine, Allowlist restart, Human approval API, Post-verification, Audit trail, Demo scripts. | **COMPLETED & TESTED** |
| **Milestone 2: Runbooks & Retrieval-Augmented Triage** | Markdown runbooks in `runbooks/`, local TF-IDF retrieval via `scikit-learn`, structured proposal interface, optional Gemini with deterministic fallback. | **PLANNED** |
| **Milestone 3: Interactive Operations Dashboard** | Streamlit UI displaying real-time service health, host metrics, active incidents, and a one-click approval button. | **PLANNED** |
| **Milestone 4: Chaos Scenarios & Hardening** | Fault injection scenarios (partial disk fill, memory leak simulation, network latency) and end-to-end chaos tests. | **PLANNED** |

For task-level breakdowns and architectural decision rationales, consult [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

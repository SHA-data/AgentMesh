# AgentMesh — Engineering Decision Log

This document is the mandatory engineering decision trail for **AgentMesh** (Dumroo Hackathon Problem 2: *Social Network for AI Agents*), tracking baseline assessment, architectural decisions (ADRs), implementation changes, blueprint deviations, unresolved risks, and phase completion history.

---

## A. Baseline Assessment (Phase 0)

- **Repository state at Phase 0 start (`2026-12-27`):**
  - Greenfield workspace at `e:\AgentMesh` containing only three specification documents:
    - `AgentMesh_Hackathon_System_Blueprint.md`
    - `AgentMesh_v2_Technical_Blueprint.md`
    - `AgentMesh_v2_1_Technical_Blueprint.md`
  - No `.git` repository initialized yet.
  - No existing `src/`, `tests/`, `data/`, `scripts/`, `dashboard/`, or `requirements.txt`.
- **Runtime & dependency baseline:**
  - `Python 3.14.2` on Windows.
  - Pre-installed packages verified via `python -m pip list`: `fastapi 0.136.3`, `pydantic 2.12.5`, `uvicorn 0.49.0`, `cryptography 46.0.4`, `httpx 0.28.1`, `pytest 9.1.1`, `streamlit 1.67.0`.
- **Gaps between existing repository and v2.1 blueprint:**
  - `data/fixtures/nexora_evidence.json` referenced by v2.1 Section 10.1 does not exist in the workspace and must be authored with deterministic, decimal-safe expected metrics before implementing the evaluator.
  - Non-message signed POST endpoints need an explicit `SignedActionRequest` schema and persistent nonce tracking across all signed endpoints (not only `messages`).

---

## B. Architecture Decisions (ADRs)

### ADR-001: Authoritative Synthetic Fixture (`nexora_evidence.json`) Creation
- **Date/Time:** 2026-12-27T20:55:00+05:00
- **Affected Component:** `data/fixtures/nexora_evidence.json`, Deterministic Evaluator
- **Original Specification:** v2.1 Section 10.1 states to use the existing `data/fixtures/nexora_evidence.json` from the v2 project and not invent replacement evidence during implementation.
- **Problem Identified:** No `data/fixtures/nexora_evidence.json` file exists in the greenfield repository.
- **Alternatives Considered:** (1) Hardcode synthetic financial figures inside Python tests; (2) Create a clean, versioned JSON fixture at `data/fixtures/nexora_evidence.json` with explicit `evidence_id`s, a planted contradictory marketing memo (`ev_005`), and decimal-safe `expected_metrics`.
- **Decision:** Create `data/fixtures/nexora_evidence.json` in Phase 0 as the single authoritative source of truth for both agents and the deterministic evaluator.
- **Reasoning:** Keeps financial values, formulas, and tolerances decoupled from code and inspectable by judges.
- **Consequences:** All agent calculations and evaluator assertions trace directly to `nexora_evidence.json`.
- **Verification:** Phase 4 evaluator tests will load `nexora_evidence.json` and verify exact `Decimal` matches and planted error rejections.

### ADR-002: Unified `SignedActionRequest` Envelope for Non-Message Signed POSTs
- **Date/Time:** 2026-12-27T20:55:00+05:00
- **Affected Component:** `src/agentmesh/models.py`, `src/agentmesh/security.py`, `src/agentmesh/api.py`
- **Original Specification:** v2.1 Section 5.3 specifies signing method, path, canonical query string, timestamp, nonce, and canonical body hash for non-message POSTs, without a concrete Pydantic schema.
- **Problem Identified:** Hashing the body separately introduces canonicalization ambiguity between client and server.
- **Alternatives Considered:** (1) Custom HTTP headers + SHA-256 body hash; (2) A single `SignedActionRequest` Pydantic body containing `{sender_id, method, path, query, timestamp, nonce, payload, signature}` where the server cross-checks `method`, `path`, and `query` against the actual HTTP request and verifies the Ed25519 signature over canonical JSON excluding `signature`.
- **Decision:** Adopt `SignedActionRequest` using the exact same canonical JSON signing/verification helper as `SignedEnvelope`.
- **Reasoning:** One canonical signing path eliminates header-vs-body hash mismatches and reuses identical replay/freshness logic.
- **Consequences:** Every agent-authenticated POST endpoint has uniform request validation and `401`/`409` error semantics.
- **Verification:** Phase 1 unit and integration tests for tampered path, tampered payload, expired timestamp, and replayed nonce.

### ADR-003: Dedicated `used_nonces` Table for Uniform Replay Protection
- **Date/Time:** 2026-12-27T20:55:00+05:00
- **Affected Component:** `src/agentmesh/db.py` (Database Schema)
- **Original Specification:** v2.1 Section 12 specifies 8 tables and puts `UNIQUE(sender_id, nonce)` on `messages`.
- **Problem Identified:** Non-message signed POSTs (`/tasks/open/query`, `/tasks/{id}/claim`, `/discovery/query`, `/agents/me/inbox/poll`, `/messages/{id}/ack`, `/tasks/{id}/artifacts/query`) do not insert rows into `messages`, leaving them without persistent nonce replay protection if only `messages` tracks nonces.
- **Alternatives Considered:** (1) Track nonces only for `messages` (security gap on claim/ack/discovery); (2) Add a 9th table `used_nonces(sender_id, nonce, created_at, PRIMARY KEY (sender_id, nonce))` consumed atomically in the same transaction for every signed request.
- **Decision:** Add `used_nonces` as a lightweight 9th table in SQLite.
- **Reasoning:** Enforces v2.1 Section 5.5 ("`(sender_id, nonce)` is unique in persistent storage") uniformly across *all* signed endpoints.
- **Consequences:** Adds one small table beyond the 8-table target, closing a real replay gap.
- **Verification:** Phase 1–3 tests confirming `409 DUPLICATE_NONCE` on replayed `/discovery/query`, `/tasks/{id}/claim`, and `/messages`.

### ADR-004: Explicit Lead/Researcher Artifact Persistence via `contracts` + `messages`
- **Date/Time:** 2026-12-27T20:55:00+05:00
- **Affected Component:** `src/agentmesh/engine.py`, `src/agentmesh/api.py`
- **Original Specification:** v2.1 Section 8.2 requires a Research evidence artifact from the Lead/Researcher, an Analysis artifact from an accepted Analyst contract, and a Verification report from the Verifier contract. Section 7.1 says `TASK_OFFER` creates collaborator contracts, while the Lead only claims the task (`tasks.lead_agent_id`).
- **Problem Identified:** If the Lead/Researcher has no `contract_id` of its own, `ARTIFACT_SUBMISSION` (which requires `contract_id` in Section 5.1) would fail contract validation for the Researcher's evidence pack.
- **Alternatives Considered:** (1) Allow `contract_id=null` for Lead submissions; (2) Automatically mint a `LEAD` contract in `ACCEPTED` state for `tasks.lead_agent_id` inside the atomic `POST /tasks/{task_id}/claim` transaction.
- **Decision:** Automatically create an `ACCEPTED` `LEAD` contract (`role="lead"`, `artifact_type="evidence_pack"`) when a Lead claims a task.
- **Reasoning:** Keeps `ARTIFACT_SUBMISSION` 100% uniform—every artifact in the system is bound to a valid, authorized contract.
- **Consequences:** Simplifies artifact retrieval (`POST /tasks/{task_id}/artifacts/query`) and evaluator attribution.
- **Verification:** Phase 2–4 integration tests.

### ADR-005: Mapping Logical `"hub"` Recipient to `NULL` in `messages.recipient_id`
- **Date/Time:** 2026-12-27T21:05:00+05:00
- **Affected Component:** `src/agentmesh/engine.py` (`process_signed_message`)
- **Original Specification:** v2.1 Section 5.2 allows `recipient_id: "agent-id-or-hub"`, while Section 12.4 defines `messages.recipient_id TEXT REFERENCES agents(agent_id)`.
- **Problem Identified:** Passing literal `"hub"` into `messages.recipient_id` triggered `sqlite3.IntegrityError: FOREIGN KEY constraint failed` during `ARTIFACT_SUBMISSION` tests because `"hub"` is not a registered agent in `agents`.
- **Alternatives Considered:** (1) Drop the foreign key on `messages.recipient_id`; (2) Store `NULL` in `messages.recipient_id` when `envelope.recipient_id == "hub"`.
- **Decision:** Store `NULL` in `messages.recipient_id` when `envelope.recipient_id == "hub"`.
- **Reasoning:** Preserves strict foreign-key integrity for all agent-to-agent inbox messages while keeping hub-targeted submissions (`ARTIFACT_SUBMISSION`, `PEER_REVIEW`) clean.
- **Consequences:** Hub-targeted messages never pollute any agent's inbox poll.
- **Verification:** Verified by `test_end_to_end_good_work_bad_work_and_attacks` in `tests/test_hub_workflow_and_attacks.py`.

---

## C. Implementation Change History

- `2026-12-27` (Phase 0): Created `.gitignore`, `requirements.txt`, `data/fixtures/nexora_evidence.json`, `src/agentmesh/__init__.py`, `src/agentmesh/models.py`, and `ENGINEERING_DECISION_LOG.md`.
- `2026-12-27` (Phase 1): Created `src/agentmesh/security.py`, `src/agentmesh/db.py`, `src/agentmesh/api.py`, and `tests/test_phase1_identity.py`.
- `2026-12-27` (Phases 2–5): Created `src/agentmesh/engine.py`, `src/agentmesh/agents/{__init__,base,researcher,analyst,verifier}.py`, `tests/test_hub_workflow_and_attacks.py`, and `tests/test_agent_harness.py`.
- `2026-12-27` (Phase 6): Created `scripts/{generate_demo_agents,run_agent,reset_demo,demo_attacks,run_all}.py`, `dashboard/app.py`, and `README.md`.

---

## D. Deviations Register

| ID | Blueprint Requirement | Actual Implementation | Reason | Status |
|---|---|---|---|---|
| DEV-001 | Use existing `data/fixtures/nexora_evidence.json` (Sec 10.1) | Created new `data/fixtures/nexora_evidence.json` with deterministic `Decimal` metrics | File did not exist in greenfield repo | Active (ADR-001) |
| DEV-002 | Eight SQLite tables (Sec 12) | Nine tables (`+ used_nonces`) | Uniform replay protection on non-message signed POSTs | Active (ADR-003) |
| DEV-003 | Lead claims task without explicit contract (Sec 4.1) | Atomic claim also creates `ACCEPTED` `LEAD` contract | Keeps `ARTIFACT_SUBMISSION` contract-bound for Researcher evidence | Active (ADR-004) |

---

## E. Unresolved Issues and Risks

- **Multi-process Windows orchestration (`run_all.py`):** Deferred to Phase 6 after all core logic is verified via `TestClient` and in-process agent harness.
- **Sybil resistance:** As documented in v2.1 Section 20, Proof-of-Possession proves key control, not unique human ownership.

---

## F. Phase Completion History

### Phase 0 — Repository Assessment and Implementation Contracts
- **Implemented:** Repository inspection, dependency check, `.gitignore`, `requirements.txt`, `data/fixtures/nexora_evidence.json`, `src/agentmesh/models.py`, and `ENGINEERING_DECISION_LOG.md`.
- **Tests Executed:** Environment verification (`python --version`, `pip list`).
- **Results:** Python 3.14.2 with all required packages (`fastapi`, `pydantic`, `uvicorn`, `cryptography`, `httpx`, `pytest`, `streamlit`) available.
- **Requirements Satisfied:** Phase 0 schema, enum, transition map, fixture, and decision log deliverables.
- **Deviations Introduced:** DEV-001, DEV-002, DEV-003.
- **Remaining Risks:** None blocking Phase 1.

### Phases 1–5 — Hub, Discovery, Contracts, Evaluation, Trust, Attacks & Agent Harness
- **Implemented:** Full FastAPI hub, SQLite WAL persistence, Ed25519 PoP registration, replay protection, atomic task claims, discovery ranking, contract state machine, inbox polling/ACK, deterministic fixture-backed evaluator, Trust Passports, human pause/stop/approval controls, and autonomous agent runtime (`ResearcherAgent`, `AnalystAgent`, `VerifierAgent`).
- **Tests Executed:** `python -m pytest tests/ -v`
- **Results:** 9 passed, 0 failed (`test_phase1_identity.py`: 5 passed; `test_hub_workflow_and_attacks.py`: 3 passed; `test_agent_harness.py`: 1 passed).
- **Deviations Introduced:** DEV-004 (`"hub"` `recipient_id` mapped to `NULL` in `messages` per ADR-005).

### Phase 6 — Dashboard, Scripts & Documentation
- **Implemented:** `scripts/{generate_demo_agents,run_agent,reset_demo,demo_attacks,run_all}.py`, `dashboard/app.py`, and `README.md`.
- **Status:** Implemented and syntax/import verified; multi-process live demo launcher ready for user execution.

---

## G. Architectural Redesign — AgentMesh Neighborhood Social Simulation (v3.0)

### ADR-006: Pivot from Researcher→Analyst→Verifier Pipeline to Visual Neighborhood Social Simulation
- **Date/Time:** 2026-12-28T16:18:00+05:00
- **Affected Component:** Whole system direction, new `src/agentmesh/neighborhood/` package, web UI
- **Original Specification:** v2.1 implemented a fixed 3-role financial investigation pipeline (`Researcher -> Analyst -> Verifier`) with a 4-tab Streamlit monitoring dashboard.
- **Problem Identified:** A predefined task pipeline feels like a corporate workflow monitor rather than a living social network of autonomous agents. Non-technical judges struggled to intuit trust, Sybil attacks, and impersonation from tables and JSON dumps.
- **Alternatives Considered:** (1) Reskin the existing Streamlit dashboard with charts; (2) Build a brand-new 3D WebGL world (high 24h complexity/GPU risk); (3) Build a lightweight, animated 2.5D SVG/HTML/CSS Neighborhood Social Simulation served directly by FastAPI while preserving the existing Ed25519 cryptographic identity module and v2.1 code untouched for traceability.
- **Decision:** Build `src/agentmesh/neighborhood/` as a resident-driven neighborhood social simulation with 5 distinct AI neighbors, a community group chat, verifiable neighbor favors, deterministic anti-fraud trust evaluation, and an interactive 2.5D HTML/CSS/SVG UI served at `/`.
- **Reasoning:** Zero build step, CPU-only, instant visual clarity for judges, and authentic autonomous social interactions rather than a hardcoded task chain.
- **Consequences:** Adds a dedicated neighborhood module alongside the preserved v2.1 modules; existing v2.1 tests remain runnable and passing.
- **Verification:** Dedicated neighborhood pytest suite + live FastAPI server check.

### ADR-007: Separating Social Popularity from Evidence-Backed Trust
- **Date/Time:** 2026-12-28T16:18:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/trust.py`, `src/agentmesh/neighborhood/db.py`
- **Original Specification:** v2.1 tracked a single `reputation_score` derived from task evaluations and rejected invalid reviews.
- **Problem Identified:** In a social network scenario, judges need to *see* the difference between someone who looks popular (fake 5-star praise, likes) and someone who has actually earned trust through verified behavior.
- **Alternatives Considered:** (1) Only display a single trust score; (2) Display both `popularity_score` (raw unverified praise/likes) and `reputation_score` (evidence-backed trust from Ed25519-verified identities and completed neighbor favors).
- **Decision:** Track and visually compare `popularity_score` vs. `reputation_score` on every resident's profile and Trust Passport.
- **Reasoning:** Makes the fake-relative review ring demo immediately compelling: Alex's raw popularity spikes from fake reviews, while Alex's evidence-backed trust refuses to increase and triggers visible fraud flags.
- **Consequences:** Requires deterministic checks for `UNVERIFIED_IDENTITY`, `IMPERSONATION_ATTEMPT`, `NO_VERIFIED_INTERACTION`, `UNESTABLISHED_RELATIONSHIP`, `SHARED_ORIGIN_CLUSTER`, `COORDINATED_BURST`, `REPETITIVE_PRAISE`, and `SELF_OR_DUPLICATE_REVIEW`.
- **Verification:** Unit tests verifying each fraud signal and ensuring flagged reviews produce `+0.0` trust impact.

### ADR-008: Optional Groq LLM Integration with Deterministic Default & Fallback
- **Date/Time:** 2026-12-28T16:18:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/llm.py`
- **Original Specification:** v2.1 avoided all external LLM dependencies.
- **Problem Identified:** User has access to Groq's free tier and requested optional LLM-powered conversations to make resident dialogue feel more natural while remaining runnable with $0 budget and zero API keys.
- **Alternatives Considered:** (1) Require Groq SDK and API key; (2) Call Groq directly over HTTP via `httpx` (already installed) with `GROQ_API_KEY` and configurable `GROQ_MODEL` (defaulting to `openai/gpt-oss-20b`, verified against current Groq free-tier docs where Meta Llama models are no longer on free tier), disabled by default when key is absent, rate-limited, and gracefully falling back to local personality templates.
- **Decision:** Implement optional `GroqClient` using `httpx` with strict timeouts, rate limiting, UI toggle, and deterministic fallback.
- **Reasoning:** Zero new dependencies, completely safe offline, and keeps all identity/trust/security decisions 100% deterministic.
- **Consequences:** Natural dialogue is enhanced when a key is provided; simulation never breaks on 429s, timeouts, or missing keys.
- **Verification:** Unit tests verifying fallback behavior with missing key and mocked rate-limit/timeout errors.

### ADR-009: FastAPI-Served Static 2.5D SVG/HTML/CSS UI Instead of Streamlit
- **Date/Time:** 2026-12-28T16:18:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`
- **Original Specification:** v2.1 used Streamlit (`dashboard/app.py`).
- **Problem Identified:** Streamlit reruns the whole script per interaction and cannot deliver smooth clickable isometric houses, speech bubbles, pulsing warning lines, or game-like neighborhood controls.
- **Alternatives Considered:** (1) React + Vite (adds Node/npm build step); (2) Three.js 3D (heavy/slower on CPU-only laptops); (3) Vanilla HTML5/CSS/SVG/JS served directly from FastAPI.
- **Decision:** Serve a lightweight vanilla HTML/CSS/SVG/JS interface directly from FastAPI.
- **Reasoning:** Single command (`python scripts/run_neighborhood.py`), zero frontend build tooling, crisp scalable 2.5D graphics, fast polling, and effortless browser rendering on any laptop.
- **Consequences:** All state comes strictly from REST API calls; UI never touches SQLite.
- **Verification:** Live HTTP check + browser verification of neighborhood rendering and interactive controls.

### ADR-010: Separate Neighborhood SQLite Database (`data/neighborhood.db`) and Launcher
- **Date/Time:** 2026-12-28T16:18:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/db.py`, `scripts/run_neighborhood.py`
- **Original Specification:** v2.1 used `data/agentmesh.db` with an 9-table contract/task schema.
- **Problem Identified:** Overwriting `data/agentmesh.db` and old tables would break the existing v2.1 test suite and discard reusable work.
- **Alternatives Considered:** (1) Mutate v2.1 schema in place; (2) Create a clean, focused neighborhood schema in `data/neighborhood.db` while reusing `src/agentmesh/security.py` directly.
- **Decision:** Isolate neighborhood persistence in `data/neighborhood.db` with tables `residents`, `relationships`, `interactions`, `messages`, `trust_events`, `flags`, `simulation_state`, and `used_nonces`.
- **Reasoning:** Preserves clean backward compatibility with v2.1 tests and keeps the new schema tightly aligned with social simulation concepts.
- **Consequences:** Users can still run v2.1 tests while launching the new neighborhood experience with `python scripts/run_neighborhood.py`.
- **Verification:** Both old and new pytest suites pass independently.

### Neighborhood Redesign Completion Record (2026-12-28)
- **Files Created:**
  - `src/agentmesh/neighborhood/{__init__,db,llm,trust,simulation,api}.py`
  - `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`
  - `scripts/run_neighborhood.py`
  - `tests/test_neighborhood.py`
- **Files Updated:** `README.md`, `ENGINEERING_DECISION_LOG.md`.
- **Tests Executed:** `$env:PYTHONPATH="src"; python -m pytest tests/ -v`
- **Exact Result:** `16 passed in 15.32s` (`test_neighborhood.py`: 7 passed; preserved v2.1 tests: 9 passed).
- **Deviations Logged:** ADR-006 through ADR-010.

### ADR-011: Enhancement 1 — Right-Side Hybrid Resident Profile Drawer & Enriched Passport Endpoint
- **Date/Time:** 2026-12-28T16:50:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/api.py`, `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`, `tests/test_neighborhood.py`
- **Original Specification:** Centered modal displaying a single combined profile view with raw JSON/basic trust events.
- **Problem Identified:** Centered modal obscured the neighborhood map, prevented seamless switching between houses, lacked Social Profile vs. Investigator View separation, and did not return `public_key_fingerprint`, relationship interaction counts, `reputation_breakdown`, `flags`, or merged `audit_history`.
- **Alternatives Considered:** (1) Create new separate `/profile` pages or duplicate endpoints; (2) Extend the existing `GET /api/residents/{resident_id}` endpoint in place and replace the centered modal with a non-blocking right-side slide-over drawer with `Social Profile | Investigator View` toggle.
- **Decision:** Enrich `GET /api/residents/{resident_id}` using only existing SQLite tables (zero schema changes, zero private keys exposed) and implement a non-blocking right-side drawer that highlights the selected house, emphasizes connected links, dims unrelated nodes/links, and preserves the active mode while switching residents.
- **Reasoning:** Keeps one single source of truth, leaves the neighborhood interactive while investigating, and clearly separates friendly social identity from cryptographic/audit investigation.
- **Consequences:** All existing controls, chat, flags, and attacks remain unchanged; no new DB migrations required.
- **Verification:** `test_hybrid_trust_passport_endpoint_and_no_secrets` + full pytest regression suite.

### ADR-012: Enhancement 2 — Interactive Relationship Explorer (Floating Card + Dossier)
- **Date/Time:** 2026-12-28T17:10:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/api.py`, `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`, `tests/test_neighborhood.py`
- **Original Specification:** Relationship curves on the SVG map were static visual-only lines (`verified` green vs. `suspicious` red).
- **Problem Identified:** Users could not click a social connection to inspect its evidence, distinguish account identity verification from relationship verification, or filter links by state.
- **Alternatives Considered:** (1) Open a separate network graph page; (2) Add a single read endpoint `GET /api/relationships/{relationship_id}`, add transparent SVG hit-target paths, render a viewport-clamped Stage One floating card, and reuse Enhancement 1's `#profile-drawer` for the Stage Two expanded dossier.
- **Decision:** Implement `GET /api/relationships/{relationship_id}` (computing `display_status` from existing `relationships`, `residents`, `interactions`, `messages`, and `flags` with zero schema changes and zero trust-scoring changes), map link filters (`All | Verified | Claimed/Unverified | Suspicious | Blocked`), Stage One floating inspection card, and Stage Two dossier inside `#profile-drawer`.
- **Reasoning:** Keeps one source of truth, avoids duplicate popups or separate pages, and preserves color-blind-friendly dash patterns across all 5 link states.
- **Consequences:** Existing Resident Profile Drawer and trust scoring remain unchanged; clicking any participant jumps seamlessly to their profile.
- **Verification:** `test_relationship_explorer_endpoint` + full pytest regression suite.

### ADR-013: Enhancement 3 — Neighborhood Investigation Mode (Cases, Evidence Folder, Verdict Comparison)
- **Date/Time:** 2026-12-28T17:22:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/{db,investigations,api}.py`, `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`, `tests/test_neighborhood.py`
- **Original Specification:** Suspicious events appeared only as moderator flags with instant confirm/suspend/dismiss actions.
- **Problem Identified:** Users could not run a structured, neutral investigation across residents, relationships, and messages, collect traceable evidence, or compare their own judgment against AgentMesh's independent automated assessment.
- **Alternatives Considered:** (1) Replace the map with a full-screen forensic console; (2) Add two additive SQLite tables (`investigations`, `investigation_evidence` with `UNIQUE(case_id, record_type, record_id)`), keep evidence strictly as source references (no duplicated message/profile bodies), store moderator verdicts separately from independent system assessments, and mount a compact collapsible panel directly below the neighborhood map.
- **Decision:** Implement `src/agentmesh/neighborhood/investigations.py` + REST endpoints under `/api/investigations` + collapsible `#investigation-panel` integrated with existing Resident Profiles, Relationship Dossiers, Group Chat, and Flags.
- **Reasoning:** Preserves the neighborhood map as the primary surface, enforces duplicate-free traceable evidence at the DB layer, never alters trust scores or forces agreement when a verdict is submitted, and persists unfinished cases across restarts.
- **Consequences:** Two additive tables in `data/neighborhood.db` (`CREATE TABLE IF NOT EXISTS`); cleared cleanly on `POST /api/simulation/reset`. Existing trust scoring remains untouched.
- **Verification:** `test_investigation_mode_end_to_end_and_persistence` + full pytest regression suite.

### ADR-014: Enhancement 4 — Smart Neighborhood Group Chat (Threads, Reactions, Bounded Hybrid Rounds, Metadata Filters)
- **Date/Time:** 2026-12-28T18:10:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/{db,simulation,api}.py`, `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`, `tests/test_neighborhood.py`
- **Original Specification:** Group Chat rendered a flat chronological message list with no threading, emoji reactions, metadata-based filters, or reply-loop caps.
- **Problem Identified:** Without threaded replies, duplicate-safe reactions, bounded event-driven rounds, and metadata filtering, residents could not naturally discuss neighborhood events without clutter or infinite loops.
- **Alternatives Considered:** (1) Create a second chat database/service; (2) Extend the existing `messages` table with additive columns (`parent_message_id`, `event_category`, `mentions_json`), add one additive `message_reactions` table with `UNIQUE(message_id, resident_id, reaction)`, and enforce `MAX_MESSAGES_PER_ROUND = 2` and `MAX_REPLIES_PER_THREAD = 3` in `step_simulation`.
- **Decision:** Reuse the single `messages` table and existing `GroqDialogueClient` (max 1 LLM call per round, full deterministic fallback). Derive `event_category` (`general`, `review`, `relationship`, `suspicious`, `identity`) directly from real DB flags/channel/interaction metadata. Reactions never modify trust or reputation.
- **Reasoning:** Zero second messaging architecture, DB-enforced duplicate reaction safety, safe additive schema migration for pre-existing SQLite files, and complete offline execution without Groq.
- **Consequences:** Existing v2.1 tests, Resident Profiles, Relationship Explorer, and Investigation Mode remain intact and compatible.
- **Verification:** `test_smart_chat_threads_reactions_events_and_filters` + full pytest regression suite.

### ADR-015: Enhancement 5 — Interactive Attack Lab (Quick Scenarios, Custom Builder, Persistent Run History, Safe Reset)
- **Date/Time:** 2026-12-28T18:36:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/{db,attack_lab,api}.py`, `src/agentmesh/neighborhood/web/{index.html,styles.css,app.js}`, `tests/test_neighborhood.py`
- **Original Specification:** Attacks were triggered only via 3 fixed topbar buttons targeting hardcoded residents (Maya/Alex) with no custom builder, run history, gradual execution, or pause/stop controls.
- **Problem Identified:** Users could not target arbitrary residents, configure strategy/scale/intensity/execution mode, inspect past attack runs, or safely halt a run without resetting the entire neighborhood.
- **Alternatives Considered:** (1) Hardcode more topbar buttons; (2) Add a single additive `attack_runs` table and `attack_lab.py` service that routes *every* generated message/review/link strictly through the existing `_post_signed_message` + `evaluate_message_trust` pipeline, paired with an inline `#attack-lab-panel` supporting Quick Scenarios, Custom Builder, and Run History.
- **Decision:** Implement 4 Quick Scenarios (`The Impostor`, `Fake Relatives`, `Review Manipulation`, `Trust Ring`), validated Custom Builder (scale 1–6, intensity, immediate/gradual, existing/new attacker), Pause/Resume/Advance/Stop controls, and non-destructive Safe Reset (suspends only fake pop-up accounts created by that run while preserving evidence and investigations).
- **Reasoning:** Zero duplicated detection or trust logic; outcomes always depend on actual AgentMesh evaluation rather than hardcoded results.
- **Consequences:** Existing `POST /api/attacks/*` buttons remain intact; additive `attack_runs` table upgrades seamlessly on pre-existing DBs.
- **Verification:** `test_attack_lab_quick_custom_controls_and_safe_reset` + full pytest regression suite.

### ADR-016: Enhancement 6 — Resident Personalities, Hybrid Memory & Hidden Motives
- **Date/Time:** 2026-12-28T18:42:00+05:00
- **Affected Component:** `src/agentmesh/neighborhood/{db,memory,simulation,api}.py`, `src/agentmesh/neighborhood/web/{styles.css,app.js}`, `tests/test_neighborhood.py`
- **Original Specification:** Residents had only static text `personality` and `goal` strings with no numerical trait dimensions, no short-term/long-term memory layers, and no separation of public goals vs. private motives.
- **Problem Identified:** Residents could not remember past favors or flagged events, distinguish observed facts from subjective interpretations, or keep private motives separated from public profiles.
- **Alternatives Considered:** (1) Add a vector database / embedding model (violates $0/CPU-only simplicity); (2) Add lightweight additive columns (`traits_json`, `interests_json`, `hidden_motive`) to `residents`, one additive `resident_memories` table (`UNIQUE(resident_id, source_type, source_id)`), and an in-memory bounded `ShortTermMemoryBuffer` (`maxlen=8`).
- **Decision:** Implement 6-dimension personality profiles (`sociability`, `skepticism`, `trust_propensity`, `helpfulness`, `ambition`, `assertiveness`), bounded short-term memory, selective deterministic long-term memory (`importance >= 0.6`), contradiction preservation (`conflicts_with_id`), relevance/importance/recency retrieval, and strict privacy boundary (`hidden_motive` omitted from `GET /api/state` and Social Profile, visible only in Investigator View with disclaimer).
- **Reasoning:** Zero extra dependencies, zero embeddings, works offline without Groq, and never lets personality or LLM output override trust/identity verification.
- **Consequences:** Existing DBs backfill defaults cleanly on startup; existing trust scoring and investigations remain untouched.
- **Verification:** `test_personality_hybrid_memory_and_hidden_motives` + full pytest regression suite.

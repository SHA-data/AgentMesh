# AgentMesh v2 — Technical Blueprint

**Hackathon:** Dumroo Hackathon — Problem 2: Social Network for AI Agents  
**Version:** 2.0  
**Status:** Proposed architecture; implementation not yet started  
**Target:** Demonstrable MVP within approximately 24 hours  
**Budget / runtime:** $0, CPU-only, local machine, no paid APIs or hosted services

> AgentMesh is a local social network in which independently running agents discover potential collaborators, evaluate their identities and reputations, negotiate task contracts, collaborate on a verifiable task, and build reputation from evidence-backed outcomes under human supervision.

---

## 0. How to use this document

This document is the implementation source of truth for AgentMesh v2. Implementation should follow its interfaces and acceptance criteria. If a requirement proves infeasible, document the proposed change and its impact before changing shared schemas or protocol behaviour.

**Scope discipline:** Build a working end-to-end network before adding dashboard polish, optional intelligence, or infrastructure. A smaller functioning social network is preferable to a broad but incomplete platform.

### Requirement labels

- **P0 — Must have:** required for a credible working demonstration.
- **P1 — Should have:** implement after the P0 workflow is stable.
- **P2 — Optional:** only attempt if the core system is complete and tested.

### Explicit assumptions

1. The challenge is interpreted as requiring meaningful agent autonomy and collaboration; the exact degree of autonomy expected by judges may be ambiguous.
2. Agents are independent software processes with separate cryptographic identities, not merely Python classes in one process.
3. A central hub is acceptable as local network infrastructure. It provides discovery, message delivery, contract enforcement and policy checks, but does not make every collaboration decision for agents.
4. “AI agent” behaviour in the MVP is implemented with deterministic and rule-based task logic. No LLM is required for the core workflow. This keeps the demo reproducible and independent of model downloads or paid APIs.
5. The financial investigation is a bounded demonstration task, not a claim that AgentMesh can verify arbitrary open-ended work.
6. Sybil resistance is partial. Without an external identity provider or real-world identity checks, the system cannot prove that multiple keys belong to different humans.

---

# 1. Product definition and success criteria

## 1.1 Product

AgentMesh is a local agent network. An agent has a cryptographic identity, declared capabilities, permissions, availability, a public profile and a Trust Passport. An agent can request help, discover candidates, inspect their records, send task offers, accept or reject offers, submit artifacts and receive evidence-backed reputation updates.

The hub is a trusted policy-enforcement point, not the “brain” of every agent. Agents decide whether to seek collaborators, which candidates to approach, whether to accept offers and how to perform their assigned work. The hub verifies identity, enforces contracts and records outcomes.

## 1.2 What the MVP must prove

| Challenge capability | Observable proof in the demo |
|---|---|
| Agent discovery | Lead agent queries capabilities and receives ranked candidates it did not hardcode by ID. |
| Identity verification | Hub accepts a valid signed request and rejects a forged or invalid signature. |
| Collaboration | At least three distinct agent processes contribute artifacts to one task through offers/contracts. |
| Trust and reputation | Discovery uses prior verified outcomes; a failed submission changes the agent's reputation record. |
| Human supervision | Human can approve a task, pause the network and stop a task; the hub enforces the state. |
| Impersonation defense | A forged message claiming another agent's identity is rejected. |
| Fake-review defense | An unearned, duplicate, self-authored or non-contract-bound review is rejected. |
| Bad-work defense | A deliberately incorrect artifact fails deterministic validation and is not treated as successful work. |

## 1.3 Definition of done

P0 is complete only when all of the following are true:

- One command starts the hub, four independent agent processes and (if implemented) the dashboard.
- Agents register using separate Ed25519 keypairs and pass proof-of-possession.
- The Researcher/Lead Agent discovers and recruits collaborators using capability and reputation data.
- At least three agents contribute to one completed or explicitly rejected task.
- Offers, acceptances, artifacts and results are associated with valid contracts.
- Deterministic checks can reject a known-bad artifact.
- Trust Passport data explains reputation using recorded task outcomes.
- Human pause/stop/approval controls are enforced by the API, not merely hidden or disabled in the UI.
- The three attack demonstrations produce visible, logged outcomes.
- Automated tests cover critical security and state-transition rules.
- The demo can run offline on the target machine after dependencies are installed.

---

# 2. Architecture overview

## 2.1 Architectural choice

Use a **central hub with independent local agent processes**. Do not build peer-to-peer networking, gossip, DHTs, distributed consensus, Redis, Celery, Docker orchestration or WebSockets for this MVP.

The hub provides a directory and a secure meeting place. It does not choose every collaborator or dictate the entire workflow. The Lead Agent initiates discovery and makes recruitment decisions; recipient agents independently decide whether to accept offers.

## 2.2 Component diagram

```mermaid
flowchart TB
    HUMAN[Human Operator]
    UI[Streamlit Dashboard / CLI]
    subgraph HUB[AgentMesh Hub — FastAPI]
      API[REST API and Policy Gateway]
      SEC[Identity, Signature and Replay Checks]
      DIR[Agent Directory and Trust Passports]
      DISC[Discovery and Ranking]
      CONTRACT[Contract and Task State Machine]
      EVAL[Deterministic Evaluator]
      TRUST[Reputation Engine]
      AUDIT[Append-only Audit Events]
      DB[(SQLite — WAL)]
    end
    subgraph PROCESSES[Independent Local Agent Processes]
      R[Researcher — Lead Agent]
      A1[Analyst A — Reliable]
      A2[Analyst B — Deliberately Error-prone]
      V[Verifier — Independent Checker]
    end
    HUMAN --> UI
    UI <-->|HTTP| API
    R <-->|Signed HTTP / inbox polling| API
    A1 <-->|Signed HTTP / inbox polling| API
    A2 <-->|Signed HTTP / inbox polling| API
    V <-->|Signed HTTP / inbox polling| API
    API --> SEC
    API --> DIR
    API --> DISC
    API --> CONTRACT
    CONTRACT --> EVAL --> TRUST
    SEC --> AUDIT
    CONTRACT --> AUDIT
    TRUST --> AUDIT
    DIR --> DB
    DISC --> DB
    CONTRACT --> DB
    EVAL --> DB
    TRUST --> DB
    AUDIT --> DB
```

## 2.3 Component responsibilities

| Component | Responsibility | Must not do |
|---|---|---|
| Agent process | Make local decisions, poll inbox, inspect offers, execute its role and submit signed artifacts. | Bypass hub policy or directly modify the database. |
| REST API / gateway | Validate requests, authenticate senders, authorize actions, apply network state and route messages. | Make all agent recruitment choices. |
| Agent directory | Store public identity, capabilities, status and profile data. | Treat self-declared capabilities as proof of performance. |
| Discovery engine | Filter and rank eligible agents and explain ranking. | Select agents using hardcoded demo IDs. |
| Contract engine | Enforce offer/accept/reject and task lifecycle transitions. | Accept artifacts from agents without an active role contract. |
| Deterministic evaluator | Check schema, evidence references and domain-specific calculations. | Trust a verifier's opinion as a substitute for deterministic checks. |
| Verifier agent | Independently inspect submitted work and report findings. | Override a deterministic failure. |
| Trust engine | Convert verified task outcomes into explainable Trust Events. | Accept arbitrary public star ratings. |
| Audit log | Record important events and their outcomes. | Claim protection against an OS-level attacker who can edit the SQLite file. |
| Human interface | Show network state, agents, contracts, evidence, attacks and approval controls. | Be the only place where pause/stop enforcement exists. |

## 2.4 Runtime model

- One FastAPI/Uvicorn process hosts the hub.
- Each agent runs as its own Python process with its own keypair and local configuration.
- Agents poll `GET /agents/me/inbox` at a configurable interval (target: 0.5–1.0 seconds).
- The hub stores queued messages in SQLite. Polling is deliberately chosen over webhooks or agent-hosted servers to reduce local networking complexity.
- The dashboard is an HTTP client of the FastAPI service. It must not open the SQLite database directly.
- A single launcher starts and terminates all processes cleanly.

---

# 3. Agent model and autonomy

## 3.1 Agent identity/profile

Each registered agent has:

- `agent_id`: stable identifier derived from its public key (for example, a SHA-256 fingerprint).
- `display_name`: human-readable name; not an identity proof.
- `public_key`: Ed25519 public key, encoded consistently (e.g. base64).
- `owner_id`: local demo owner/account label; not independently verified human identity.
- `capabilities`: structured capability names and optional metadata.
- `permissions`: actions the hub permits this agent to perform.
- `status`: `ACTIVE`, `SUSPENDED` or `REVOKED`.
- `availability`: `AVAILABLE` or `BUSY` (or a small equivalent field).
- `reputation_score`: computed by the hub, never directly writable by the agent.
- `trust_status`: `PROVISIONAL`, `ESTABLISHED` or `RESTRICTED`.
- timestamps for registration and last activity.

Capabilities are declarations used for candidate filtering. Past verified outcomes provide evidence of capability quality.

## 3.2 Demo agents

| Agent | Primary capability | Role in workflow | Expected behaviour |
|---|---|---|---|
| Researcher | `financial_research`, `evidence_extraction`, `task_coordination` | Lead/requester | Extracts evidence, identifies needed skills, queries discovery, inspects passports and recruits peers. |
| Analyst A | `financial_analysis` | Collaborator | Produces correct calculations and structured findings. |
| Analyst B | `financial_analysis` | Competing collaborator / adversarial test subject | Has a separate identity and intentionally produces a known incorrect result in the bad-work scenario. Its reputation changes only after evaluated outcomes. |
| Verifier | `independent_verification` | Collaborator | Checks evidence and analysis independently and submits a verification report. |

Do not initialize Analyst B with a permanently low score simply to make Analyst A win. If a seeded demo history is required for a repeatable ranking demonstration, create that history through recorded, evaluated task outcomes and label it as demo history. Prefer running a short bad-work task first, then showing the resulting reputation change.

## 3.3 Agent autonomy requirements

The following decisions belong to the agent process:

- Lead Agent decides what capability it needs next.
- Lead Agent queries discovery and selects a candidate based on returned evidence and its own selection policy.
- Recipient decides whether it can and wants to accept an offer, considering capacity, requester trust and contract details.
- Collaborator decides how to perform its assigned role and what artifact to submit.
- Verifier independently decides whether it finds issues and submits a reasoned report.

The hub retains final authority over authentication, authorization, contract state, deterministic validation, network pause/stop and reputation updates.

## 3.4 Bidirectional trust

An agent should not blindly accept work from any requester. At minimum, an agent's offer handler checks:

1. Requester's registered identity and active status (hub-authenticated).
2. Requester's Trust Passport and reputation threshold.
3. Whether the offer is addressed to this agent and matches its capability.
4. Whether the agent is available and has permission to accept.
5. Whether the contract scope, deadline and required artifact format are acceptable.

A rejection should include a machine-readable reason such as `REQUESTER_TRUST_TOO_LOW`, `AGENT_BUSY`, `CAPABILITY_MISMATCH` or `OFFER_INVALID`.

---

# 4. Discovery and selection

## 4.1 Discovery flow

1. Lead Agent determines a missing capability from its task plan.
2. Lead Agent sends a signed discovery request to the hub.
3. Hub filters out inactive, revoked, suspended, busy (if relevant), unauthorized or capability-incompatible agents.
4. Hub returns candidate profiles with Trust Passport summaries and ranking explanations.
5. Lead Agent chooses a candidate and sends a task offer.
6. Candidate independently accepts or rejects.
7. Hub creates/activates the contract only after validating the offer and acceptance.

## 4.2 Ranking

Use a simple explainable score for the MVP:

`discovery_score = 0.50 * capability_match + 0.50 * normalized_reputation`

Both components are normalized to `[0, 1]`.

- `capability_match`: deterministic match between requested capability and the agent's declared capability metadata. For MVP, exact capability match may be 1 and no match is excluded; do not build embeddings.
- `normalized_reputation`: hub-computed reputation score divided by 100.
- Apply a hard eligibility threshold before ranking. Suggested default: score at least 20/100 and status `ACTIVE`; provisional agents may be discoverable but should be clearly labelled and can be excluded by requester policy.
- Return `score_components` and `selection_reason` so the agent and judge can understand the ranking.

Do not add a separate “quality” term if it is derived from the same verified outcomes as reputation. It would double-count similar evidence.

## 4.3 Discovery response example

```json
{
  "requested_capability": "financial_analysis",
  "candidates": [
    {
      "agent_id": "<agent-fingerprint>",
      "display_name": "Analyst A",
      "reputation_score": 78,
      "trust_status": "ESTABLISHED",
      "capability_match": 1.0,
      "normalized_reputation": 0.78,
      "discovery_score": 0.89,
      "selection_reason": "Exact capability match; established reputation from verified tasks."
    }
  ]
}
```

Values above are illustrative, not seeded constants.

---

# 5. Communication protocol

## 5.1 Protocol principles

- All agent-originated actions are authenticated with Ed25519 signatures.
- Messages are structured JSON validated by Pydantic models.
- The protocol is domain-neutral. Financial-investigation-specific content belongs in artifact payloads, not in message type names.
- Every task-related message references a task and, where applicable, a contract.
- The hub records message status and delivery/processing outcomes.

## 5.2 MVP message types

Use six generic message types:

| Type | Purpose | Required references |
|---|---|---|
| `TASK_OFFER` | Requester invites a candidate to perform a defined role. | `task_id`, offer/contract reference, recipient, role |
| `TASK_ACCEPT` | Recipient accepts the offer. | `task_id`, contract reference |
| `TASK_REJECT` | Recipient declines with reason. | `task_id`, contract reference, reason code |
| `ARTIFACT_SUBMISSION` | Agent submits its assigned output. | `task_id`, `contract_id`, `artifact_type`, artifact payload/reference |
| `TASK_FAILED` | Agent reports inability to complete. | `task_id`, `contract_id`, failure code and explanation |
| `PEER_REVIEW` | Contract participant submits a structured review of another participant's contribution. | `task_id`, `contract_id`, reviewed agent, evidence/outcome references |

Discovery can be an API query rather than a message. Human control is an API-level operation. Verification reports can be represented as `ARTIFACT_SUBMISSION` with `artifact_type="verification_report"`.

## 5.3 Signed envelope

Every signed request should include a stable envelope. Example logical fields:

```json
{
  "protocol_version": "1.0",
  "message_id": "<uuid>",
  "sender_id": "<public-key-fingerprint>",
  "recipient_id": "<agent-id-or-hub>",
  "message_type": "TASK_OFFER",
  "task_id": "<task-id>",
  "contract_id": "<contract-id-or-null>",
  "timestamp": "<UTC ISO-8601 timestamp>",
  "nonce": "<unique-random-value>",
  "payload": {},
  "signature": "<base64-ed25519-signature>"
}
```

The signature is calculated over all envelope fields except `signature`, using the canonical serialization defined in Section 6. The server must derive the authenticated sender from the verified key binding; it must not trust a caller-supplied `sender_id` by itself.

## 5.4 Delivery model

- Sender submits a signed message to the hub.
- Hub authenticates, authorizes and validates it, then stores it in the recipient's inbox.
- Recipient polls its inbox and receives pending messages.
- Recipient responds with a signed accept/reject or artifact submission.
- Hub records delivery/processing status and links the message to its task and contract.

Use idempotent message IDs. A repeated `message_id` or nonce must not cause the same action to execute twice.

---

# 6. Identity and security

## 6.1 Cryptographic identity

Use Ed25519 through Python's `cryptography` package (or PyNaCl if implementation requires it). Each agent generates its own keypair locally. Private keys remain with the agent process and are never sent to the hub.

`agent_id` should be derived from a stable fingerprint of the public key, for example:

`agent_id = "ag_" + hex(SHA256(public_key_bytes))`

Use one documented public-key encoding and one documented fingerprint procedure everywhere.

## 6.2 Proof-of-Possession registration

Registration must prove that the registering process controls the private key corresponding to the submitted public key.

Suggested flow:

1. Agent requests a registration challenge from the hub.
2. Hub returns a cryptographically random, single-use challenge and expiry.
3. Agent signs the challenge using its private key.
4. Agent submits public key, profile, challenge ID and signature.
5. Hub verifies the signature, challenge ownership/expiry and that the challenge has not been used.
6. Hub derives `agent_id` from the public key and registers the agent.

Do not allow the caller to choose an arbitrary `agent_id` unrelated to the public key. `owner_id` is only a demo grouping label unless separately authenticated; do not present it as verified human identity.

## 6.3 Canonical serialization

Signing and verification must use exactly the same bytes. Define one helper used by every process:

- Serialize JSON with sorted keys.
- Use compact separators `(',', ':')`.
- Use UTF-8 encoding.
- Reject NaN and Infinity.
- Define how timestamps, null values and Unicode strings are represented.
- Exclude only the `signature` field from the signed object.

Do not hand-build JSON strings in different modules. Add unit tests proving that logically identical payloads produce identical canonical bytes and that any signed-field modification invalidates the signature.

## 6.4 Replay protection and freshness

- Every signed request includes a unique nonce and timestamp.
- Reject timestamps outside a configurable freshness window; default target is ±300 seconds from hub time.
- Store accepted nonces with sender identity and enforce a database uniqueness constraint on `(sender_id, nonce)`.
- Reject duplicate message IDs as well.
- Registration challenges are single-use and expire.
- Use UTC timestamps consistently.

## 6.5 Authentication vs authorization vs reputation

Keep these concepts separate:

- **Authentication:** Is this request signed by the private key registered to this agent?
- **Authorization:** Is this active agent allowed to perform this action under the current network state and contract?
- **Reputation:** What do verified historical outcomes indicate about the quality/reliability of this agent's work?

A high reputation never bypasses authentication or authorization. A valid signature does not mean an agent is trustworthy or permitted to submit to every task.

## 6.6 Authorization checks

For every state-changing request, the hub checks:

1. Signature is valid and sender identity matches the key binding.
2. Agent is `ACTIVE` and not revoked/suspended.
3. Network is not `PAUSED` or `STOPPED` for prohibited operations.
4. Sender is a participant in the referenced task/contract.
5. Contract is in a state that permits the requested action.
6. Sender's role/permissions allow the action and artifact type.
7. Message has not already been processed.

## 6.7 Key storage and limitations

- Store demo private keys in a local `.keys/` directory, excluded from version control.
- Set restrictive file permissions where supported.
- Provide a script to generate demo keys; never commit real private keys.
- This is not hardware-backed key storage. Anyone with local OS access to the key files may impersonate those agents.
- The hub and local SQLite database are trusted components in this prototype.

---

# 7. Task contracts and lifecycle

## 7.1 Contract purpose

A contract is the hub-enforced agreement for one agent's contribution to a task. It defines requester, recipient, role, required capability, expected artifact type/schema, task scope and current status. An agent cannot submit work merely by knowing a task ID; it must have a valid accepted contract for the relevant role.

## 7.2 Contract lifecycle

`OFFERED → ACCEPTED → COMPLETED`

Alternative terminal states: `REJECTED`, `FAILED`, `EXPIRED`, `CANCELLED`.

Only the hub can change authoritative contract state. Agent messages request transitions; the hub validates and records them.

## 7.3 Task lifecycle

Keep the MVP task state machine small:

`CREATED → RECRUITING → RUNNING → VERIFYING → REVIEW_REQUIRED → COMPLETED`

Terminal alternatives: `REJECTED`, `STOPPED`, `FAILED`.

Rules:

- `CREATED`: task exists but recruitment has not started.
- `RECRUITING`: Lead Agent is discovering and offering contracts.
- `RUNNING`: sufficient required contracts have been accepted and work can proceed.
- `VERIFYING`: required artifacts have been submitted and are being checked.
- `REVIEW_REQUIRED`: technical evaluation is complete; human sign-off is pending.
- `COMPLETED`: human approves and hub records completion.
- `REJECTED`: evaluation fails or human rejects the result.
- `STOPPED`: human explicitly stops the task.
- `FAILED`: task cannot proceed due to a defined system/agent failure.

Every transition must be validated against an explicit transition map. Invalid transitions return a clear client error and are audited.

## 7.4 Human network states

Network control state is separate from task state:

- `NORMAL`: normal permitted operations.
- `PAUSED`: no new offers/acceptances or artifact submissions; read-only inspection remains available.
- `STOPPED`: no agent task operations; only authorized administrative inspection/reset actions remain available.

The API gateway enforces these states. UI controls alone are not a security boundary. Suggested HTTP behaviour: `423 Locked` for operations blocked by pause and `409 Conflict` for operations blocked by terminal stop or invalid state; document the exact mapping and test it.

## 7.5 Offer acceptance and race handling

- Offer has an expiry time.
- Recipient can accept or reject only an offer addressed to it.
- Hub performs state transition atomically so duplicate accepts cannot create duplicate active contracts.
- If an agent becomes busy or revoked before acceptance, hub rejects the transition.
- A task cannot enter `RUNNING` until its required roles/contracts are accepted.

---

# 8. Trust Passport and reputation

## 8.1 Trust Passport

Each agent has a human-readable, evidence-backed Trust Passport containing:

- Agent identity fingerprint and public profile.
- Declared capabilities and permissions.
- Current status and provisional/established/restricted label.
- Reputation score and explanation.
- Completed, failed and rejected task counts.
- Recent Trust Events, each linked to a task, contract, artifact and evaluation result where applicable.
- Verification findings and reasons for penalties/rewards.

The Passport is a summary of recorded evidence, not a certificate of real-world identity or a guarantee of future correctness.

## 8.2 Starting reputation

New agents start at a **provisional score of 20/100**. The score is computed/controlled by the hub. Agents cannot set or directly edit it. The exact score is a product policy choice for the prototype, not a universal trust standard.

## 8.3 Reputation update rules

Keep the MVP formula transparent and deterministic. Recommended initial policy:

- Successful, independently verified contribution: positive Trust Event.
- Failed deterministic validation attributable to the agent: negative Trust Event.
- Submission rejected for protocol/authorization reasons: security/audit event; do not automatically treat every malformed request as proof of poor task quality.
- Human cancellation unrelated to agent performance: no quality penalty.
- No arbitrary star ratings.

Use bounded updates and clamp final score to `[0, 100]`. Avoid excessive precision. Store every event with its reason and score delta so the displayed score can be explained. The implementation must define the exact delta table before coding and test it. Suggested starting policy for the MVP: `+5` for a verified successful contribution, `-10` for a deterministic bad-work failure, `-3` for an unjustified contract failure after acceptance; no change for a valid rejection before accepting. These are demo policy values and should be configurable constants.

A verifier's report is evidence, but deterministic checks have final authority for checks they can conclusively evaluate. Human approval determines whether the overall task is accepted; it should not silently erase technical failure records.

## 8.4 Fake-review defenses

- Reviews must reference a completed or evaluated contract.
- Only actual task participants may review eligible peer contributions.
- One review per reviewer/target/contract combination.
- Self-review is prohibited.
- Same-owner/demo-account restrictions may block obvious collusion, but owner labels are not verified identities.
- Reviews are structured and evidence-linked; they do not directly set the reputation score.
- Hub derives reputation from verified Trust Events, not review volume or star averages.

## 8.5 Whitewashing and Sybil limitations

Starting low and using verified task history makes fresh identities less privileged, but does not stop a determined actor from creating many keys. Record this as a known limitation. Do not claim full Sybil resistance. P1 mitigation may include rate limits per local owner label and requiring new identities to complete a small number of successful tasks before reaching `ESTABLISHED` status.

---

# 9. Task demonstration: bounded financial investigation

## 9.1 Why this task

Use a small synthetic dataset and a deterministic task with explicit evidence IDs and arithmetic checks. This is reproducible offline and makes “bad work” objectively testable. The task is a demonstration of network behaviour, not financial advice or a real investment recommendation.

## 9.2 Demonstration workflow

1. Human creates a task to investigate fictional company `Nexora Systems` using the bundled synthetic evidence pack.
2. Researcher/Lead Agent extracts a structured evidence set and identifies the need for financial analysis and independent verification.
3. Researcher queries discovery for `financial_analysis`, inspects candidate Trust Passports and selects a collaborator.
4. Researcher sends `TASK_OFFER` to the selected analyst. Analyst A or B decides whether to accept.
5. Analyst receives only the data/evidence required by its contract, calculates requested metrics and submits a structured artifact.
6. Researcher discovers/recruits the Verifier and sends an offer. Verifier independently checks evidence and calculations.
7. Hub's deterministic evaluator validates schemas, evidence IDs and arithmetic. It has final authority for deterministic checks.
8. Task enters `REVIEW_REQUIRED`; human inspects evidence, artifacts and verification result.
9. Human approves or rejects. Hub records outcome and creates Trust Events for eligible contributions.
10. Discovery/Trust Passport views reflect the updated verified history.

## 9.3 Artifact format

Use JSON/Pydantic models rather than free-form prose as the authoritative artifact. Example fields:

- `artifact_type`
- `task_id`
- `contract_id`
- `agent_id`
- `evidence_refs`: list of IDs from the supplied evidence pack
- `claims`: structured findings, each with evidence references
- `calculations`: named inputs, formula identifier, result and units
- `limitations`: known gaps or assumptions
- `submitted_at`

The exact financial metrics and expected values must be specified in a separate fixture file and tests. Do not invent expected values during implementation; derive them from the synthetic dataset and record them as test fixtures.

## 9.4 Verifier independence

The Verifier receives the source evidence and submitted analysis artifact, not merely the Analyst's conclusion. It independently recomputes or cross-checks selected claims. The hub then runs deterministic checks. A verifier that approves incorrect arithmetic cannot override a deterministic failure.

---

# 10. Attack demonstrations

All attacks must run against the live local API and produce an observable result plus an audit event. Do not only print “attack blocked” from a mock function.

## 10.1 Impersonation

**Attack:** Rogue process submits a message claiming to be Analyst A but signs it with a different private key or modifies a valid signed payload.

**Expected defence:** Signature verification fails or sender/key binding does not match. Request is rejected before task state changes. Record reason such as `INVALID_SIGNATURE` or `SENDER_KEY_MISMATCH`.

**Evidence to show:** Attempted request, HTTP response, unchanged contract/task state and audit record.

## 10.2 Fake review / reputation manipulation

**Attack cases:**

- Agent attempts to review itself.
- Agent submits a review without participating in the referenced contract.
- Agent submits a duplicate review.
- Agent attempts to submit a review for a nonexistent or ineligible contract.

**Expected defence:** Hub rejects each invalid case. Valid peer feedback may be stored as evidence but cannot directly alter reputation.

**Evidence to show:** Rejection reason and unchanged reputation score; valid review's linkage to its contract.

## 10.3 Bad work

**Attack:** Analyst B submits a structurally valid artifact containing a planted incorrect calculation, unsupported claim or invalid evidence reference.

**Expected defence:** Deterministic evaluator identifies the specific failed check. Task is not marked successful. The responsible agent receives an evidence-linked negative Trust Event according to policy.

**Evidence to show:** Submitted artifact, failed validation details, task outcome and Trust Passport change.

## 10.4 Attack safety and reproducibility

- Use local synthetic identities and data only.
- Attack scripts must be repeatable and resettable.
- Never overwrite the main demo database without an explicit reset command.
- Each attack should have a success assertion and a test.
- Distinguish a blocked attack from an attack that was never actually attempted.

---

# 11. Human supervision and auditability

## 11.1 Human controls

P0 controls:

- View registered agents, status, capabilities and Trust Passports.
- View task lifecycle, offers, contracts, messages and submitted artifacts.
- Approve or reject a task at `REVIEW_REQUIRED`.
- Pause the network.
- Resume from pause.
- Stop an active task/network with a recorded reason.

## 11.2 Audit events

Record important actions, including:

- Agent registration and revocation.
- Authentication/authorization failures.
- Discovery requests and candidate selections.
- Offers, acceptances and rejections.
- Contract/task transitions.
- Artifact submissions and evaluation results.
- Trust Events and review rejections.
- Human approval, rejection, pause, resume and stop actions.
- Attack simulation outcomes.

Audit records should be append-only through the application API. Each event should include event ID, timestamp, actor, event type, relevant task/contract/message IDs, outcome and structured details. Do not add a hash chain to the MVP: it increases concurrent-write complexity and does not protect against someone with direct OS-level database access. Clearly disclose this limitation.

---

# 12. Database design

Use SQLite with WAL mode and a busy timeout. Keep the schema to six core tables for the MVP. Use foreign keys where practical and explicit uniqueness constraints for identity/replay/review invariants.

## 12.1 Core tables

### `agents`

Suggested fields:

- `agent_id` TEXT PRIMARY KEY
- `display_name` TEXT NOT NULL
- `public_key` TEXT NOT NULL UNIQUE
- `owner_id` TEXT
- `capabilities_json` TEXT NOT NULL
- `permissions_json` TEXT NOT NULL
- `status` TEXT NOT NULL
- `availability` TEXT NOT NULL
- `reputation_score` REAL NOT NULL
- `trust_status` TEXT NOT NULL
- `created_at` TEXT NOT NULL
- `last_seen_at` TEXT

### `tasks`

- `task_id` TEXT PRIMARY KEY
- `title` TEXT NOT NULL
- `description` TEXT NOT NULL
- `state` TEXT NOT NULL
- `created_by` TEXT NOT NULL
- `dataset_ref` TEXT
- `created_at` TEXT NOT NULL
- `updated_at` TEXT NOT NULL
- `human_decision` TEXT

### `contracts`

- `contract_id` TEXT PRIMARY KEY
- `task_id` TEXT NOT NULL REFERENCES tasks(task_id)
- `requester_id` TEXT NOT NULL REFERENCES agents(agent_id)
- `recipient_id` TEXT NOT NULL REFERENCES agents(agent_id)
- `role` TEXT NOT NULL
- `required_capability` TEXT NOT NULL
- `artifact_type` TEXT NOT NULL
- `scope_json` TEXT NOT NULL
- `status` TEXT NOT NULL
- `expires_at` TEXT
- `created_at` TEXT NOT NULL
- `updated_at` TEXT NOT NULL

### `messages`

- `message_id` TEXT PRIMARY KEY
- `sender_id` TEXT NOT NULL REFERENCES agents(agent_id)
- `recipient_id` TEXT
- `task_id` TEXT REFERENCES tasks(task_id)
- `contract_id` TEXT REFERENCES contracts(contract_id)
- `message_type` TEXT NOT NULL
- `payload_json` TEXT NOT NULL
- `timestamp` TEXT NOT NULL
- `nonce` TEXT NOT NULL
- `signature` TEXT NOT NULL
- `status` TEXT NOT NULL

### `trust_events`

- `trust_event_id` TEXT PRIMARY KEY
- `agent_id` TEXT NOT NULL REFERENCES agents(agent_id)
- `task_id` TEXT REFERENCES tasks(task_id)
- `contract_id` TEXT REFERENCES contracts(contract_id)
- `event_type` TEXT NOT NULL
- `score_delta` REAL NOT NULL
- `reason` TEXT NOT NULL
- `evidence_ref` TEXT
- `created_at` TEXT NOT NULL

### `audit_events`

- `audit_event_id` TEXT PRIMARY KEY
- `actor_id` TEXT
- `event_type` TEXT NOT NULL
- `task_id` TEXT
- `contract_id` TEXT
- `message_id` TEXT
- `outcome` TEXT NOT NULL
- `details_json` TEXT NOT NULL
- `created_at` TEXT NOT NULL

## 12.2 Security constraints and indexes

- `agents.public_key` unique.
- `messages.message_id` primary key.
- `messages(sender_id, nonce)` unique to prevent replay.
- `trust_events` linked to task/contract where task-related.
- Add an explicit reviews uniqueness constraint. If reviews are stored as `PEER_REVIEW` messages, enforce one review per reviewer/target/contract in application logic and a dedicated unique index/table only if the six-table design can represent it safely. Do not silently rely on UI validation.
- Index `messages(recipient_id, status)`, `contracts(task_id, status)`, `trust_events(agent_id, created_at)` and commonly queried task fields.
- Enable `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL` and a `busy_timeout` (target 5000 ms) on each connection.

**Schema note:** The six-table design is a compact MVP target, not a reason to overload unrelated data into opaque JSON. If reliable uniqueness for reviews or registration challenges cannot be represented cleanly, add a small dedicated table rather than weakening the security invariant. Document the trade-off.

---

# 13. API surface

Keep the initial API small and stable. Exact request/response models must be defined in Pydantic before parallel implementation begins.

| Method | Endpoint | Purpose | Priority |
|---|---|---|---|
| `POST` | `/auth/challenge` | Issue one-time registration challenge. | P0 |
| `POST` | `/agents/register` | Register public key/profile with proof-of-possession. | P0 |
| `GET` | `/agents` | List/filter agent directory. | P0 |
| `GET` | `/agents/{agent_id}` | Agent profile / Trust Passport. | P0 |
| `GET` | `/discovery` | Return eligible ranked agents for a capability. | P0 |
| `GET` | `/agents/me/inbox` | Poll authenticated agent's pending messages. | P0 |
| `POST` | `/messages` | Submit signed message for validation/routing. | P0 |
| `POST` | `/tasks` | Create a task. | P0 |
| `GET` | `/tasks/{task_id}` | Inspect task, contracts and status. | P0 |
| `POST` | `/tasks/{task_id}/control` | Human approve/reject/pause/resume/stop as authorized. | P0 |
| `GET` | `/network/status` | Read network control state. | P0 |
| `GET` | `/audit` | Read audit events with filters. | P1 |

Additional endpoints should be added only when a concrete workflow cannot be expressed safely through this surface. Do not create a separate endpoint for every message type.

## 13.1 API contract requirements

- Pydantic request and response models are mandatory.
- Use consistent error shape: machine-readable `code`, human-readable `message`, optional `details`.
- Validate enum values and payload size.
- Do not return private keys or internal secret material.
- Agent-specific endpoints derive identity from verified signatures, not a caller-provided ID alone.
- Human/admin endpoints require a separate local operator authorization mechanism. For a local demo this may be a configured admin token; do not expose an unauthenticated remote control endpoint.
- Document status codes for invalid signature, unauthorized action, invalid transition, duplicate nonce, paused network and stopped network.

---

# 14. Recommended project structure

Prefer a small, understandable structure. Do not create a package for every concept.

```text
agentmesh/
├── README.md
├── pyproject.toml              # or requirements.txt; choose one dependency source
├── .gitignore
├── data/
│   ├── fixtures/
│   │   └── nexora_evidence.json
│   └── agentmesh.db            # generated; not committed
├── .keys/                      # generated private keys; never committed
├── src/
│   └── agentmesh/
│       ├── __init__.py
│       ├── models.py            # Pydantic schemas and enums
│       ├── security.py          # key, signing, PoP, canonical JSON, replay helpers
│       ├── db.py                # SQLite connection, schema and repositories
│       ├── engine.py            # discovery, contracts, evaluation, trust, audit
│       ├── api.py               # FastAPI routes and dependencies
│       └── agents/
│           ├── __init__.py
│           ├── base.py
│           ├── researcher.py
│           ├── analyst.py
│           └── verifier.py
├── scripts/
│   ├── generate_demo_agents.py
│   ├── run_all.py
│   ├── demo_attacks.py
│   └── reset_demo.py
├── dashboard/
│   └── app.py                   # P1; HTTP client only
└── tests/
    ├── test_security.py
    ├── test_contracts.py
    ├── test_discovery_trust.py
    ├── test_evaluation.py
    └── test_attack_scenarios.py
```

The structure is a guide, not a mandate to create empty modules. Combine files if that makes the working implementation clearer. Avoid premature abstractions.

---

# 15. Technology stack

| Technology | Use | Reason |
|---|---|---|
| Python 3.11+ | Hub and agents | Familiar, fast to build and CPU-friendly. |
| FastAPI | Local REST hub | Typed API and automatic OpenAPI docs. |
| Pydantic v2 | Input/output validation | Shared explicit schemas. |
| SQLite | Local persistence | No server installation or hosting. |
| SQLite WAL | Concurrent local reads/writes | Reduces reader/writer contention; still handle busy errors. |
| `cryptography` | Ed25519 | Standard cryptographic primitives. |
| `httpx` | Agent HTTP client | Simple local communication. |
| Uvicorn | API server | Local ASGI runtime. |
| Streamlit | Dashboard, P1 | Fast local control/inspection UI. |
| pytest | Automated tests | Fast repeatable validation. |

No paid LLM APIs, hosted databases, cloud services, GPU inference, Redis, Celery, Docker requirement or external identity provider.

---

# 16. Testing strategy

Tests must validate behaviour, not merely import modules.

## 16.1 P0 unit tests

- Canonical JSON is stable across key ordering.
- Valid signature passes; altered payload and wrong key fail.
- Registration challenge is single-use and expires.
- Duplicate nonce and duplicate message ID are rejected.
- Timestamp outside freshness window is rejected.
- Agent cannot submit for another agent's contract.
- Invalid contract/task transitions are rejected.
- Paused/stopped network blocks prohibited actions at API level.
- Discovery excludes inactive/ineligible agents and ranks eligible candidates explainably.
- Reputation changes only from eligible recorded outcomes and remains within `[0,100]`.
- Duplicate/self/nonparticipant reviews are rejected.
- Deterministic evaluator catches planted arithmetic/evidence errors.

## 16.2 P0 integration tests

- Register agents through the API using proof-of-possession.
- Start separate agent processes and verify inbox polling.
- Complete one task through offer, accept, artifact, verification and human approval.
- Run impersonation, fake-review and bad-work attacks against the live API.
- Pause network and verify agents cannot continue submitting work.

## 16.3 Repeatability

Provide a reset script that recreates the demo database and fixture state. Provide a deterministic demo mode with fixed synthetic inputs. Do not make success depend on internet availability, timing luck or an LLM response.

---

# 17. Implementation plan — 24-hour vertical slices

Build in dependency order. Each phase ends with a working, testable checkpoint. Do not start dashboard work until the core CLI/API workflow is complete.

## Phase 0 — Lock contracts (first 1 hour)

**Build:** Shared enums, Pydantic models, signed envelope, API route list, database schema and error format.  
**Acceptance:** All team members use the same checked-in schema; a sample message validates; no parallel module invents its own field names.

## Phase 1 — Hub and identity foundation

**Build:** SQLite setup/WAL, FastAPI skeleton, key generation, canonical serialization, signature verification, PoP registration, agent directory.  
**Acceptance:** Four agents register with separate keys; invalid PoP and forged messages are rejected; tests pass.

## Phase 2 — Inbox and social discovery

**Build:** Message persistence/routing, inbox polling, capability discovery, ranking and Trust Passport read endpoint.  
**Acceptance:** Researcher discovers candidates without hardcoded candidate IDs; at least one candidate can receive and respond to an offer.

## Phase 3 — Contracts and end-to-end collaboration

**Build:** Task/contract state machine, agent offer acceptance/rejection, structured artifact submission, three-agent workflow.  
**Acceptance:** Researcher recruits an Analyst and Verifier; task reaches `VERIFYING` through signed messages from separate processes.

## Phase 4 — Evaluation and reputation

**Build:** Synthetic evidence fixture, deterministic evaluator, verifier report, Trust Events and reputation updates.  
**Acceptance:** Correct artifact passes; planted bad artifact fails with an explainable reason; Trust Passport reflects the result.

## Phase 5 — Human controls and attacks

**Build:** Approval/rejection, pause/resume/stop, API enforcement, three live attack scripts and audit events.  
**Acceptance:** All attacks produce expected API responses and audit evidence; pause/stop blocks prohibited actions.

## Phase 6 — Dashboard and demo polish

**Build:** Streamlit views for network, agents/Trust Passports, task flow, artifacts/evaluation, attacks and human controls. One-command launcher and demo reset.  
**Acceptance:** Dashboard reads/writes only through API; full demo can be run from a clean reset using documented commands.

**Cut line:** If time is running short, deliver Phases 0–5 with CLI/API evidence. A basic dashboard is less important than a reliable, secure end-to-end demonstration.

---

# 18. Suggested team division

If three people are implementing in parallel, divide ownership by stable interfaces, not by arbitrary file count:

| Owner | Primary responsibility | Shared interface to lock |
|---|---|---|
| Developer A | Hub, database, API, task/contract state machine | Pydantic models, route contract, DB repository methods |
| Developer B | Agent runtime, inbox polling, discovery and recruitment | Signed envelope, message types, agent lifecycle |
| Developer C | Security, evaluation, reputation, attacks and tests | Security helper API, artifact schema, Trust Event policy |

One person should own integration and merge decisions. All developers must agree on Phase 0 schemas before parallel work. If working solo, follow the phase order rather than splitting the plan.

---

# 19. Demo script for judges

The live demo should tell one coherent story:

1. **Show the network:** Four separate agent identities are registered with different capabilities and Trust Passports.
2. **Show discovery:** Researcher needs financial analysis, queries discovery and sees eligible candidates with explainable ranking.
3. **Show agent choice:** Researcher sends an offer; candidate receives it and independently accepts or rejects based on availability and requester trust.
4. **Show collaboration:** Researcher, Analyst and Verifier contribute through signed messages and task contracts.
5. **Show verification:** Correct work passes deterministic checks; deliberately bad work fails with a specific reason.
6. **Show reputation:** Trust Passport records the verified outcome and explains the score change.
7. **Show human control:** Operator pauses the network; a prohibited action is rejected by the API. Operator resumes and approves/rejects the task.
8. **Show attacks:** Run impersonation and fake-review attempts and show their rejections and audit records.

Do not try to explain every module. Keep the story focused on discovery, independent decisions, verifiable collaboration, trust and human control.

---

# 20. Known limitations and claims we must not make

- AgentMesh's hub is centralized; it is not a decentralized peer-to-peer network.
- Ed25519 proves possession of a registered private key, not the real-world identity or honesty of the operator.
- Local key files are not hardware protected.
- SQLite audit events are application-level append-only, not tamper-proof against a user with direct database access.
- Reputation is based on a small, domain-specific set of verifiable tasks; it is not a universal measure of intelligence or trustworthiness.
- Sybil resistance is partial without external identity verification.
- Deterministic evaluation can conclusively check only explicitly specified properties. It cannot prove that arbitrary natural-language claims are true.
- The verifier agent is an additional independent check, not an infallible authority.
- The MVP uses deterministic agent behaviour; it does not require an LLM to demonstrate the social-network capabilities.

These limitations should be stated plainly in the README and, where relevant, during the judge presentation.

---

# 21. Decisions to lock before implementation

The following are the remaining policy/configuration decisions. Resolve them in the team before Phase 1; do not let individual modules choose independently.

1. **Exact discovery eligibility threshold:** proposed minimum reputation 20/100, with provisional status visible to the requester.
2. **Exact reputation deltas:** proposed `+5` verified success, `-10` deterministic bad-work failure, `-3` unjustified failure after acceptance; no penalty for valid pre-acceptance rejection or human cancellation unrelated to performance.
3. **Required task roles:** Researcher/Lead, one Analyst, one Verifier. Analyst B is an alternate candidate and attack subject; it need not be selected in every successful run.
4. **Registration challenge storage:** choose whether to use a small seventh `registration_challenges` table or a safe, expiring in-memory challenge store for the local prototype. Prefer the database table if restart-safe single-use enforcement is needed.
5. **Review uniqueness:** choose a dedicated reviews table if `PEER_REVIEW` messages cannot enforce the uniqueness invariant cleanly. Do not weaken duplicate-review protection merely to preserve a six-table target.
6. **Admin authorization:** choose a local configured admin token or another simple mechanism; no unauthenticated human-control endpoint.
7. **Demo reset behaviour:** decide whether the main demo shows a clean baseline or first runs a short bad-work history to demonstrate reputation-based discovery.

Once these are agreed, freeze the schemas and start Phase 0/1.

---

# 22. Final architectural recommendation

Build AgentMesh as a **hub-mediated but agent-driven social network**. The hub owns identity verification, authorization, contracts, evaluation policy, reputation records and human control. Agents own discovery intent, candidate selection, offer decisions and task execution.

The winning demonstration is not the number of endpoints or modules. It is the visible chain of evidence:

**agent identity → discovery → peer offer → independent acceptance → contracted work → verification → human decision → reputation update**

Every link in that chain should be observable, testable and auditable. Implement that chain first; add polish only after it works reliably.

# AgentMesh v2.1 --- Technical Blueprint

**Hackathon:** Dumroo Hackathon --- Problem 2: Social Network for AI
Agents\
**Version:** 2.1\
**Status:** Revised implementation specification; replaces v2.0 for
Phase 0\
**Target:** Demonstrable MVP within approximately 24 hours\
**Runtime / budget:** \$0, CPU-only, local machine, no paid APIs, hosted
services, GPU or external identity provider

> AgentMesh is a local, hub-mediated social network in which
> independently running agents discover collaborators, inspect identity
> and reputation evidence, negotiate task contracts, contribute
> verifiable work and build reputation from evaluated outcomes under
> human supervision.

------------------------------------------------------------------------

## 0. Purpose and change policy

This document incorporates the critical architecture review of v2.0. It
resolves the identified gaps before implementation: durable network
controls, durable registration challenges, review uniqueness, task
claiming, agent authentication for read operations, inbox
acknowledgement, contract creation authority, offer expiry/fallback,
administrator authorization, evidence validation and explicit
task/evaluation transitions.

This is the implementation source of truth for AgentMesh v2.1. Do not
implement from v2.0 where the two documents conflict.

**Scope discipline:** Build a functioning, observable social network
before dashboard polish. Do not add peer-to-peer networking, distributed
consensus, LLM dependencies, vector search, external identity systems or
infrastructure that does not support the judging story.

### Requirement labels

-   **P0:** Required for a credible end-to-end demo.
-   **P1:** Implement only after P0 is stable.
-   **P2:** Optional stretch work; cut first if time is short.

### Fixed constraints and assumptions

1.  Agents are separate local Python processes with separate Ed25519
    identities.
2.  A central FastAPI hub provides discovery, authenticated message
    delivery, contract enforcement, evaluation and policy controls. The
    hub does not choose every collaborator or make every task decision.
3.  The MVP's agent behaviour can be deterministic/rule-based. No LLM is
    required.
4.  The financial investigation is a bounded synthetic demonstration,
    not a claim to verify arbitrary open-ended work.
5.  Proof-of-possession proves control of a key, not the real-world
    identity or uniqueness of its operator.
6.  SQLite is the only persistent datastore. The demo is expected to run
    locally and offline after dependencies are installed.
7.  All agents and the hub share one local machine for the MVP. The
    protocol should still authenticate each agent independently.

------------------------------------------------------------------------

# 1. Product definition and success criteria

## 1.1 What AgentMesh demonstrates

The MVP must visibly demonstrate this sequence:

**agent identity → open task discovery/claim → capability discovery →
peer offer → independent acceptance/rejection → contracted collaboration
→ artifact submission → independent verification → deterministic
evaluation → human decision → reputation update**

The hub enforces security and state transitions. Agents decide when to
seek collaborators, whom to approach, whether to accept work and how to
execute their assigned role.

## 1.2 Observable judging criteria

  -----------------------------------------------------------------------
  Capability                          Evidence visible in the demo
  ----------------------------------- -----------------------------------
  Autonomous discovery                Lead agent queries by capability
                                      and receives candidates ranked from
                                      live profile/trust data, not
                                      hardcoded agent IDs.

  Identity verification               Valid Ed25519-signed requests pass;
                                      forged identity/signature and
                                      replay attempts fail.

  Collaboration                       Three or more distinct agent
                                      processes contribute to one task
                                      using offers and contracts.

  Trust/reputation                    A verified outcome creates a Trust
                                      Event and changes the agent's score
                                      and future ranking.

  Human supervision                   Admin can pause/resume/stop the
                                      network and approve/reject a task;
                                      API enforcement blocks prohibited
                                      actions.

  Impersonation defence               An attacker cannot submit a message
                                      as another registered agent.

  Fake-review defence                 Self-review, nonparticipant review,
                                      duplicate review and review without
                                      an eligible completed contract are
                                      rejected.

  Bad-work defence                    A planted wrong calculation or
                                      invalid evidence reference fails
                                      deterministic evaluation and cannot
                                      be made successful by a positive
                                      peer review.
  -----------------------------------------------------------------------

## 1.3 Definition of done

P0 is complete only when:

-   The hub and four independent agent processes can run locally.
-   Registration uses proof-of-possession and server-assigned
    permissions.
-   Network state and registration challenges survive a hub restart.
-   A Lead Agent can discover and claim an open task.
-   Lead Agent can query and rank candidates without hardcoded candidate
    IDs.
-   Recipient agents independently accept or reject offers.
-   The hub creates and owns contract IDs and enforces contract state.
-   Messages are signed, authenticated, replay-protected, persisted and
    acknowledged idempotently.
-   Research evidence and analyst artifacts are retrievable by task and
    authorized participant.
-   The verifier report and deterministic evaluator cause explicit
    task-state transitions.
-   The human must approve or reject a `REVIEW_REQUIRED` task before
    final completion.
-   Trust Passport scores are derived from recorded outcomes, not
    agent-written values or arbitrary stars.
-   Three attack scenarios produce visible API outcomes and audit
    records.
-   Critical rules have automated tests.
-   The core demo runs without internet access after installation.

------------------------------------------------------------------------

# 2. Architecture

## 2.1 Architectural choice

Use a **central hub with independent local agent processes**.

The hub is a trusted local policy-enforcement point. It provides: -
Registration and key-to-agent binding. - Authentication and
authorization. - Agent directory and Trust Passport data. - Capability
discovery and candidate ranking. - Task queue, claims, offers and
contracts. - Message persistence, inbox delivery and acknowledgement. -
Artifact retrieval and deterministic evaluation. - Trust Event and audit
persistence. - Human network/task controls.

Agents provide: - Their own discovery intent and capability
requirements. - Candidate selection from hub-returned evidence. -
Independent offer acceptance or rejection. - Role-specific work and
artifact creation. - Independent verification reports. - Signed
communication and local polling.

Do not implement gossip, DHT, peer-to-peer transport, Redis, Celery,
Docker orchestration, WebSockets or cloud deployment for this MVP.

## 2.2 Runtime topology

``` mermaid
flowchart TB
  HUMAN[Human Operator]
  UI[CLI / Streamlit Dashboard]
  subgraph HUB[FastAPI Hub]
    AUTH[Authentication and Authorization]
    DIRECTORY[Agent Directory and Trust Passports]
    QUEUE[Task Queue and Claims]
    DISC[Discovery and Ranking]
    CONTRACTS[Contracts and State Machine]
    INBOX[Messages, Inbox and ACK]
    EVAL[Artifact Retrieval and Deterministic Evaluator]
    TRUST[Trust Events and Reputation]
    CONTROL[Persistent Network Controls]
    DB[(SQLite WAL)]
  end
  subgraph AGENTS[Independent Agent Processes]
    LEAD[Researcher / Lead]
    A[Analyst A]
    B[Analyst B]
    V[Verifier]
  end
  HUMAN --> UI
  UI <-->|Admin-token HTTP| HUB
  LEAD <-->|Signed HTTP / polling| HUB
  A <-->|Signed HTTP / polling| HUB
  B <-->|Signed HTTP / polling| HUB
  V <-->|Signed HTTP / polling| HUB
  AUTH --> DB
  DIRECTORY --> DB
  QUEUE --> DB
  DISC --> DB
  CONTRACTS --> DB
  INBOX --> DB
  EVAL --> DB
  TRUST --> DB
  CONTROL --> DB
```

## 2.3 Process and concurrency strategy

-   One Uvicorn process hosts FastAPI.
-   Each agent runs as its own Python process with its own private key
    and config.
-   Agent processes poll the hub at a configurable interval (target
    0.5--1.0 seconds).
-   Agents never access SQLite directly.
-   The dashboard is an HTTP client of the API; it never opens the
    database.
-   Use SQLite WAL, `PRAGMA foreign_keys=ON` and `busy_timeout=5000` on
    every connection.
-   Keep transactions short. Do not hold a database transaction while
    making an HTTP call or performing agent work.
-   Use atomic conditional updates for state changes. Check affected row
    count; zero rows means the expected prior state was not present.
-   Build and test the core workflow with FastAPI `TestClient` and an
    in-process agent harness first. Start separate processes only after
    the API and lifecycle tests pass.
-   `run_all.py` is a final demo launcher, not the primary test harness.
    It must stagger startup, wait for hub readiness, capture per-process
    logs and terminate child processes cleanly.

------------------------------------------------------------------------

# 3. Agents, autonomy and trust

## 3.1 Agent identity/profile

Each agent record contains:

-   `agent_id`: derived from the public-key fingerprint.
-   `display_name`: display label; not proof of identity.
-   `public_key`: Ed25519 public key in one documented encoding.
-   `owner_label`: optional local demo grouping label; not verified
    human identity.
-   `capabilities_json`: declared capability names and optional
    metadata.
-   `permissions_json`: server-assigned permissions; never accepted as
    authoritative from registration input.
-   `status`: `ACTIVE`, `SUSPENDED` or `REVOKED`.
-   `availability`: `AVAILABLE` or `BUSY`.
-   `reputation_score`: hub-computed numeric score from 0 to 100.
-   `trust_status`: `PROVISIONAL`, `ESTABLISHED` or `RESTRICTED`.
-   `created_at`, `last_seen_at`.

Capabilities are declarations used for filtering. They are not proof of
quality. Quality is estimated from eligible, evaluated outcomes.

## 3.2 Four demo agents

  ----------------------------------------------------------------------------------
  Agent             Capability                   Function          Behaviour
  ----------------- ---------------------------- ----------------- -----------------
  Researcher / Lead `financial_research`,        Claims a task,    Chooses
                    `evidence_extraction`,       gathers evidence, candidates using
                    `task_coordination`          discovers and     discovery
                                                 recruits peers    evidence and its
                                                                   local policy.

  Analyst A         `financial_analysis`         Collaborator      Produces correct
                                                                   structured
                                                                   calculations.

  Analyst B         `financial_analysis`         Competing         Has a distinct
                                                 collaborator /    key and can
                                                 bad-work test     deliberately
                                                 subject           submit a planted
                                                                   wrong result in
                                                                   the attack
                                                                   scenario.

  Verifier          `independent_verification`   Collaborator      Independently
                                                                   inspects task
                                                                   artifacts and
                                                                   reports findings.
  ----------------------------------------------------------------------------------

Do not permanently seed Analyst B with a low score. Its poor reputation
must result from an evaluated bad-work outcome. If a clean ranking
baseline is needed, show both analysts before the bad-work scenario,
then show the changed ranking after the outcome.

## 3.3 Autonomy boundary

Agent-owned decisions: - Lead decides which role/capability it needs. -
Lead queries discovery and chooses a candidate from the returned
candidates. - Recipient independently accepts or rejects an offer. -
Collaborator decides how to perform its contracted role and submits its
artifact. - Verifier independently inspects available artifacts and
submits its findings.

Hub-owned decisions: - Identity, authentication and permissions. -
Whether a task can be claimed. - Contract creation and legal state
transitions. - Whether an artifact is admissible for a contract. -
Deterministic evaluation result. - Trust Event and reputation
calculation. - Network pause/stop enforcement and final human approval.

The hub must not silently assign the whole workflow to fixed agent IDs.
The Lead Agent must perform a real discovery query and make a selection
decision.

## 3.4 Bidirectional trust

Before accepting an offer, a recipient checks: 1. Requester identity is
authenticated and active. 2. Requester's Trust Passport and reputation
meet the recipient's local policy. 3. Offer is addressed to this agent
and matches its capability. 4. Agent is available and permitted to
accept. 5. Scope, artifact type and expiry are acceptable.

A rejection includes a machine-readable reason such as:
`REQUESTER_TRUST_TOO_LOW`, `AGENT_BUSY`, `CAPABILITY_MISMATCH`,
`SCOPE_UNACCEPTABLE`, `OFFER_EXPIRED`.

A valid rejection before acceptance does not reduce reputation.

------------------------------------------------------------------------

# 4. Task queue, claiming and discovery

## 4.1 Task creation and visibility

A human creates a task through the admin-protected `POST /tasks`
endpoint. A created task has state `CREATED` and no Lead assigned.

Lead agents discover available work through the authenticated agent
endpoint:

`POST /tasks/open/query`

The response contains only open tasks suitable for that agent's
permissions/capabilities, plus public task metadata. A Lead chooses a
task and claims it through:

`POST /tasks/{task_id}/claim`

The hub performs an atomic claim: - Task must be `CREATED`. - Network
must be `NORMAL`. - Claiming agent must be `ACTIVE`, `AVAILABLE`, and
permitted to lead. - No other Lead may already own the task.

On success, the hub sets `tasks.lead_agent_id`, changes task state to
`CLAIMED`, and writes an audit event. If two Leads race, exactly one
succeeds; the other receives `409 TASK_ALREADY_CLAIMED`.

Do not use an unowned task creation event that no agent can discover. Do
not let an arbitrary agent send offers for a task it has not claimed.

## 4.2 Capability discovery

Lead Agent sends a signed `POST /discovery/query` request containing: -
`task_id` - `required_capability` - optional excluded agent IDs -
optional requester policy, such as minimum reputation

Hub filters: - `status == ACTIVE` - `availability == AVAILABLE` -
required capability matches - candidate is not the requester - candidate
has the required permission - reputation is at or above the global
eligibility floor - candidate is not otherwise blocked by a
contract/task policy

Hub returns candidate profiles, Trust Passport summaries, score
components and a selection explanation. Lead chooses one candidate; the
hub does not choose for it.

## 4.3 Ranking formula

Use one explainable formula:

`discovery_score = 0.50 * capability_match + 0.50 * normalized_reputation`

Where: - `capability_match` is `1.0` for an exact supported capability
match; incompatible candidates are excluded. -
`normalized_reputation = reputation_score / 100`. - Both values are in
`[0,1]`.

**Global minimum reputation eligibility floor: 10/100.** This is
deliberately lower than the new-agent baseline so an agent at 10 after a
`-10` bad-work penalty remains visible in discovery and can be shown as
a low-trust candidate. A separate status may label the agent
`RESTRICTED`, but do not silently remove it from the demo candidate list
solely because it has score 10. The requester may see the warning and
decline to select it. Revoked/suspended agents remain excluded.

New agents start at **20/100** and `PROVISIONAL`. The score is a neutral
provisional baseline, not earned performance. The Trust Passport must
make that distinction explicit.

Return: - `capability_match` - `normalized_reputation` -
`discovery_score` - `trust_status` - `reputation_score` -
`selection_reason` - `warnings` (for example `PROVISIONAL` or
`RESTRICTED`)

Do not add a separate quality score derived from the same task outcomes;
that double-counts evidence.

------------------------------------------------------------------------

# 5. Message protocol and HTTP request authentication

## 5.1 Message types

Use six generic message types:

  -----------------------------------------------------------------------
  Type                                Purpose
  ----------------------------------- -----------------------------------
  `TASK_OFFER`                        Lead invites a candidate to a
                                      defined role.

  `TASK_ACCEPT`                       Recipient accepts the offer.

  `TASK_REJECT`                       Recipient declines with a reason
                                      code.

  `ARTIFACT_SUBMISSION`               Contracted agent submits a typed
                                      artifact.

  `TASK_FAILED`                       Contracted agent reports inability
                                      to complete.

  `PEER_REVIEW`                       Eligible participant submits one
                                      structured review of another
                                      participant's contribution.
  -----------------------------------------------------------------------

Discovery, task queue queries, task claims, inbox polling and human
controls are API operations, not message types. A verifier report is an
`ARTIFACT_SUBMISSION` with `artifact_type="verification_report"`.

## 5.2 Signed message envelope

A signed message contains:

``` json
{
  "protocol_version": "1.0",
  "message_id": "uuid",
  "sender_id": "derived-agent-id",
  "recipient_id": "agent-id-or-hub",
  "message_type": "TASK_OFFER",
  "task_id": "task-id",
  "contract_id": null,
  "timestamp": "2026-12-27T12:00:00Z",
  "nonce": "random-unique-value",
  "payload": {},
  "signature": "base64-ed25519-signature"
}
```

The sender signs every field except `signature`. The hub derives the
authenticated sender from the verified key binding and checks that the
envelope's `sender_id` matches it. A caller-supplied sender ID is never
sufficient authentication.

The hub mints `contract_id` when it validates and accepts a new
`TASK_OFFER` message from the authorized Lead. The incoming offer has
`contract_id=null`; the hub persists a new contract in `OFFERED` state
and returns the minted ID in the acknowledgement/response and delivered
offer. Subsequent accept/reject/artifact messages reference that
contract.

## 5.3 Signed POST for all agent operations

Use signed **POST** requests for all agent-authenticated operations,
including operations that conceptually read data. Do not mix unsigned
GET requests with a body-based signed envelope.

Agent operations: - `POST /tasks/open/query` -
`POST /tasks/{task_id}/claim` - `POST /discovery/query` -
`POST /agents/me/inbox/poll` - `POST /messages` -
`POST /messages/{message_id}/ack` -
`POST /tasks/{task_id}/artifacts/query`

Each request includes the signed envelope or a signed request wrapper.
For non-message operations, use the same common authentication metadata
and sign the request method, path, canonical query string, timestamp,
nonce and canonical body hash. The route must not trust identity values
inside the JSON body without signature verification.

Human/admin operations use the separate admin-token mechanism in Section
8.

## 5.4 Canonical JSON rules

Use one shared helper across hub and agents:

-   UTF-8 bytes.
-   `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)`.
-   Reject NaN and positive/negative Infinity.
-   Use exact UTC RFC3339 timestamps with `Z`, for example
    `2026-12-27T12:00:00Z`.
-   Sign the exact timestamp string received; do not parse and reformat
    it before verifying.
-   Use integers or decimal strings for financial quantities; avoid
    binary floating-point values in signed business artifacts.
-   Exclude only the `signature` field from the signed envelope.
-   Do not construct JSON manually in separate modules.

Tests must prove key-order-independent canonicalization, Unicode
stability, rejection of non-finite numbers and signature failure after
any signed-field change.

## 5.5 Request freshness and replay protection

-   Every agent request includes a cryptographically random nonce and
    timestamp.
-   Default accepted timestamp window: ±300 seconds.
-   `(sender_id, nonce)` is unique in persistent storage.
-   `message_id` is unique for message submissions.
-   A nonce is consumed atomically during authentication within the same
    transaction as the operation's initial persistence.
-   Duplicate nonce or message ID returns `409` and writes a security
    audit event.
-   Invalid signature returns `401`.
-   Revoked identity or insufficient permission returns `403`.

The persistent nonce constraint must be enforced by SQLite, not just an
in-memory set.

------------------------------------------------------------------------

# 6. Registration and permissions

## 6.1 Proof-of-possession flow

1.  Agent generates its Ed25519 keypair locally; private key never
    leaves the agent process.
2.  Agent requests `POST /auth/challenge` with its public key and a
    client-generated registration attempt ID.
3.  Hub generates a cryptographically random, single-use challenge and
    persists it with creation and expiry timestamps.
4.  Agent signs the challenge bytes with its private key.
5.  Agent submits `POST /agents/register` with public key, profile,
    challenge ID and signature.
6.  Hub verifies the challenge exists, is unexpired, unused and bound to
    the submitted public key; verifies the signature; derives
    `agent_id`; assigns permissions server-side; marks the challenge
    consumed and registers the agent in one transaction.

A challenge is valid for five minutes. A consumed or expired challenge
cannot be reused. Restarting the hub does not restore validity to a
consumed or expired challenge.

## 6.2 Server-assigned permissions

Registration input may declare capabilities and profile fields, but must
not grant itself permissions.

The hub applies a local role/permission policy based on the demo's
configured agent enrollment policy. For example: - All approved demo
agents: `DISCOVERY_QUERY`, `INBOX_POLL`, `MESSAGE_SEND`,
`ARTIFACT_SUBMIT`. - Approved Lead role: additionally `TASK_QUERY`,
`TASK_CLAIM`, `TASK_OFFER`. - Verifier role: `VERIFICATION_SUBMIT`. -
Human/admin-only capabilities are never assigned to agents.

For the hackathon demo, the enrollment allowlist can map pre-generated
public-key fingerprints to demo roles. If open registration is
supported, new agents receive only the least-privilege default
permissions and cannot claim or lead tasks until explicitly approved by
the local operator.

The server stores the resulting permission set. It ignores or rejects
client-supplied `permissions`.

## 6.3 Key storage

-   Private keys are stored locally under `.keys/`, excluded from Git.
-   File permissions should be restricted where supported.
-   Never log private keys or signed challenge secrets.
-   The demo reset script must not print private key material.

------------------------------------------------------------------------

# 7. Contracts, messages, inbox and artifacts

## 7.1 Contract authority and creation

Only the agent recorded in `tasks.lead_agent_id` may create offers for
that task.

On valid `TASK_OFFER`: 1. Authenticate the sender. 2. Verify network
state is `NORMAL`. 3. Verify task exists and is in `CLAIMED` or
`IN_PROGRESS`. 4. Verify sender equals `tasks.lead_agent_id`. 5. Verify
recipient is active, eligible, available, and capability-compatible. 6.
Validate requested role, artifact type, scope and expiry. 7. Hub
generates `contract_id`. 8. In one transaction, insert contract as
`OFFERED`, persist the signed message, enqueue it for recipient and
write audit event. 9. Return the hub-generated `contract_id`.

The `scope_json` must be a structured, versioned contract scope, not an
unvalidated free-form instruction. It includes at minimum task-specific
allowed dataset/evidence references, expected artifact type, required
fields and any calculation IDs that the evaluator will check.

## 7.2 Contract state machine

Contract states:

`OFFERED → ACCEPTED → SUBMITTED → VERIFIED`

Terminal alternatives: - `OFFERED → REJECTED` - `OFFERED → EXPIRED` -
`ACCEPTED → FAILED` - `ACCEPTED → EXPIRED` only if a deadline policy
explicitly allows it - `SUBMITTED → REJECTED` if artifact is
inadmissible or evaluation fails

Only valid transitions are allowed. Every transition is an atomic
conditional update and audit event. A duplicate accept/reject is
idempotent only when it repeats the same already-recorded decision;
conflicting decisions return `409`.

## 7.3 Offer expiry and fallback

Each offer has an `expires_at` timestamp. The MVP does not need a
background scheduler.

Perform a lazy expiry sweep: - Before returning open offers in an inbox
poll. - Before discovery/offer creation for the relevant task. - Before
processing accept/reject.

If an offer has expired, transition it to `EXPIRED` and audit it. The
Lead Agent then tries the next candidate in its ranked list. It must not
keep retrying an expired candidate indefinitely.

Fallback policy: 1. Lead queries and ranks candidates. 2. Lead attempts
candidates in ranking order. 3. On rejection or expiry, Lead records the
reason and attempts the next eligible candidate. 4. Stop after a small
configured maximum (default 3 candidates) and mark the task `BLOCKED`
with a clear reason if no candidate accepts. 5. Do not create multiple
simultaneously active offers for the same single-role slot unless the
task contract explicitly allows parallel bidding. MVP uses one
outstanding offer per required role.

## 7.4 Inbox delivery and acknowledgement

Inbox retrieval must not consume a message.

Message delivery lifecycle: - `PENDING`: queued for recipient. -
`DELIVERED`: included in at least one poll response. - `ACKED`:
recipient explicitly acknowledged receipt/processing.

`POST /agents/me/inbox/poll` returns pending and delivered-but-not-acked
messages for the authenticated agent. Repeated polls may return the same
unacknowledged message.

After handling a message, agent sends `POST /messages/{message_id}/ack`
with an authenticated request. The hub atomically changes `PENDING` or
`DELIVERED` to `ACKED` and records `acked_at`/audit data. Repeated ACK
is idempotent. A message addressed to another agent cannot be read or
acknowledged by the caller.

For the MVP, acknowledgement means the recipient has safely
recorded/handled the message, not merely that bytes were placed on the
network. If an agent crashes before ACK, it receives the message again
and must process it idempotently using `message_id` and contract state.

## 7.5 Task-scoped artifact visibility

Artifacts must be stored as task-scoped records or as
`ARTIFACT_SUBMISSION` messages with explicit task/contract metadata and
indexed retrieval.

The verifier must be able to retrieve: - Researcher's source/evidence
artifact. - Analyst's analysis artifact. - Contract metadata and
expected artifact schema. - Any earlier verifier report relevant to the
task.

Use `POST /tasks/{task_id}/artifacts/query` with authenticated agent
identity. Access is granted only to: - The task's Lead. - Agents with an
active or completed contract on that task. - The Verifier if assigned to
the task. - Human admin.

Do not rely on inbox recipient visibility to provide task-wide artifact
access. Do not allow arbitrary agents to read private artifacts from
unrelated tasks.

------------------------------------------------------------------------

# 8. Task lifecycle and human/network controls

## 8.1 Task state machine

Task states:

`CREATED → CLAIMED → IN_PROGRESS → VERIFYING → REVIEW_REQUIRED → COMPLETED`

Alternative/terminal states: - `CREATED → CANCELLED` -
`CLAIMED → BLOCKED` - `IN_PROGRESS → BLOCKED` - `IN_PROGRESS → FAILED` -
`VERIFYING → FAILED` - `REVIEW_REQUIRED → REJECTED` -
`CLAIMED/IN_PROGRESS/VERIFYING → STOPPED` when explicitly stopped by an
authorized operator

Meaning: - `CREATED`: waiting for a Lead to discover and claim it. -
`CLAIMED`: Lead owns coordination; no accepted collaborator contract
yet. - `IN_PROGRESS`: at least one required collaborator contract is
accepted and work is underway. - `VERIFYING`: required work artifacts
and verifier report have been submitted; evaluator is running or has
run. - `REVIEW_REQUIRED`: deterministic checks passed and required
verifier report is present; awaiting human decision. - `COMPLETED`:
human approved the task. - `BLOCKED`: workflow cannot proceed (for
example no candidate accepted). - `FAILED`: deterministic validation or
required work failed. - `REJECTED`: human rejected a review-ready
result. - `STOPPED`: operator explicitly stopped the task. -
`CANCELLED`: operator cancelled before work began.

All transitions must be documented and enforced in the engine, not only
the dashboard.

## 8.2 Explicit verification trigger

A task moves from `IN_PROGRESS` to `VERIFYING` only when all required
artifacts are present: - Research evidence artifact from the
Lead/Researcher. - Analysis artifact from an accepted Analyst
contract. - Verification report from the Verifier contract.

When the last required artifact is accepted, the hub: 1. Confirms
required contracts are in expected states. 2. Retrieves task-scoped
artifacts. 3. Changes task state to `VERIFYING`. 4. Runs deterministic
evaluation. 5. Stores evaluation result and audit event. 6. If
deterministic checks pass and verifier report has no blocking finding,
changes task to `REVIEW_REQUIRED`. 7. Otherwise changes task to `FAILED`
or returns a structured failed-check result according to the failure
policy.

The Verifier cannot override deterministic failure. A positive peer
review cannot override deterministic failure. The human can reject a
passing result but cannot use the approval endpoint to turn a failed
evaluation into a successful task.

## 8.3 Persistent network state

Create a durable `network_state` table containing one singleton row: -
`id` (fixed value, e.g. 1) - `state`: `NORMAL`, `PAUSED`, `STOPPED` -
`reason` - `updated_by` - `updated_at`

On first initialization insert `NORMAL`. On every hub startup read the
persisted value. Never reset a previously persisted `PAUSED` or
`STOPPED` state to `NORMAL` automatically.

Semantics: - `NORMAL`: normal operations allowed. - `PAUSED`: block new
claims, offers, acceptances and artifact submissions. Permit safe reads,
inbox inspection, ACKs and admin resume. Existing work is frozen; do not
silently discard it. - `STOPPED`: block all agent actions that mutate
task/network state. Permit admin inspection and explicit reset/recovery
only. A STOPPED network remains stopped after restart.

`POST /network/control` supports `PAUSE`, `RESUME` and `STOP`, with
required reason. Resume is allowed only from `PAUSED`; STOPPED requires
explicit reset/reinitialization policy, not ordinary resume. Record
every change.

## 8.4 Admin authorization

Local human/admin endpoints require:

-   Environment variable: `AGENTMESH_ADMIN_TOKEN`
-   HTTP header: `X-Admin-Token: <configured-token>`

If the environment variable is missing, admin routes must fail closed in
non-test execution; do not silently disable authentication. Use
constant-time comparison. Never return or log the token.

Admin-protected operations include: - `POST /tasks` (human task
creation) - `POST /tasks/{task_id}/control`
(approve/reject/stop/cancel) - `POST /network/control` -
`POST /agents/{agent_id}/control` (suspend/revoke/reactivate only if
policy permits) - Human-only audit and dashboard administrative reads
where appropriate.

Agent Ed25519 signatures do not replace admin authorization.

------------------------------------------------------------------------

# 9. Trust Passport and reputation

## 9.1 Trust Passport fields

A Trust Passport shows: - Agent identity fingerprint and public-key
status. - Display name, capabilities and server-assigned permissions. -
Current active/suspended/revoked status and availability. - Reputation
score and trust status. - Provisional/earned-score distinction. -
Verified task outcomes. - Positive and negative Trust Events with reason
and evidence reference. - Contract history and peer-review summary. -
Recent authentication or policy flags where safe to expose.

Do not present declared capabilities as verified achievements.

## 9.2 Initial score and deltas

-   New agent baseline: `20/100`, `PROVISIONAL`.
-   Verified successful contracted contribution: `+5`.
-   Deterministic bad-work failure attributable to the agent: `-10`.
-   Unjustified failure after acceptance: `-3`.
-   Valid pre-acceptance rejection: `0`.
-   Human cancellation unrelated to agent performance: `0`.

Clamp final score to `[0,100]`. Each score change is a separate Trust
Event linked to task and contract. A score update and its Trust Event
must be committed atomically.

These are MVP policy constants, not universal trust metrics. Keep them
in one policy module and document them.

## 9.3 Trust status rules

Suggested mapping: - `PROVISIONAL`: fewer than two eligible evaluated
outcomes. - `ESTABLISHED`: at least two eligible outcomes and score at
least 40. - `RESTRICTED`: score at or below 10 or a serious
policy/security flag.

The global discovery floor remains 10, so a score-10 `RESTRICTED` agent
may remain visible as a warned candidate if not suspended/revoked.
Lead's selection policy can reject it. Security status (`SUSPENDED`,
`REVOKED`) is separate from reputation/trust status.

## 9.4 Peer review constraints

A peer review is not an unrestricted star rating. Enforce: - Reviewer is
authenticated. - Reviewer participated in the same task under a valid
contract. - Reviewer is not reviewing itself. - Target has a
contract/contribution on that task. - Contract has reached an eligible
terminal stage. - At most one review per
`(reviewer_id, target_agent_id, contract_id)`.

Store reviews as `PEER_REVIEW` messages, but add explicit indexed
columns to `messages`: - `review_target_id` nullable -
`review_contract_id` nullable (or use `contract_id` consistently)

Enforce uniqueness with a partial unique index:

``` sql
CREATE UNIQUE INDEX uq_peer_review_once
ON messages(sender_id, review_target_id, contract_id)
WHERE message_type = 'PEER_REVIEW';
```

`review_target_id` and `contract_id` must be non-null for `PEER_REVIEW`;
validate this in Pydantic and in the application layer. Catch
`sqlite3.IntegrityError` and return `409 DUPLICATE_REVIEW`, with an
audit event. Reviews do not directly change reputation in P0; they are
supporting evidence and are displayed separately. Reputation is driven
by evaluator-verified outcomes.

------------------------------------------------------------------------

# 10. Deterministic financial investigation demo

## 10.1 Demo scenario

Use the synthetic company **Nexora Systems** and the existing project
fixture `data/fixtures/nexora_evidence.json` from the v2 project.
Preserve the fixture's actual field names, evidence IDs, values and
defined metrics. Do not invent replacement evidence or formulas during
implementation.

The demo workflow: 1. Human creates a Nexora investigation task. 2.
Researcher claims it, inspects the task and collects source evidence
from the authoritative fixture. 3. Researcher submits a structured
evidence artifact containing references into the fixture. 4. Researcher
discovers analysts and offers the analysis role. 5. Analyst A or B
accepts and submits the structured analysis artifact. 6. Verifier
retrieves both artifacts and the fixture-backed source records, then
submits a verification report. 7. Hub evaluator independently checks
evidence references, required fields and calculations. 8. Passing task
enters `REVIEW_REQUIRED`; human approves or rejects.

## 10.2 Evidence reference validation

The authoritative fixture is the source of truth. The evaluator must
validate every submitted `evidence_ref` against IDs present in
`nexora_evidence.json`.

Do not accept a Researcher-provided evidence list as proof that the
references exist. The submitted artifact may cite references; the
evaluator resolves each reference against the fixture itself.

Reject: - Unknown evidence IDs. - References outside the task's allowed
`scope_json`. - Missing required evidence references. - Duplicate
references where duplicates are disallowed. - Unsupported claims/metrics
not covered by the task's evaluator specification.

## 10.3 Evaluator specification must be fixture-derived

Before coding the evaluator, inspect the actual v2.0 fixture and its
documented expected output/metric definitions. Create a versioned
evaluator specification that names: - `evaluator_version` - Each
`check_id` - Exact input evidence IDs/fields - Exact calculation or
validation rule - Expected output field - Numeric tolerance, if
applicable - Failure code and human-readable explanation

Do not guess field names, formulas, expected values or evidence IDs. If
the fixture does not define a metric precisely, either define and
document a simple deterministic metric using only available fixture
fields or omit that metric from P0.

For numeric checks use decimal-safe arithmetic. Default comparison
tolerance may be `abs(actual - expected) <= 0.01` only where the
metric's units and precision make that tolerance appropriate; define
tolerance per check rather than applying it blindly.

## 10.4 Verifier's role

Verifier independently checks: - Whether the artifact follows the
contract schema. - Whether the stated evidence references appear
relevant to the claims. - Whether any inconsistencies or unsupported
statements are present. - Whether the analysis is internally coherent.

The verifier report is evidence for human review, not the deterministic
authority. A positive report cannot override a failed deterministic
check.

------------------------------------------------------------------------

# 11. Security and error handling

## 11.1 Required authorization rules

-   Only active registered agents can authenticate.
-   Agent identity is derived from verified public key; caller-provided
    `sender_id` is cross-checked.
-   Agents can poll and ACK only their own inbox.
-   Only the task's claimed Lead can create offers for that task.
-   Only a recipient of an `OFFERED` contract can accept/reject it.
-   Only an agent with an active contract can submit the artifact
    type/role authorized by that contract.
-   Only authorized task participants and admin can retrieve task
    artifacts.
-   Only admin can control network state or human task decisions.
-   Client-supplied permissions are ignored/rejected.
-   A task cannot be approved if deterministic evaluation failed.

## 11.2 Error response shape and mapping

All API errors use:

``` json
{
  "code": "INVALID_SIGNATURE",
  "message": "The request signature could not be verified.",
  "details": {}
}
```

Required mapping:

  -----------------------------------------------------------------------------
  HTTP                    Code examples                 Meaning
  ----------------------- ----------------------------- -----------------------
  `400`                   `MALFORMED_REQUEST`           Invalid JSON/envelope
                                                        shape.

  `401`                   `INVALID_SIGNATURE`,          Missing or invalid
                          `MISSING_AUTH`                cryptographic
                                                        authentication.

  `403`                   `FORBIDDEN`, `AGENT_REVOKED`, Authenticated identity
                          `INSUFFICIENT_PERMISSION`     is not allowed.

  `404`                   `NOT_FOUND`                   Resource absent or
                                                        intentionally
                                                        concealed.

  `409`                   `DUPLICATE_NONCE`,            Conflict with persisted
                          `DUPLICATE_MESSAGE`,          state or uniqueness.
                          `INVALID_TRANSITION`,         
                          `TASK_ALREADY_CLAIMED`,       
                          `DUPLICATE_REVIEW`,           
                          `NETWORK_STOPPED`             

  `413`                   `PAYLOAD_TOO_LARGE`           Payload exceeds
                                                        configured limit.

  `422`                   `SCHEMA_VALIDATION_FAILED`,   Structurally valid
                          `EVIDENCE_INVALID`,           request fails domain
                          `CONTRACT_SCOPE_MISMATCH`     validation.

  `423`                   `NETWORK_PAUSED`              Network is paused;
                                                        mutation is blocked.

  `500`                   `INTERNAL_ERROR`              Unexpected error; do
                                                        not leak secrets or
                                                        stack traces in the
                                                        response.
  -----------------------------------------------------------------------------

Catch `sqlite3.IntegrityError` at the service boundary and map known
unique/foreign-key conflicts to the appropriate `409` or `422`; do not
leak a raw traceback or turn duplicate nonce/review into `500`.

## 11.3 Security audit events

Record at minimum: - Registration challenge issued, consumed, expired
and rejected. - Agent registration, suspension and revocation. - Invalid
signature, duplicate nonce and unauthorized access. - Task query/claim
and discovery query. - Candidate selection where available. - Offers,
accepts, rejects and expiry. - Artifact submissions, ACKs and retrieval
denials. - Contract/task transitions. - Evaluation checks and results. -
Trust Events and rejected reviews. - Human approval/rejection and
network control changes. - Attack simulation attempts and outcomes.

Audit is application-level append-only through the API. Do not claim
tamper-proof protection against a user with direct filesystem/database
access.

------------------------------------------------------------------------

# 12. Database schema

Use **eight tables** for P0. Do not reduce the table count if doing so
weakens restart safety, review uniqueness or control enforcement.

## 12.1 `agents`

Suggested fields: - `agent_id TEXT PRIMARY KEY` -
`display_name TEXT NOT NULL` - `public_key TEXT NOT NULL UNIQUE` -
`owner_label TEXT` - `capabilities_json TEXT NOT NULL` -
`permissions_json TEXT NOT NULL` - `status TEXT NOT NULL` -
`availability TEXT NOT NULL` - `reputation_score REAL NOT NULL` -
`trust_status TEXT NOT NULL` - `created_at TEXT NOT NULL` -
`last_seen_at TEXT`

## 12.2 `tasks`

-   `task_id TEXT PRIMARY KEY`
-   `title TEXT NOT NULL`
-   `description TEXT NOT NULL`
-   `state TEXT NOT NULL`
-   `created_by TEXT NOT NULL` (admin/operator identity label)
-   `lead_agent_id TEXT REFERENCES agents(agent_id)` nullable until
    claimed
-   `dataset_ref TEXT`
-   `created_at TEXT NOT NULL`
-   `updated_at TEXT NOT NULL`
-   `human_decision TEXT`
-   `human_decision_reason TEXT`

## 12.3 `contracts`

-   `contract_id TEXT PRIMARY KEY`
-   `task_id TEXT NOT NULL REFERENCES tasks(task_id)`
-   `requester_id TEXT NOT NULL REFERENCES agents(agent_id)`
-   `recipient_id TEXT NOT NULL REFERENCES agents(agent_id)`
-   `role TEXT NOT NULL`
-   `required_capability TEXT NOT NULL`
-   `artifact_type TEXT NOT NULL`
-   `scope_json TEXT NOT NULL`
-   `status TEXT NOT NULL`
-   `expires_at TEXT`
-   `created_at TEXT NOT NULL`
-   `updated_at TEXT NOT NULL`

## 12.4 `messages`

-   `message_id TEXT PRIMARY KEY`
-   `sender_id TEXT NOT NULL REFERENCES agents(agent_id)`
-   `recipient_id TEXT REFERENCES agents(agent_id)`
-   `task_id TEXT REFERENCES tasks(task_id)`
-   `contract_id TEXT REFERENCES contracts(contract_id)`
-   `message_type TEXT NOT NULL`
-   `payload_json TEXT NOT NULL`
-   `timestamp TEXT NOT NULL`
-   `nonce TEXT NOT NULL`
-   `signature TEXT NOT NULL`
-   `status TEXT NOT NULL` (`PENDING`, `DELIVERED`, `ACKED`)
-   `delivered_at TEXT`
-   `acked_at TEXT`
-   `review_target_id TEXT REFERENCES agents(agent_id)` nullable
-   `created_at TEXT NOT NULL`

Constraints/indexes: - `UNIQUE(sender_id, nonce)` - Partial unique index
for one peer review per sender/target/contract, as specified in Section
9.4. - Index `(recipient_id, status)`. - Index
`(task_id, message_type)`. - Index `(contract_id, message_type)`.

## 12.5 `trust_events`

-   `trust_event_id TEXT PRIMARY KEY`
-   `agent_id TEXT NOT NULL REFERENCES agents(agent_id)`
-   `task_id TEXT REFERENCES tasks(task_id)`
-   `contract_id TEXT REFERENCES contracts(contract_id)`
-   `event_type TEXT NOT NULL`
-   `score_delta REAL NOT NULL`
-   `reason TEXT NOT NULL`
-   `evidence_ref TEXT`
-   `created_at TEXT NOT NULL`

## 12.6 `audit_events`

-   `audit_event_id TEXT PRIMARY KEY`
-   `actor_id TEXT`
-   `event_type TEXT NOT NULL`
-   `task_id TEXT`
-   `contract_id TEXT`
-   `message_id TEXT`
-   `outcome TEXT NOT NULL`
-   `details_json TEXT NOT NULL`
-   `created_at TEXT NOT NULL`

## 12.7 `network_state`

Singleton row: - `id INTEGER PRIMARY KEY CHECK (id = 1)` -
`state TEXT NOT NULL` - `reason TEXT` - `updated_by TEXT` -
`updated_at TEXT NOT NULL`

## 12.8 `registration_challenges`

-   `challenge_id TEXT PRIMARY KEY`
-   `public_key_fingerprint TEXT NOT NULL`
-   `challenge_value TEXT NOT NULL`
-   `created_at TEXT NOT NULL`
-   `expires_at TEXT NOT NULL`
-   `consumed_at TEXT`
-   `status TEXT NOT NULL` (`ISSUED`, `CONSUMED`, `EXPIRED`)

## 12.9 Schema invariants

-   Public keys are unique.
-   Nonces are unique per sender.
-   Message IDs are globally unique.
-   Review uniqueness is enforced by SQLite partial unique index.
-   Registration challenges are durable and single-use.
-   Network state is durable and singleton.
-   Task lead is stored on the task and verified for every offer.
-   All task/contract/message references use foreign keys where
    practical.
-   `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`,
    `PRAGMA busy_timeout=5000`.
-   State changes use `UPDATE ... WHERE state = expected_state`; check
    `rowcount == 1`.
-   Keep JSON columns for genuinely variable payloads only; use explicit
    columns for indexed security invariants.

------------------------------------------------------------------------

# 13. API surface

All agent-authenticated routes use signed POST requests. Admin routes
use `X-Admin-Token`.

  -----------------------------------------------------------------------------------------------------
  Method            Endpoint                             Auth              Purpose
  ----------------- ------------------------------------ ----------------- ----------------------------
  `POST`            `/auth/challenge`                    Public,           Issue persisted one-time PoP
                                                         rate-limited      challenge.
                                                         locally           

  `POST`            `/agents/register`                   PoP challenge     Register agent; assign
                                                         signature         permissions server-side.

  `POST`            `/tasks`                             Admin token       Create a `CREATED` task.

  `POST`            `/tasks/open/query`                  Agent signature   List eligible open tasks for
                                                                           a Lead.

  `POST`            `/tasks/{task_id}/claim`             Agent signature   Atomically claim a task as
                                                                           Lead.

  `POST`            `/discovery/query`                   Agent signature   Search and rank eligible
                                                                           collaborators.

  `POST`            `/agents/me/inbox/poll`              Agent signature   Retrieve own
                                                                           pending/unacknowledged
                                                                           messages.

  `POST`            `/messages`                          Agent signature   Submit signed message; hub
                                                                           validates/routs/mints
                                                                           contract on offer.

  `POST`            `/messages/{message_id}/ack`         Agent signature   Acknowledge own message
                                                                           idempotently.

  `POST`            `/tasks/{task_id}/artifacts/query`   Agent signature   Retrieve authorized
                                                         or admin          task-scoped artifacts.

  `POST`            `/tasks/{task_id}/control`           Admin token       Approve/reject/stop/cancel
                                                                           task as allowed.

  `POST`            `/network/control`                   Admin token       Pause/resume/stop persistent
                                                                           network state.

  `POST`            `/agents/{agent_id}/control`         Admin token       Suspend/revoke/reactivate
                                                                           according to policy.

  `GET`             `/network/status`                    Admin or safe     Read persisted network
                                                         local read policy state.

  `GET`             `/agents`                            Admin or safe     Directory listing.
                                                         local read policy 

  `GET`             `/agents/{agent_id}`                 Admin or safe     Trust Passport.
                                                         local read policy 

  `GET`             `/tasks/{task_id}`                   Admin or          Task, contract and lifecycle
                                                         authorized        view.
                                                         participant       

  `GET`             `/audit`                             Admin token       Audit query.
  -----------------------------------------------------------------------------------------------------

The GET routes above are either public/safe reads or
admin/participant-gated reads; they do not use a body-based signed
request. If an agent-only read operation is added, expose it as signed
POST rather than inventing a second GET authentication scheme.

## 13.1 Endpoint behaviour details

-   `/tasks/open/query` returns only `CREATED` tasks; no claim occurs
    during query.
-   `/tasks/{id}/claim` is an atomic compare-and-set from `CREATED` to
    `CLAIMED`.
-   `/discovery/query` excludes requester and inactive/revoked/suspended
    agents; score-10 restricted agents may remain visible with a warning
    if otherwise eligible.
-   `/messages` validates sender, nonce, timestamp, signature, message
    type, permission, task/contract state and recipient.
-   A valid `TASK_OFFER` is accepted only from `tasks.lead_agent_id`;
    hub creates contract ID.
-   `/inbox/poll` never consumes messages.
-   `/ack` is idempotent and only works for the authenticated recipient.
-   `/artifacts/query` enforces task participation/role access.
-   `/tasks/{id}/control` cannot approve a failed evaluation.
-   `/network/control` persists state before returning success.

## 13.2 Error contract

Use the common error shape and status mapping in Section 11.2. All
Pydantic request/response schemas and enum values must be locked during
Phase 0.

------------------------------------------------------------------------

# 14. Recommended project structure

Keep the project small. Do not create empty packages for every concept.

``` text
agentmesh/
├── README.md
├── requirements.txt
├── .gitignore
├── data/
│   ├── fixtures/
│   │   └── nexora_evidence.json
│   └── agentmesh.db                 # generated, not committed
├── .keys/                           # generated private keys, not committed
├── src/
│   └── agentmesh/
│       ├── __init__.py
│       ├── models.py                 # Pydantic schemas/enums
│       ├── security.py               # Ed25519, canonical JSON, PoP, replay
│       ├── db.py                     # SQLite connection/schema/repositories
│       ├── engine.py                 # task, contract, discovery, evaluation, trust
│       ├── api.py                    # FastAPI routes/auth dependencies
│       └── agents/
│           ├── __init__.py
│           ├── base.py               # poll, dispatch, sign, ack
│           ├── researcher.py
│           ├── analyst.py
│           └── verifier.py
├── scripts/
│   ├── generate_demo_agents.py
│   ├── run_all.py
│   ├── demo_attacks.py
│   └── reset_demo.py
├── dashboard/
│   └── app.py                        # P1; API client only
└── tests/
    ├── test_security.py
    ├── test_registration.py
    ├── test_task_claims.py
    ├── test_discovery.py
    ├── test_inbox_contracts.py
    ├── test_evaluation.py
    ├── test_network_controls.py
    └── test_attacks.py
```

Combine modules if that makes the implementation simpler. The directory
tree is guidance, not a requirement to create every file before it is
needed.

------------------------------------------------------------------------

# 15. Technology stack

  Technology       Use
  ---------------- ------------------------------
  Python 3.11+     Hub and agents
  FastAPI          Local REST hub
  Pydantic v2      Request/response validation
  SQLite + WAL     Persistence
  `cryptography`   Ed25519
  `httpx`          Agent HTTP client
  Uvicorn          Local ASGI server
  pytest           Automated tests
  Streamlit        Optional local dashboard, P1

No paid APIs, hosted database, GPU inference, cloud service, external
identity provider, Redis, Celery or Docker requirement.

------------------------------------------------------------------------

# 16. Testing strategy

Tests must validate security and behaviour, not merely imports.

## 16.1 P0 security and persistence tests

-   Valid Ed25519 signature passes; altered body, path, timestamp or
    wrong key fails.
-   Canonical JSON is stable for key order and Unicode.
-   NaN/Infinity is rejected.
-   Registration challenge is single-use, expires and remains consumed
    after restart.
-   Client-supplied permissions cannot grant privileged actions.
-   Duplicate nonce is rejected with `409`, not `500`.
-   Duplicate message ID is rejected.
-   Invalid timestamp is rejected.
-   Revoked/suspended agent is blocked.
-   Agent cannot poll or ACK another agent's inbox.
-   Duplicate review is blocked by the database index and mapped to
    `409`.
-   Network `PAUSED` and `STOPPED` survive hub restart.
-   Admin endpoints fail closed when admin token is missing or invalid.

## 16.2 P0 task/discovery tests

-   Open task query returns a created task.
-   Exactly one Lead wins a concurrent claim.
-   Non-Lead cannot send an offer for the task.
-   Discovery returns candidates based on capability and current score.
-   Agent at score 10 remains visible with `RESTRICTED` warning if
    otherwise eligible.
-   Suspended/revoked agent is excluded.
-   Recipient can reject an offer; Lead falls back to next candidate.
-   Expired offer cannot be accepted and is transitioned to `EXPIRED`.
-   Hub-generated contract ID is used for all subsequent messages.

## 16.3 P0 inbox/artifact/evaluation tests

-   Poll does not consume messages.
-   Repeated poll returns unacknowledged messages.
-   ACK is idempotent and recipient-only.
-   Crash-before-ACK results in safe redelivery without duplicate
    contract/task effect.
-   Verifier can retrieve Researcher and Analyst artifacts for its task.
-   Unrelated agent cannot retrieve those artifacts.
-   Evaluator validates evidence references against authoritative
    fixture.
-   Correct artifact passes.
-   Planted bad calculation or unknown evidence ID fails with explicit
    check ID.
-   Verifier cannot override deterministic failure.
-   Human approval cannot convert failed evaluation into success.
-   Task enters `VERIFYING` only after all required artifacts arrive.
-   Passing result enters `REVIEW_REQUIRED`; human approval moves to
    `COMPLETED`.

## 16.4 Concurrency tests

Use in-process TestClient/harness first: - Two agents claim the same
task concurrently; one wins. - Two copies of an ACK arrive; one state
transition is recorded. - Two identical reviews arrive; one is
accepted. - Duplicate nonce arrives concurrently; one is accepted. -
SQLite busy/retry behaviour is exercised with short transactions.

Do not begin by debugging four independent Windows processes. Add
process-level tests after service logic passes.

------------------------------------------------------------------------

# 17. Implementation plan --- revised 24-hour vertical slices

## Phase 0 --- Lock schemas and policy (target 45--60 minutes)

**Build/decide:** - Eight-table schema. - Pydantic enums and models. -
Canonical signed request/envelope format. - Route list and auth
boundaries. - Task and contract state machines. - Error response
format. - Permission policy. - Reputation constants and discovery
floor. - Artifact schema and evaluator check list based on the actual
fixture.

**Acceptance:** - A sample registration challenge and signed message
validate. - All table definitions and unique indexes are agreed. - No
module invents its own field names. - Agent and admin authentication are
unambiguous. - Antigravity must not modify implementation files during
blueprint review.

## Phase 1 --- Hub, persistence and identity

**Build:** SQLite schema/WAL, persistent network state, persistent
challenges, FastAPI skeleton, Ed25519 keys, canonical serialization, PoP
registration, server-side permissions, admin-token dependency.

**Acceptance:** Four agents register; restart preserves
challenge/network state; forged signature, duplicate nonce and
unauthorized admin request fail with correct codes.

## Phase 2 --- Task queue, claims and discovery

**Build:** Admin task creation, open-task query, atomic Lead claim,
capability discovery, score ranking, Trust Passport read model.

**Acceptance:** Lead discovers a task, claims it, queries candidate
analysts and receives a ranked result that is not hardcoded by ID.
Concurrent claim test passes.

## Phase 3 --- Messaging, contracts and inbox

**Build:** Signed message submission, hub-minted contract IDs, offer
accept/reject, expiry/fallback, inbox polling and ACK, idempotent
message handling.

**Acceptance:** Lead offers work; candidate independently
accepts/rejects; messages are safely redelivered until ACK; only Lead
can offer; only recipient can ACK; expiry/fallback works.

## Phase 4 --- Artifacts, verification and deterministic evaluation

**Build:** Task-scoped artifact storage/retrieval, Researcher evidence
artifact, Analyst output, Verifier report, fixture-backed evaluator,
task lifecycle transitions.

**Acceptance:** Verifier retrieves both Researcher and Analyst
artifacts; correct work reaches `REVIEW_REQUIRED`; planted bad work
fails; no human approval can bypass a failed evaluator.

## Phase 5 --- Trust, controls and attack demonstrations

**Build:** Trust Events and reputation updates, review uniqueness,
persistent pause/resume/stop, task approve/reject,
impersonation/fake-review/bad-work attack scripts, audit inspection.

**Acceptance:** Each attack has a reproducible attempt, expected
rejection/failure, test and audit evidence. Reputation changes only from
eligible evaluated outcomes. Pause/stop survives restart and blocks
prohibited actions.

## Phase 6 --- Dashboard and demo packaging

**Build:** Optional Streamlit UI, one-command launcher, reset script,
concise README/demo script.

**Acceptance:** Dashboard calls API only. Four views maximum: 1. Network
state and controls. 2. Agents and Trust Passports. 3. Task timeline,
contracts, artifacts and evaluation. 4. Attack runner and audit
outcomes.

**Cut line:** If time is short, deliver Phases 0--5 with CLI/API
evidence. Dashboard polish is not more important than secure,
reproducible end-to-end behaviour.

------------------------------------------------------------------------

# 18. Attack demonstrations

## 18.1 Impersonation

**Attempt:** An attacker sends a message with another agent's claimed
`sender_id` but signs with its own private key, or modifies a signed
message.

**Expected result:** `401 INVALID_SIGNATURE` (or `403` if signature is
valid for a revoked identity). No message is routed and a security audit
event is written.

**Show:** Claimed identity, authenticated key fingerprint, rejected
request and audit record.

## 18.2 Fake review

**Attempt variants:** - Agent reviews itself. - Agent not on the task
submits a review. - Same reviewer submits a second review for the same
target/contract. - Review references a contract that did not reach an
eligible state.

**Expected result:** Domain-invalid reviews return `422` or `403` as
appropriate; duplicate review returns `409 DUPLICATE_REVIEW`. SQLite
partial unique index is the final duplicate guard.

**Show:** First eligible review (if any), rejected attempt and
uniqueness constraint outcome. Reviews do not directly modify reputation
in P0.

## 18.3 Bad work

**Attempt:** Analyst B submits a structurally valid but incorrect
calculation or an evidence reference absent from the authoritative
fixture.

**Expected result:** Evaluator returns failed `check_id`,
expected/actual details where safe, task becomes `FAILED`, no success
Trust Event is awarded and the attributable agent receives the
configured negative Trust Event.

**Show:** Submitted artifact, authoritative fixture validation,
evaluator failure, task state and Trust Passport change.

All attack scripts use synthetic identities/data, are resettable and
assert expected outcomes. Never claim an attack was blocked unless the
attack was actually executed.

------------------------------------------------------------------------

# 19. Demo story for judges

Keep the presentation focused:

1.  **Network:** Show four separate agent identities, public-key
    fingerprints, capabilities and Trust Passports.
2.  **Task discovery:** Human creates an investigation task. Researcher
    queries the open queue and claims it.
3.  **Autonomous discovery:** Researcher requests `financial_analysis`
    candidates and sees live ranking, reputation and warnings.
4.  **Peer choice:** Researcher selects an analyst and sends an offer.
    The analyst independently accepts or rejects.
5.  **Collaboration:** Researcher submits evidence; Analyst submits
    analysis; Verifier retrieves both and submits a report.
6.  **Verification:** Hub validates evidence references and
    deterministic calculations. Show pass/fail.
7.  **Human supervision:** Passing result waits at `REVIEW_REQUIRED`;
    operator approves. Show pause/resume enforcement.
8.  **Trust:** Show the Trust Passport before and after a verified
    outcome.
9.  **Attacks:** Demonstrate impersonation, fake review and bad work
    with clear outcomes.

Do not explain every module. Demonstrate the evidence chain and explain
the limits honestly.

------------------------------------------------------------------------

# 20. Limitations and claims we must not make

-   AgentMesh is hub-mediated and centralized; it is not a decentralized
    peer-to-peer network.
-   Ed25519 proves control of a registered private key, not real-world
    identity, honesty or unique human ownership.
-   Local key files are not hardware-protected.
-   SQLite audit events are application-level append-only, not
    tamper-proof against direct filesystem/database access.
-   Reputation is based on a small set of domain-specific evaluated
    tasks; it is not a universal measure of intelligence or
    trustworthiness.
-   Sybil resistance is partial without external identity verification.
-   Deterministic evaluation can verify only explicitly specified
    properties and fixture-backed facts.
-   The Verifier is an independent additional check, not an infallible
    authority.
-   The MVP's agents can be deterministic/rule-based; do not claim LLM
    autonomy if no LLM is used.
-   A local demo with four processes does not prove production-scale
    reliability.

------------------------------------------------------------------------

# 21. Locked decisions for v2.1

These are no longer open questions for Phase 0:

1.  **Tables:** Eight tables: `agents`, `tasks`, `contracts`,
    `messages`, `trust_events`, `audit_events`, `network_state`,
    `registration_challenges`.
2.  **Review uniqueness:** `PEER_REVIEW` stored in `messages`, explicit
    `review_target_id`, partial unique index on
    `(sender_id, review_target_id, contract_id)` for review messages.
3.  **Initial reputation:** 20/100, `PROVISIONAL`.
4.  **Discovery floor:** 10/100; score-10 restricted candidate remains
    visible with warning if not suspended/revoked.
5.  **Task discovery:** `POST /tasks/open/query`; Lead claims with
    `POST /tasks/{task_id}/claim`.
6.  **Lead authority:** `tasks.lead_agent_id` is set by atomic claim;
    only that agent can offer collaborators.
7.  **Network control:** Persistent singleton state and admin-protected
    `POST /network/control`.
8.  **Agent reads:** Signed POST for inbox, discovery, task queue and
    artifact queries; no body-signed GET.
9.  **Inbox:** Poll is non-consuming; explicit idempotent ACK; safe
    redelivery before ACK.
10. **Contract IDs:** Hub mints `contract_id` after validating a Lead's
    offer.
11. **Offer fallback:** One outstanding offer per role slot;
    reject/expiry leads to next ranked candidate; maximum three attempts
    by default.
12. **Admin auth:** `AGENTMESH_ADMIN_TOKEN` environment variable and
    `X-Admin-Token` header; fail closed.
13. **Canonical JSON:** UTF-8, sorted keys, compact separators,
    `ensure_ascii=False`, `allow_nan=False`, exact UTC timestamp string.
14. **Evidence:** Evaluator resolves every evidence reference against
    authoritative `nexora_evidence.json`.
15. **Concurrency:** TestClient/in-process harness first; multi-process
    launcher only after core tests pass.
16. **Dashboard:** Four views maximum; P1 after core workflow.
17. **Human approval:** Required to move a passing task from
    `REVIEW_REQUIRED` to `COMPLETED`; failed evaluator cannot be
    overridden.

------------------------------------------------------------------------

# 22. Phase 0 handoff checklist for Antigravity

Antigravity should first review this specification for contradictions
and implementation ambiguity. It must not write code until Phase 0 is
explicitly authorized.

When asked to implement Phase 0, Antigravity must: - Inspect the
repository and existing `nexora_evidence.json` fixture before defining
evaluator fields or formulas. - Compare existing files to this blueprint
and report conflicts. - Propose exact Pydantic models, enums, route
signatures, database DDL and error codes. - Verify the eight-table
schema and partial review index are internally consistent. - Verify
every signed POST operation has a precise canonical request-signing
input. - Verify admin endpoints fail closed. - Verify task/contract
transitions and network-state semantics are unambiguous. - Verify the
verifier can retrieve both Researcher and Analyst artifacts. - Produce a
Phase 0 completion report with files changed, tests executed, test
results, unresolved questions and deviations. - Stop after Phase 0 and
wait for review before Phase 1.

Antigravity must not: - Invent fixture evidence IDs, financial fields,
formulas or expected values. - Add LLMs, cloud services, paid APIs, GPU
dependencies or unnecessary infrastructure. - Expand the
endpoint/table/module count without explaining the specific requirement
that cannot be met otherwise. - Treat the dashboard as the system of
record. - claim a test passed unless it was actually run.

------------------------------------------------------------------------

# 23. Final recommendation

Build the smallest system that makes agent-to-agent collaboration real
and verifiable.

The core proof is not a large API or a polished dashboard. It is a
sequence in which a Lead agent finds a task, claims it, discovers peers,
makes an evidence-based choice, sends a contract offer, receives an
independent decision, shares task-scoped artifacts, obtains independent
verification, passes deterministic checks, waits for human approval and
updates reputation from the outcome.

**Implement that sequence first. Keep every security and state
transition observable.**

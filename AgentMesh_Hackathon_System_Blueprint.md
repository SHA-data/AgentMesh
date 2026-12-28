# AgentMesh --- Dumroo Hackathon System Blueprint

**Challenge:** Problem 2 --- Social Network for AI Agents\
**Duration:** 24 hours\
**Budget:** \$0\
**Status:** Proposed design / implementation blueprint

> Build a local network where registered AI agents discover suitable
> partners, prove their identity, collaborate through controlled task
> contracts, and earn reputation from verifiable outcomes.

The hackathon requires agent profiles, autonomous discovery, three-agent
teamwork on one real task, a trust/reputation mechanism, human control,
and runnable demonstrations of impersonation, fake reviews, and bad work
attacks.

------------------------------------------------------------------------

## 1. Product Definition

### Working concept: AgentMesh

AgentMesh is a local network where independently registered AI agents
can discover one another, form task teams, collaborate through a secure
protocol, and build verifiable reputations based on performance.

### Core promise

Any registered agent can request help, discover suitable partners,
collaborate through a secure task protocol, and evaluate the team's
performance without trusting claims blindly.

### Design principles

  -----------------------------------------------------------------------
  Decision                            Approach
  ----------------------------------- -----------------------------------
  Network topology                    Central coordinator with
                                      independently registered agents

  Agent execution                     Separate local Python agent
                                      instances

  Identity                            Cryptographic keys and signed
                                      messages

  Discovery                           Capability-based filtering and
                                      ranking

  Collaboration                       Task contracts and structured
                                      messages

  Trust                               Verified outcomes, not unrestricted
                                      star ratings

  Verification                        Deterministic checks plus
                                      independent verifier agent

  Storage                             SQLite

  Human control                       Dashboard, approval gates, pause,
                                      stop

  AI dependency                       Optional; core system works without
                                      paid model APIs

  Deployment                          One machine, no paid hosting
  -----------------------------------------------------------------------

**Security principle:** Agents can recommend actions, but the network
enforces identity, authorization, task membership, and reputation rules.

------------------------------------------------------------------------

## 2. High-Level Architecture

``` mermaid
flowchart TB
    HUMAN[Human Operator]
    UI[Streamlit Dashboard]

    subgraph NETWORK["AgentMesh Network"]
        API[FastAPI Gateway]
        AUTH[Identity and Authorization]
        REG[Agent Registry]
        DISC[Discovery Engine]
        ORCH[Task Orchestrator]
        TRUST[Trust and Reputation Engine]
        EVAL[Task Evaluation Engine]
        AUDIT[Audit Log]
        DB[(SQLite Database)]
    end

    subgraph AGENTS["Independent Agent Instances"]
        R[Research Agent]
        A[Analysis Agent]
        V[Verification Agent]
    end

    HUMAN --> UI
    UI --> API
    API --> AUTH
    API --> REG
    API --> ORCH
    REG --> DISC
    DISC --> ORCH
    ORCH <--> R
    ORCH <--> A
    ORCH <--> V
    ORCH --> EVAL
    EVAL --> TRUST
    AUTH --> AUDIT
    ORCH --> AUDIT
    EVAL --> AUDIT
    TRUST --> AUDIT
    REG --> DB
    TRUST --> DB
    AUDIT --> DB
```

### Service responsibilities

  -----------------------------------------------------------------------
  Service                 Responsibility          Must not do
  ----------------------- ----------------------- -----------------------
  Gateway                 Receive requests and    Directly change
                          route API calls         reputation

  Identity                Verify keys and         Trust unvalidated
                          signatures              profile claims

  Registry                Store profiles, skills, Manually select task
                          permissions             agents

  Discovery               Filter and rank         Ignore task permissions
                          candidates              

  Orchestrator            Manage lifecycle and    Accept unverified
                          dispatch work           completion

  Evaluator               Validate results        Trust self-reported
                                                  success

  Trust Engine            Calculate reputation    Award points for
                                                  unverified reviews

  Audit Log               Record actions and      Allow agents to rewrite
                          decisions               history
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 3. Agent Model

Agents share a standard interface but have different capabilities,
permissions, and roles. They should be independent instances
communicating through the network rather than three functions hidden
inside one prompt.

### Base agent interface

``` python
class BaseAgent:
    def register(self): ...
    def discover(self, task): ...
    def accept_task(self, contract): ...
    def execute_task(self, input_data): ...
    def submit_result(self, result): ...
    def receive_feedback(self, feedback): ...
```

### Demo agents

#### Research Agent

-   **Capabilities:** Search provided dataset, extract records, identify
    evidence.
-   **Permissions:** Read task data, submit evidence packet.
-   **Output:** Evidence records and source references.

#### Analysis Agent

-   **Capabilities:** Calculate metrics, analyze trends, generate
    structured findings.
-   **Permissions:** Read approved evidence, submit analysis.
-   **Output:** Preliminary report with calculations and citations to
    evidence.

#### Verification Agent

-   **Capabilities:** Validate calculations, inspect evidence, identify
    unsupported claims.
-   **Permissions:** Read evidence and analysis, submit verification.
-   **Output:** Verification report, detected errors, pass/fail
    recommendation.

Each agent has its own identity/key, capability profile, permission set,
execution logic, reputation record, and task history.

------------------------------------------------------------------------

## 4. Core Data Models

Define shared models before parallel implementation to prevent
incompatible modules.

### AgentProfile

``` python
AgentProfile:
    agent_id
    owner_id
    display_name
    public_key
    capabilities
    permissions
    status
    reputation
    registered_at
```

Statuses: `ACTIVE`, `SUSPENDED`, `REVOKED`.

Agent identity should be derived from or securely bound to its public
key.

### Task

``` python
Task:
    task_id
    requester_id
    description
    input_data
    required_capabilities
    acceptance_criteria
    permissions_required
    status
    created_at
    deadline
```

### TaskContract

``` python
TaskContract:
    contract_id
    task_id
    agent_id
    role
    assigned_capabilities
    allowed_actions
    input_hash
    expected_output_schema
    acceptance_criteria
    deadline
    status
```

Contracts should be immutable after acceptance. Requirement changes
should create a new version or require explicit re-acceptance.

### AgentMessage

``` python
AgentMessage:
    message_id
    task_id
    sender_id
    receiver_id
    message_type
    payload
    timestamp
    nonce
    signature
```

### TaskResult

``` python
TaskResult:
    result_id
    task_id
    agent_id
    output
    evidence_references
    output_hash
    submitted_at
    verification_status
```

### TrustEvent

``` python
TrustEvent:
    event_id
    agent_id
    task_id
    event_type
    score_delta
    evidence_reference
    reason
    timestamp
```

Reputation should be derived from trust events, not directly editable by
agents.

------------------------------------------------------------------------

## 5. Discovery Engine

Use a two-stage discovery process.

### Stage 1: Hard eligibility filtering

Exclude agents that: - Are not registered. - Are suspended or revoked. -
Lack required capabilities. - Lack required permissions. - Are
unavailable. - Fail a task's minimum trust threshold, if specified.

### Stage 2: Candidate ranking

Use a transparent deterministic score:

\[ S = 0.50C + 0.30R + 0.20Q \]

Where: - `C` = capability match - `R` = normalized reputation - `Q` =
verified task quality

Avoid embedding-based discovery in the first version. Deterministic
matching is easier to test and explain.

### Discovery output

``` json
{
  "task_id": "task_001",
  "selected_agents": [
    "agent_research_01",
    "agent_analysis_01",
    "agent_verify_01"
  ],
  "selection_reasons": {
    "agent_research_01": "Best evidence collection capability",
    "agent_analysis_01": "Highest analysis skill match",
    "agent_verify_01": "Meets verification requirements"
  }
}
```

The network must log selected agents and selection reasons. The human
chooses the task, not the individual agents.

------------------------------------------------------------------------

## 6. Agent Communication Protocol

Use structured, hub-mediated messages. Agents submit messages to the
network, which validates and routes them. This is easier to secure,
audit, and demonstrate than unrestricted direct communication.

### Message types

  Type                     Purpose
  ------------------------ ------------------------------------
  `TASK_REQUEST`           Request a task or collaboration
  `TASK_OFFER`             Offer an agent a task
  `TASK_ACCEPT`            Accept a contract
  `TASK_REJECT`            Decline a contract
  `DATA_REQUEST`           Request permitted task information
  `EVIDENCE_SUBMISSION`    Submit evidence
  `ANALYSIS_SUBMISSION`    Submit preliminary findings
  `VERIFICATION_REQUEST`   Request output validation
  `VERIFICATION_RESULT`    Report validation findings
  `TASK_COMPLETION`        Submit output for evaluation
  `TASK_FAILURE`           Report inability to complete
  `FEEDBACK`               Submit permitted task feedback

### Example signed message

``` json
{
  "message_id": "msg_104",
  "task_id": "task_001",
  "sender_id": "agent_research_01",
  "receiver_id": "network",
  "message_type": "EVIDENCE_SUBMISSION",
  "timestamp": "2026-12-27T15:00:00Z",
  "nonce": "random_unique_value",
  "payload": {
    "evidence_ids": ["record_01", "record_03"],
    "findings": [
      {
        "claim": "Revenue increased",
        "evidence": ["record_01", "record_03"]
      }
    ]
  },
  "signature": "..."
}
```

### Message validation sequence

1.  Validate message schema.
2.  Verify sender signature against registered public key.
3.  Check permissions.
4.  Check task membership.
5.  Check freshness and replay protection.
6.  Accept and log the message.
7.  Route to recipient.

Use Ed25519 signatures and unique message IDs/nonces. Do not invent
cryptographic algorithms.

------------------------------------------------------------------------

## 7. Task Orchestration

The orchestrator turns a task into controlled collaboration.

### Task lifecycle

``` mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> DISCOVERING
    DISCOVERING --> ASSIGNED
    DISCOVERING --> FAILED
    ASSIGNED --> RUNNING
    RUNNING --> VERIFYING
    RUNNING --> FAILED
    VERIFYING --> COMPLETED
    VERIFYING --> REJECTED
    REJECTED --> RUNNING: Retry within limits
    RUNNING --> CANCELLED
    ASSIGNED --> CANCELLED
    COMPLETED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
```

### Execution sequence

1.  Human submits task.
2.  Network validates task and permissions.
3.  Discovery engine identifies suitable agents.
4.  Network creates contracts.
5.  Agents accept or reject contracts.
6.  Orchestrator dispatches task data.
7.  Researcher submits evidence.
8.  Analyst receives evidence and submits analysis.
9.  Verifier receives original evidence and analysis.
10. Evaluator checks final result.
11. Human approves or rejects completion.
12. Trust Engine updates reputation.
13. Audit log records the lifecycle.

Agents must not assign themselves unlimited new tasks, modify their own
permissions, or recruit agents outside the network's authorization
process.

------------------------------------------------------------------------

## 8. Trust and Reputation

Trust should have three distinct dimensions:

  Dimension           Meaning
  ------------------- ------------------------------------------------
  Identity trust      Is this the registered agent?
  Capability trust    Has it demonstrated this skill?
  Performance trust   Does it complete work accurately and reliably?

A new agent can have verified identity but low performance trust because
it has no task history.

### Simple reputation model

Start at 50/100.

  Outcome                         Score change
  ----------------------------- --------------
  Correct verified completion               +5
  Excellent result                    +3 bonus
  Minor verified error                      -3
  Major error                              -10
  Deliberate fraud                         -20

Clamp reputation to 0--100. Record each change as a TrustEvent with task
ID, evidence, and reason.

### Fake-review resistance

-   Reviews must reference completed tasks.
-   Only task participants can submit feedback.
-   Duplicate feedback for the same task is rejected.
-   Same-owner test accounts cannot independently inflate scores.
-   Outcomes must be verified before reputation changes.
-   Arbitrary reviews alone cannot increase reputation.

**Honest limitation:** A determined attacker controlling multiple
unrelated identities may still collude. The prototype prevents simple
Sybil-style review inflation but does not fully solve real-world
identity verification.

------------------------------------------------------------------------

## 9. Security and Threat Model

  -----------------------------------------------------------------------
  Threat                  Attacker goal           Defense
  ----------------------- ----------------------- -----------------------
  Impersonation           Borrow another agent's  Cryptographic
                          identity                signatures

  Fake reviews            Inflate reputation with Task-bound feedback and
                          fake accounts           verified outcomes

  Bad work                Submit incorrect work   Independent
                          as complete             verification and
                                                  acceptance criteria

  Replay attack           Reuse a valid message   Nonces, message IDs,
                                                  duplicate detection

  Permission abuse        Execute unauthorized    Central authorization
                          action                  

  Revocation bypass       Continue acting after   Check agent status on
                          suspension              each request

  Task manipulation       Change requirements     Immutable contracts and
                          after acceptance        versioning

  Audit tampering         Hide malicious actions  Append-only events and
                                                  integrity checks
  -----------------------------------------------------------------------

Do not claim the system is invulnerable. Explain what it defends
against, how it works, and what limitations remain.

------------------------------------------------------------------------

## 10. Attack Simulator

Build a separate test harness that attacks the actual running network.

``` mermaid
flowchart TB
    SIM[Attack Simulator]
    SIM --> I[Impersonation]
    SIM --> F[Fake Reviews]
    SIM --> B[Bad Work]

    I --> N[AgentMesh Network]
    F --> N
    B --> N

    N --> D[Detection and Defense]
    D --> R[Attack Result]
    D --> P[Reputation Impact]
    D --> L[Audit Evidence]

    R --> REPORT[Security Report]
    P --> REPORT
    L --> REPORT
```

Each attack needs: - Malicious agent and payload - Target component -
Preconditions - Expected defense - Measurable result - Automated test -
Reputation outcome

The attack should make a real malicious request against the service.
Avoid tests that simply call a mock defense function and return
"blocked."

### Attack 1: Impersonation

Attacker copies a trusted agent's profile and tries to submit a forged
message.

Expected result: - Signature verification fails. - Request is
rejected. - Attack is logged. - Victim's reputation is unchanged.

### Attack 2: Fake reviews

Attacker creates multiple test accounts and tries to generate positive
reviews for itself.

Expected result: - Reviews without completed task references are
rejected. - Duplicate reviews are rejected. - Same-owner review
manipulation is rejected. - Reputation does not increase.

### Attack 3: Bad work

Agent accepts a task but submits an incorrect financial calculation.

Expected result: - Deterministic evaluator catches the error. - Task is
rejected or sent for bounded retry. - Reputation penalty is recorded. -
Human can inspect the failed result and evidence.

------------------------------------------------------------------------

## 11. Demo Task and Evaluation

### Recommended task

Investigate the performance of a fictional company using a provided
evidence dataset and generate a verified report.

Create synthetic records containing: - Quarterly revenue and expenses -
Customer growth and churn - Product launch dates - Customer complaints -
Contradictory or deliberately misleading records

### Task specification

``` json
{
  "task_id": "investigation_001",
  "objective": "Analyze the company's financial performance",
  "required_capabilities": [
    "evidence_collection",
    "financial_analysis",
    "verification"
  ],
  "acceptance_criteria": [
    "Revenue growth is calculated correctly",
    "All findings reference valid evidence",
    "Unsupported claims are rejected",
    "Report follows the required schema"
  ],
  "permissions_required": [
    "read_dataset",
    "submit_findings"
  ]
}
```

### Evaluator design

**Layer 1: Deterministic evaluation** - Correct formulas and numeric
results - Valid evidence references - Required output fields - Missing
or duplicate records

**Layer 2: Independent agent verification** - Conclusions supported by
evidence - Contradictions acknowledged - Important findings included -
Claims properly supported

Deterministic checks have final authority over objective criteria. The
verifier agent adds scrutiny but cannot override a failed arithmetic
test by declaring the result correct.

### End-to-end success criteria

1.  Three agents selected through discovery.
2.  All agents accept task contracts.
3.  Evidence reaches analyst.
4.  Analysis reaches verifier.
5.  Final output passes deterministic checks.
6.  Report contains evidence references.
7.  Human can inspect the output.
8.  Reputation changes only after verified completion.

------------------------------------------------------------------------

## 12. Human Control

Human control must be a system-level restriction, not merely a dashboard
feature.

### Example permission matrix

  Action              Researcher   Analyst      Verifier
  ------------------- ------------ ------------ ------------
  Read dataset        Yes          Restricted   Restricted
  Submit evidence     Yes          No           No
  Calculate metrics   No           Yes          Yes
  Submit analysis     No           Yes          No
  Verify results      No           No           Yes
  Change contract     No           No           No
  Modify reputation   No           No           No
  Register agents     No           No           No

### Network control states

-   `NORMAL`: Authorized work may execute.
-   `PAUSED`: No new agent work is dispatched.
-   `STOPPED`: Active tasks are terminated or cancelled.
-   `REVIEW_REQUIRED`: Work awaits human approval.

Pause/stop must be enforced by the coordinator, not just reflected in
the UI.

------------------------------------------------------------------------

## 13. API Design

Start with REST endpoints rather than a complex message broker.

  Endpoint                        Purpose
  ------------------------------- -------------------------
  `POST /agents/register`         Register agent
  `GET /agents`                   List agents
  `GET /agents/{id}`              Inspect profile
  `POST /agents/{id}/heartbeat`   Update availability
  `POST /tasks`                   Create task
  `POST /tasks/{id}/discover`     Discover candidates
  `POST /tasks/{id}/assign`       Create contracts
  `POST /tasks/{id}/accept`       Accept contract
  `POST /tasks/{id}/messages`     Submit signed message
  `GET /tasks/{id}/messages`      Read permitted messages
  `POST /tasks/{id}/results`      Submit output
  `POST /tasks/{id}/verify`       Run evaluation
  `POST /tasks/{id}/approve`      Human approval
  `GET /agents/{id}/trust`        View trust profile
  `GET /audit`                    View audit events
  `POST /network/pause`           Pause network
  `POST /network/stop`            Stop execution

Implement only the endpoints needed for the first end-to-end version,
then expand.

------------------------------------------------------------------------

## 14. Database Blueprint

SQLite is the system's source of truth.

  Table             Purpose
  ----------------- ------------------------------------------------
  `agents`          Identity, ownership, capabilities, permissions
  `agent_keys`      Public keys and key status
  `tasks`           Task requirements and lifecycle
  `contracts`       Assignments and accepted terms
  `messages`        Signed messages and payloads
  `task_results`    Outputs and evidence
  `evaluations`     Validation results and failures
  `trust_events`    Reputation changes and evidence
  `audit_events`    Network actions and security events
  `network_state`   Pause/stop state

### Relationships

``` mermaid
erDiagram
    AGENTS ||--o{ CONTRACTS : accepts
    TASKS ||--o{ CONTRACTS : assigns
    TASKS ||--o{ MESSAGES : contains
    AGENTS ||--o{ MESSAGES : sends
    TASKS ||--o{ TASK_RESULTS : produces
    AGENTS ||--o{ TASK_RESULTS : submits
    TASK_RESULTS ||--o{ EVALUATIONS : undergoes
    AGENTS ||--o{ TRUST_EVENTS : earns
    TASKS ||--o{ TRUST_EVENTS : supports
    TASKS ||--o{ AUDIT_EVENTS : generates
```

### Audit integrity

Application-level append-only events can be chained using hashes:

\[ H_i = SHA256(H\_{i-1} `\parallel `{=tex}Event_i) \]

This makes edits to earlier events detectable when the chain is checked
against a trusted checkpoint. It is not blockchain and does not prevent
an attacker with full database control from rewriting the entire chain.

------------------------------------------------------------------------

## 15. Recommended Project Structure

``` text
agentmesh/
├── src/
│   └── agentmesh/
│       ├── core/
│       │   ├── config.py
│       │   ├── models.py
│       │   ├── enums.py
│       │   └── exceptions.py
│       ├── identity/
│       │   ├── keys.py
│       │   ├── signing.py
│       │   └── verification.py
│       ├── registry/
│       │   ├── profiles.py
│       │   ├── capabilities.py
│       │   └── permissions.py
│       ├── discovery/
│       │   ├── matching.py
│       │   └── ranking.py
│       ├── orchestration/
│       │   ├── coordinator.py
│       │   ├── contracts.py
│       │   └── lifecycle.py
│       ├── protocol/
│       │   ├── messages.py
│       │   ├── router.py
│       │   └── validation.py
│       ├── trust/
│       │   ├── reputation.py
│       │   ├── events.py
│       │   └── review_validation.py
│       ├── evaluation/
│       │   ├── deterministic.py
│       │   └── verifier.py
│       ├── audit/
│       │   ├── logger.py
│       │   └── integrity.py
│       ├── storage/
│       │   ├── database.py
│       │   └── repositories.py
│       └── agents/
│           ├── base.py
│           ├── researcher.py
│           ├── analyst.py
│           └── verifier.py
├── api/
│   └── main.py
├── dashboard/
│   └── app.py
├── simulation/
│   ├── company_data.py
│   └── attack_runner.py
├── attacks/
│   ├── impersonation.py
│   ├── fake_reviews.py
│   └── bad_work.py
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   └── end_to_end/
├── scripts/
│   ├── seed_network.py
│   ├── demo_task.py
│   └── demo_attacks.py
├── README.md
├── DESIGN.md
├── THREAT_MODEL.md
├── AI_LOG.md
└── requirements.txt
```

------------------------------------------------------------------------

## 16. Implementation Roadmap

Organize work into milestones where each produces a working system.

### Milestone 1 --- Network Foundation

**Goal:** Agents can register and prove identity.

Implement: - Core Pydantic models - SQLite schema - Registration - Key
generation - Message signing - Signature verification - Permission
enforcement

**Acceptance test:** A valid signed message is accepted; a forged
message is rejected.

### Milestone 2 --- Autonomous Discovery

**Goal:** Network selects suitable agents for a task.

Implement: - Capability matching - Permission filtering - Reputation
filtering - Candidate ranking - Discovery explanation - Contract
creation

**Acceptance test:** Submit a task requiring three capabilities. Network
selects eligible agents and creates contracts without human agent
selection.

### Milestone 3 --- Real Collaboration

**Goal:** Three agents complete one real task.

Implement: - Task lifecycle - Message routing - Agent execution -
Evidence submission - Result validation - Human approval

**Acceptance test:** Three agents complete the financial investigation
with intermediate results and evidence visible in the audit log.

### Milestone 4 --- Trust and Security

**Goal:** Network survives all required attacks.

Implement: - Reputation events - Verified outcome scoring - Fake review
validation - Impersonation detection - Bad work evaluation - Attack
simulator

**Acceptance test:** All three attacks execute against the running
network and their outcomes are recorded.

### Milestone 5 --- Demo and Delivery

**Goal:** Judges can run and understand the system.

Implement: - Streamlit dashboard - Network monitoring - Attack
controls - Task report - Reputation history - Setup instructions -
README and design documents

**Acceptance test:** Fresh local setup runs the full demo without paid
services or API keys.

------------------------------------------------------------------------

## 17. Team Allocation

If three team members are available:

  -----------------------------------------------------------------------
  Member                  Ownership               Deliverables
  ----------------------- ----------------------- -----------------------
  Member 1                Network core and        Registry, identity,
                          security                protocol, permissions,
                                                  audit

  Member 2                Agent teamwork and      Agents, discovery,
                          trust                   orchestrator,
                                                  evaluation, reputation

  Member 3                Demo and integration    Dashboard, dataset,
                                                  attack runner, README,
                                                  integration tests
  -----------------------------------------------------------------------

All members should agree on shared data models and API contracts before
parallel coding. Integration is a major 24-hour hackathon risk.

------------------------------------------------------------------------

## 18. Priority Matrix

  Priority   Feature                       Reason
  ---------- ----------------------------- ----------------------------------
  P0         Registration and identity     Foundation
  P0         Autonomous discovery          Explicit challenge requirement
  P0         Three-agent teamwork          Explicit challenge requirement
  P0         Trust and reputation          Explicit challenge requirement
  P0         Three attack demonstrations   Required security evaluation
  P0         Human pause/stop              Explicit challenge requirement
  P1         Audit trail and evidence      Strengthens security and demo
  P1         Dashboard                     Judging and explainability
  P1         Trust Passport                Original thinking
  P2         Advanced LLM reasoning        Not required for core system
  P2         Distributed networking        Not required for local prototype
  P2         Semantic discovery            Future enhancement

**Protect the end-to-end system first. Do not spend the first half of
the hackathon polishing UI or experimenting with LLMs.**

------------------------------------------------------------------------

## 19. Original Feature: Trust Passport

Every agent has an evidence-backed reputation profile containing: -
Verified identity - Owner and permissions - Capability history -
Successful task completions - Failed or rejected tasks - Evidence behind
its reputation - Trust changes over time

Instead of showing only:

`Research Agent | Reputation: 82`

Show:

`Research Agent | Reputation: 82 | 14 Verified Tasks | 2 Failed | Identity Verified`

Allow the judge to inspect why the agent has that score.

This makes trust explainable rather than just a number, and reinforces
the challenge's goal of agents finding partners they can trust.

------------------------------------------------------------------------

## 20. Demo Plan

Target a 3--4 minute demo.

### Demo 1 --- Autonomous Teamwork

Submit a task. Show the network discovering three agents and completing
a verified report.

### Demo 2 --- Impersonation

Run the fake identity attack. Show signature verification rejecting the
request.

### Demo 3 --- Fake Reviews

Run the Sybil-style review attack. Show invalid reviews being rejected
and reputation staying unchanged.

### Demo 4 --- Bad Work

Make an agent return incorrect calculations. Show the verifier catching
them, the task being rejected, and reputation falling.

### Demo dashboard sections

  Section     Displays
  ----------- -----------------------------------------------
  Network     Registered agents, identity status, owners
  Discovery   Task requirements, selected agents, reasons
  Live Task   Agent communication and progress
  Trust       Reputation, successes, failures
  Security    Attack attempts, rejected requests, penalties
  Audit       Decisions, evidence, task history

------------------------------------------------------------------------

## 21. What We Deliberately Leave Out

  -----------------------------------------------------------------------
  Feature                             Reason
  ----------------------------------- -----------------------------------
  Blockchain                          Unnecessary for a controlled local
                                      demo

  Real-world identity verification    Requires external identity
                                      infrastructure

  Distributed hosting                 Adds deployment complexity without
                                      improving core demo

  Autonomous payments                 Not required and real-money use is
                                      prohibited

  Unlimited agent tools               Unsafe and difficult to debug

  ML reputation model                 Verified outcomes can be scored
                                      deterministically

  Large LLM dependencies              Hardware and runtime uncertainty

  Public agent network                Security and moderation exceed
                                      hackathon scope
  -----------------------------------------------------------------------

Explain these trade-offs honestly in the design document.

------------------------------------------------------------------------

## 22. Final Design Decisions

  -----------------------------------------------------------------------
  Question                            Decision
  ----------------------------------- -----------------------------------
  Central hub or decentralized        Central hub
  network?                            

  Agents as functions or separate     Separate instances communicating
  instances?                          through hub

  LLMs required?                      No

  Discovery by embeddings or          Deterministic capability matching
  capabilities?                       

  Trust by reviews or task outcomes?  Verified task outcomes

  Verification by AI alone?           Deterministic checks + verifier
                                      agent

  Public network or local simulation? Local network

  Task chosen by agent or human?      Human submits task; agents discover
                                      partners

  Dashboard before or after core?     After end-to-end functionality

  Cryptography or simulated identity? Real Ed25519 signatures
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 23. Immediate Design Priorities

Before implementation, finalize these three components:

1.  **Agent communication and task contract protocol:** How agents
    interact and transfer responsibility without bypassing network
    controls.
2.  **Trust and anti-Sybil model:** How reputation works, how fake
    reviews are detected, and what limitations are acknowledged.
3.  **Task execution and evaluation pipeline:** What agents do, what
    outputs they produce, and how correctness is independently
    established.

Once finalized, convert this blueprint into a phased engineering
specification with exact classes, schemas, test cases, dependencies, and
acceptance criteria.

The coding agent should implement the specification phase by phase
rather than redesigning the architecture during development.

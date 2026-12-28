"""Locked Pydantic v2 schemas, enums, and protocol models for AgentMesh v2.1."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class AgentStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    REVOKED = "REVOKED"


class AvailabilityStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    BUSY = "BUSY"


class TrustStatus(StrEnum):
    PROVISIONAL = "PROVISIONAL"
    ESTABLISHED = "ESTABLISHED"
    RESTRICTED = "RESTRICTED"


class NetworkState(StrEnum):
    NORMAL = "NORMAL"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


class NetworkAction(StrEnum):
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    STOP = "STOP"


class TaskState(StrEnum):
    CREATED = "CREATED"
    CLAIMED = "CLAIMED"
    IN_PROGRESS = "IN_PROGRESS"
    VERIFYING = "VERIFYING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    REJECTED = "REJECTED"
    STOPPED = "STOPPED"
    CANCELLED = "CANCELLED"


class TaskControlAction(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    STOP = "STOP"
    CANCEL = "CANCEL"


class AgentControlAction(StrEnum):
    SUSPEND = "SUSPEND"
    REVOKE = "REVOKE"
    REACTIVATE = "REACTIVATE"


class ContractStatus(StrEnum):
    OFFERED = "OFFERED"
    ACCEPTED = "ACCEPTED"
    SUBMITTED = "SUBMITTED"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"


class MessageType(StrEnum):
    TASK_OFFER = "TASK_OFFER"
    TASK_ACCEPT = "TASK_ACCEPT"
    TASK_REJECT = "TASK_REJECT"
    ARTIFACT_SUBMISSION = "ARTIFACT_SUBMISSION"
    TASK_FAILED = "TASK_FAILED"
    PEER_REVIEW = "PEER_REVIEW"


class MessageStatus(StrEnum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    ACKED = "ACKED"


class ChallengeStatus(StrEnum):
    ISSUED = "ISSUED"
    CONSUMED = "CONSUMED"
    EXPIRED = "EXPIRED"


class ArtifactType(StrEnum):
    EVIDENCE_PACK = "evidence_pack"
    FINANCIAL_ANALYSIS = "financial_analysis"
    VERIFICATION_REPORT = "verification_report"


class Permission(StrEnum):
    DISCOVERY_QUERY = "DISCOVERY_QUERY"
    INBOX_POLL = "INBOX_POLL"
    MESSAGE_SEND = "MESSAGE_SEND"
    ARTIFACT_SUBMIT = "ARTIFACT_SUBMIT"
    TASK_QUERY = "TASK_QUERY"
    TASK_CLAIM = "TASK_CLAIM"
    TASK_OFFER = "TASK_OFFER"
    VERIFICATION_SUBMIT = "VERIFICATION_SUBMIT"


# ---------------------------------------------------------------------------
# Explicit State Transition Maps
# ---------------------------------------------------------------------------

TASK_TRANSITIONS: dict[TaskState, set[TaskState]] = {
    TaskState.CREATED: {TaskState.CLAIMED, TaskState.CANCELLED},
    TaskState.CLAIMED: {TaskState.IN_PROGRESS, TaskState.BLOCKED, TaskState.STOPPED},
    TaskState.IN_PROGRESS: {
        TaskState.VERIFYING,
        TaskState.BLOCKED,
        TaskState.FAILED,
        TaskState.STOPPED,
    },
    TaskState.VERIFYING: {
        TaskState.REVIEW_REQUIRED,
        TaskState.FAILED,
        TaskState.STOPPED,
    },
    TaskState.REVIEW_REQUIRED: {TaskState.COMPLETED, TaskState.REJECTED},
    TaskState.COMPLETED: set(),
    TaskState.BLOCKED: {TaskState.IN_PROGRESS, TaskState.STOPPED, TaskState.FAILED},
    TaskState.FAILED: set(),
    TaskState.REJECTED: set(),
    TaskState.STOPPED: set(),
    TaskState.CANCELLED: set(),
}

CONTRACT_TRANSITIONS: dict[ContractStatus, set[ContractStatus]] = {
    ContractStatus.OFFERED: {
        ContractStatus.ACCEPTED,
        ContractStatus.REJECTED,
        ContractStatus.EXPIRED,
    },
    ContractStatus.ACCEPTED: {
        ContractStatus.SUBMITTED,
        ContractStatus.FAILED,
        ContractStatus.EXPIRED,
    },
    ContractStatus.SUBMITTED: {
        ContractStatus.VERIFIED,
        ContractStatus.REJECTED,
    },
    ContractStatus.VERIFIED: set(),
    ContractStatus.REJECTED: set(),
    ContractStatus.EXPIRED: set(),
    ContractStatus.FAILED: set(),
}


# ---------------------------------------------------------------------------
# Common Error Model
# ---------------------------------------------------------------------------


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Registration & Auth Models
# ---------------------------------------------------------------------------


class ChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_key: str = Field(..., min_length=16, max_length=256)
    attempt_id: str = Field(..., min_length=1, max_length=128)


class ChallengeResponse(BaseModel):
    challenge_id: str
    public_key_fingerprint: str
    challenge_value: str
    expires_at: str


class AgentRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_key: str = Field(..., min_length=16, max_length=256)
    display_name: str = Field(..., min_length=1, max_length=100)
    owner_label: str | None = Field(default=None, max_length=100)
    capabilities: list[str] = Field(default_factory=list, max_length=20)
    requested_role: str | None = Field(default=None, max_length=50)
    challenge_id: str
    challenge_signature: str


class AgentProfile(BaseModel):
    agent_id: str
    display_name: str
    public_key: str
    owner_label: str | None = None
    capabilities: list[str]
    permissions: list[str]
    status: AgentStatus
    availability: AvailabilityStatus
    reputation_score: float
    trust_status: TrustStatus
    created_at: str
    last_seen_at: str | None = None


class TrustEventRead(BaseModel):
    trust_event_id: str
    agent_id: str
    task_id: str | None = None
    contract_id: str | None = None
    event_type: str
    score_delta: float
    reason: str
    evidence_ref: str | None = None
    created_at: str


class TrustPassport(BaseModel):
    profile: AgentProfile
    score_is_provisional: bool
    completed_tasks: int
    failed_tasks: int
    rejected_tasks: int
    recent_trust_events: list[TrustEventRead]
    contracts_summary: list[dict[str, Any]] = Field(default_factory=list)
    peer_reviews_received: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Signed Envelope & Signed Action Request
# ---------------------------------------------------------------------------


class SignedEnvelope(BaseModel):
    """Signed message envelope for POST /messages."""

    model_config = ConfigDict(extra="forbid")

    protocol_version: str = "1.0"
    message_id: str = Field(..., min_length=1, max_length=128)
    sender_id: str = Field(..., min_length=1, max_length=128)
    recipient_id: str = Field(..., min_length=1, max_length=128)
    message_type: MessageType
    task_id: str | None = None
    contract_id: str | None = None
    review_target_id: str | None = None
    timestamp: str
    nonce: str = Field(..., min_length=8, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    signature: str


class SignedActionRequest(BaseModel):
    """Signed wrapper for authenticated non-message agent POST endpoints."""

    model_config = ConfigDict(extra="forbid")

    sender_id: str = Field(..., min_length=1, max_length=128)
    method: Literal["POST"] = "POST"
    path: str = Field(..., min_length=1, max_length=256)
    query: str = Field(default="", max_length=512)
    timestamp: str
    nonce: str = Field(..., min_length=8, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    signature: str


# ---------------------------------------------------------------------------
# Task, Discovery, Contract & Evaluation Models
# ---------------------------------------------------------------------------


class TaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1, max_length=2000)
    dataset_ref: str = Field(default="nexora_2025_v1", max_length=128)
    created_by: str = Field(default="human_operator", max_length=100)


class TaskRead(BaseModel):
    task_id: str
    title: str
    description: str
    state: TaskState
    created_by: str
    lead_agent_id: str | None = None
    dataset_ref: str | None = None
    created_at: str
    updated_at: str
    human_decision: str | None = None
    human_decision_reason: str | None = None


class DiscoveryCandidate(BaseModel):
    agent_id: str
    display_name: str
    reputation_score: float
    trust_status: TrustStatus
    capability_match: float
    normalized_reputation: float
    discovery_score: float
    selection_reason: str
    warnings: list[str] = Field(default_factory=list)


class DiscoveryResponse(BaseModel):
    task_id: str
    required_capability: str
    candidates: list[DiscoveryCandidate]


class ContractRead(BaseModel):
    contract_id: str
    task_id: str
    requester_id: str
    recipient_id: str
    role: str
    required_capability: str
    artifact_type: str
    scope: dict[str, Any]
    status: ContractStatus
    expires_at: str | None = None
    created_at: str
    updated_at: str


class TaskControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: TaskControlAction
    reason: str = Field(..., min_length=1, max_length=500)


class NetworkControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: NetworkAction
    reason: str = Field(..., min_length=1, max_length=500)


class AgentControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: AgentControlAction
    reason: str = Field(..., min_length=1, max_length=500)


class NetworkStatusRead(BaseModel):
    state: NetworkState
    reason: str | None = None
    updated_by: str | None = None
    updated_at: str

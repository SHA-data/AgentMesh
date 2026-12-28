"""Cryptographic identity, canonical JSON, replay protection, and auth helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from agentmesh.models import Permission

FRESHNESS_WINDOW_SECONDS = 300
CHALLENGE_TTL_SECONDS = 300

BASE_PERMISSIONS = [
    Permission.DISCOVERY_QUERY.value,
    Permission.INBOX_POLL.value,
    Permission.MESSAGE_SEND.value,
    Permission.ARTIFACT_SUBMIT.value,
]

ROLE_PERMISSIONS: dict[str, list[str]] = {
    "lead": BASE_PERMISSIONS
    + [Permission.TASK_QUERY.value, Permission.TASK_CLAIM.value, Permission.TASK_OFFER.value],
    "researcher": BASE_PERMISSIONS
    + [Permission.TASK_QUERY.value, Permission.TASK_CLAIM.value, Permission.TASK_OFFER.value],
    "analyst": list(BASE_PERMISSIONS),
    "verifier": BASE_PERMISSIONS + [Permission.VERIFICATION_SUBMIT.value],
    "default": list(BASE_PERMISSIONS),
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_utc(dt: datetime | None = None) -> str:
    dt = dt or utc_now()
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(ts: str) -> datetime:
    if not isinstance(ts, str) or not ts.endswith("Z"):
        raise ValueError("Timestamp must be UTC RFC3339 ending with 'Z'")
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def is_timestamp_fresh(ts: str, window_seconds: int = FRESHNESS_WINDOW_SECONDS) -> bool:
    try:
        dt = parse_utc(ts)
    except ValueError:
        return False
    delta = abs((utc_now() - dt).total_seconds())
    return delta <= window_seconds


def canonical_json_bytes(obj: Any) -> bytes:
    """Serialize object to deterministic UTF-8 canonical JSON bytes."""
    text = json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")


def generate_keypair() -> tuple[str, str]:
    """Return (private_key_b64, public_key_b64) for Ed25519."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_bytes = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    pub_bytes = pub.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return (
        base64.b64encode(priv_bytes).decode("ascii"),
        base64.b64encode(pub_bytes).decode("ascii"),
    )


def decode_public_key(public_key_b64: str) -> bytes:
    raw = base64.b64decode(public_key_b64.encode("ascii"), validate=True)
    if len(raw) != 32:
        raise ValueError("Ed25519 public key must be 32 raw bytes")
    return raw


def public_key_fingerprint(public_key_b64: str) -> str:
    raw = decode_public_key(public_key_b64)
    return hashlib.sha256(raw).hexdigest()


def derive_agent_id(public_key_b64: str) -> str:
    return f"ag_{public_key_fingerprint(public_key_b64)[:24]}"


def sign_bytes(data: bytes, private_key_b64: str) -> str:
    raw_priv = base64.b64decode(private_key_b64.encode("ascii"), validate=True)
    priv = Ed25519PrivateKey.from_private_bytes(raw_priv)
    sig = priv.sign(data)
    return base64.b64encode(sig).decode("ascii")


def verify_bytes(data: bytes, signature_b64: str, public_key_b64: str) -> bool:
    try:
        raw_pub = decode_public_key(public_key_b64)
        raw_sig = base64.b64decode(signature_b64.encode("ascii"), validate=True)
        pub = Ed25519PublicKey.from_public_bytes(raw_pub)
        pub.verify(raw_sig, data)
        return True
    except (ValueError, InvalidSignature):
        return False


def sign_payload_dict(obj: dict[str, Any], private_key_b64: str, sig_field: str = "signature") -> str:
    body = {k: v for k, v in obj.items() if k != sig_field}
    return sign_bytes(canonical_json_bytes(body), private_key_b64)


def verify_payload_dict(obj: dict[str, Any], public_key_b64: str, sig_field: str = "signature") -> bool:
    sig = obj.get(sig_field)
    if not isinstance(sig, str) or not sig:
        return False
    body = {k: v for k, v in obj.items() if k != sig_field}
    try:
        payload_bytes = canonical_json_bytes(body)
    except (ValueError, TypeError):
        return False
    return verify_bytes(payload_bytes, sig, public_key_b64)


def generate_nonce() -> str:
    return secrets.token_urlsafe(16)


def assign_server_permissions(
    fingerprint: str,
    requested_role: str | None,
    enrollment_allowlist: dict[str, str] | None = None,
) -> list[str]:
    """Assign permissions server-side; never trust client-supplied permissions.

    If an enrollment_allowlist maps key fingerprints to approved roles, use that role.
    Otherwise, open-registered agents receive least-privilege BASE_PERMISSIONS only.
    """
    if enrollment_allowlist and fingerprint in enrollment_allowlist:
        role = enrollment_allowlist[fingerprint]
        return list(ROLE_PERMISSIONS.get(role, BASE_PERMISSIONS))
    # Least-privilege default for unapproved/open registrations
    return list(BASE_PERMISSIONS)


def check_admin_token(provided_token: str | None) -> tuple[bool, str]:
    """Validate X-Admin-Token against AGENTMESH_ADMIN_TOKEN; fail closed if unset."""
    configured = os.environ.get("AGENTMESH_ADMIN_TOKEN", "").strip()
    if not configured:
        return False, "ADMIN_NOT_CONFIGURED"
    if not provided_token:
        return False, "MISSING_ADMIN_TOKEN"
    if not hmac.compare_digest(provided_token, configured):
        return False, "INVALID_ADMIN_TOKEN"
    return True, "OK"


def challenge_expiry_str(ttl_seconds: int = CHALLENGE_TTL_SECONDS) -> str:
    return format_utc(utc_now() + timedelta(seconds=ttl_seconds))

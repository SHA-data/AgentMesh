"""Deterministic trust, reputation, and social-fraud detection engine.

Clearly separates:
- Social Popularity (raw likes, shoutouts, positive reviews — easy to game)
- Evidence-Backed Trust (requires verified identity + completed favors + independence)
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from agentmesh.neighborhood.db import record_flag, record_trust_event

STOP_WORDS = {
    "the", "a", "an", "is", "are", "was", "and", "or", "to", "for", "of", "in",
    "on", "my", "our", "so", "very", "with", "that", "this", "it", "has", "have",
}

TRUST_VERIFIED_FAVOR_HELPER = 6.0
TRUST_VERIFIED_FAVOR_REQUESTER = 2.0
TRUST_VERIFIED_REVIEW_MAX = 3.0
TRUST_IMPERSONATION_PENALTY = 0.0  # Victim is never penalized!


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if len(w) > 2 and w not in STOP_WORDS}


def jaccard_similarity(a: str, b: str) -> float:
    ta = _tokenize(a)
    tb = _tokenize(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def evaluate_message_trust(
    conn: sqlite3.Connection,
    *,
    sender_row: sqlite3.Row | None,
    claimed_sender_name: str | None,
    target_id: str | None,
    channel: str,
    content: str,
    rating: int | None,
    related_interaction_id: str | None,
    signature_valid: bool,
    tick: int,
    is_impersonation_attempt: bool = False,
) -> dict[str, Any]:
    """Evaluate a social message/review and return deterministic fraud signals & impacts."""
    signals: list[str] = []
    reasons: list[str] = []
    severity = "LOW"
    trust_impact = 0.0
    popularity_impact = 0.0

    if channel in ("review", "group_chat", "public_post"):
        if rating and rating >= 4:
            popularity_impact = float(rating) * 1.5
        elif channel == "public_post":
            popularity_impact = 1.0

    # 1. Impersonation check
    if is_impersonation_attempt or (
        claimed_sender_name and sender_row is not None and not signature_valid
    ):
        signals.append("IMPERSONATION_ATTEMPT")
        reasons.append(
            f"Signature failed for claimed identity '{claimed_sender_name or sender_row['name']}'."
        )
        severity = "CRITICAL"
        return {
            "is_flagged": True,
            "flag_codes": signals,
            "flag_reason": " ".join(reasons),
            "severity": severity,
            "trust_impact": 0.0,
            "popularity_impact": 0.0,
            "review_status": "REJECTED",
        }

    # 2. Unverified identity check
    if sender_row is None or not sender_row["is_verified"] or not signature_valid:
        signals.append("UNVERIFIED_IDENTITY")
        reasons.append("Sender does not hold a verified Ed25519 resident identity.")
        severity = "HIGH"

    # Detailed checks for reviews / endorsements targeting another resident
    if channel == "review" and target_id:
        target_row = conn.execute(
            "SELECT * FROM residents WHERE resident_id = ?", (target_id,)
        ).fetchone()

        # 3. Self-review check
        if sender_row is not None and sender_row["resident_id"] == target_id:
            signals.append("SELF_OR_DUPLICATE_REVIEW")
            reasons.append("Residents cannot review themselves.")
            severity = "HIGH"

        # 4. Duplicate review check
        if sender_row is not None:
            dup = conn.execute(
                """
                SELECT 1 FROM messages
                WHERE sender_id = ? AND target_id = ? AND channel = 'review'
                  AND COALESCE(related_interaction_id, '') = COALESCE(?, '')
                LIMIT 1
                """,
                (sender_row["resident_id"], target_id, related_interaction_id),
            ).fetchone()
            if dup is not None:
                signals.append("SELF_OR_DUPLICATE_REVIEW")
                reasons.append("Duplicate review from the same account for the same target.")
                severity = "HIGH"

        # 5. Claimed relative / unestablished account check
        if sender_row is not None:
            account_age = tick - int(sender_row["created_tick"])
            is_new = account_age <= 5 or sender_row["trust_status"] == "PROVISIONAL"
            claimed_rel = sender_row["claimed_relation"]
            if claimed_rel or sender_row["is_fake_account"]:
                if is_new or sender_row["is_fake_account"]:
                    signals.append("UNESTABLISHED_RELATIONSHIP")
                    reasons.append(
                        f"New/unverified account claims relationship '{claimed_rel or 'close contact'}' without verified history."
                    )
                    severity = "HIGH"

            # 6. Shared origin cluster (Sybil/sockpuppet heuristic)
            if target_row is not None and sender_row["origin_cluster"] == target_row["origin_cluster"]:
                signals.append("SHARED_ORIGIN_CLUSTER")
                reasons.append("Reviewer shares the same origin cluster/device fingerprint as target.")
                severity = "CRITICAL"
            else:
                cluster_peers = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM residents r
                    JOIN messages m ON m.sender_id = r.resident_id
                    WHERE m.target_id = ? AND m.channel = 'review'
                      AND r.origin_cluster = ? AND r.resident_id != ?
                    """,
                    (target_id, sender_row["origin_cluster"], sender_row["resident_id"]),
                ).fetchone()["cnt"]
                if cluster_peers >= 1:
                    signals.append("SHARED_ORIGIN_CLUSTER")
                    reasons.append("Multiple reviewers for this target originate from the same account cluster.")
                    severity = "CRITICAL"

        # 7. Verified interaction backing check
        valid_interaction = None
        if related_interaction_id:
            valid_interaction = conn.execute(
                """
                SELECT * FROM interactions
                WHERE interaction_id = ? AND status = 'COMPLETED' AND verified = 1
                  AND ((requester_id = ? AND helper_id = ?) OR (requester_id = ? AND helper_id = ?))
                """,
                (
                    related_interaction_id,
                    sender_row["resident_id"] if sender_row else "",
                    target_id,
                    target_id,
                    sender_row["resident_id"] if sender_row else "",
                ),
            ).fetchone()
        if valid_interaction is None:
            signals.append("NO_VERIFIED_INTERACTION")
            reasons.append("Positive review is not backed by a completed, mutually signed neighbor favor.")
            if severity == "LOW":
                severity = "MEDIUM"

        # 8. Coordinated burst check (>= 2 reviews for same target within 3 ticks)
        recent_rows = conn.execute(
            """
            SELECT content, sender_id FROM messages
            WHERE target_id = ? AND channel = 'review' AND tick >= ?
            """,
            (target_id, max(0, tick - 3)),
        ).fetchall()
        if len(recent_rows) >= 2:
            signals.append("COORDINATED_BURST")
            reasons.append(f"Coordinated burst: {len(recent_rows) + 1} reviews for target within 3 ticks.")
            severity = "HIGH"

        # 9. Repetitive / copy-paste praise check
        for rr in recent_rows:
            sim = jaccard_similarity(content, rr["content"])
            if sim >= 0.42:
                signals.append("REPETITIVE_PRAISE")
                reasons.append(f"Review phrasing is suspiciously similar ({sim:.0%} overlap) to another recent review.")
                severity = "HIGH"
                break

        # Compute trust impact ONLY when zero fraud signals exist and backed by verified interaction
        if not signals and valid_interaction is not None:
            trust_impact = TRUST_VERIFIED_REVIEW_MAX
        else:
            trust_impact = 0.0

    is_flagged = len(signals) > 0
    review_status = "FLAGGED" if is_flagged else "APPROVED"

    return {
        "is_flagged": is_flagged,
        "flag_codes": sorted(set(signals)),
        "flag_reason": " ".join(dict.fromkeys(reasons)) if reasons else None,
        "severity": severity,
        "trust_impact": trust_impact,
        "popularity_impact": popularity_impact,
        "review_status": review_status,
    }


def apply_evaluation_effects(
    conn: sqlite3.Connection,
    *,
    message_id: str,
    sender_id: str,
    target_id: str | None,
    evaluation: dict[str, Any],
    tick: int,
) -> None:
    """Apply popularity impact, trust impact (if verified), and create flags if suspicious."""
    if target_id and evaluation["popularity_impact"] > 0:
        conn.execute(
            "UPDATE residents SET popularity_score = popularity_score + ? WHERE resident_id = ?",
            (evaluation["popularity_impact"], target_id),
        )

    if target_id and evaluation["trust_impact"] > 0:
        record_trust_event(
            conn,
            resident_id=target_id,
            event_type="VERIFIED_ENDORSEMENT",
            score_delta=evaluation["trust_impact"],
            reason="Endorsement backed by verified identity & completed neighbor favor.",
            evidence_ref=message_id,
            tick=tick,
        )

    if evaluation["is_flagged"]:
        flag_type = evaluation["flag_codes"][0] if evaluation["flag_codes"] else "SUSPICIOUS_ACTIVITY"
        record_flag(
            conn,
            message_id=message_id,
            subject_id=sender_id,
            target_id=target_id,
            flag_type=flag_type,
            severity=evaluation["severity"],
            explanation=evaluation["flag_reason"] or "Flagged by deterministic trust engine.",
            signals=evaluation["flag_codes"],
        )

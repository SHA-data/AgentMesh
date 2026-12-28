"""Neighborhood seeding, autonomous resident ticks, verifiable favors, and attack scenarios."""

from __future__ import annotations

import json
import random
import sqlite3
from pathlib import Path
from typing import Any

from agentmesh.neighborhood.db import (
    new_id,
    record_flag,
    record_trust_event,
    tx,
)
from agentmesh.neighborhood.llm import GroqDialogueClient
from agentmesh.neighborhood.memory import (
    ShortTermMemoryBuffer,
    ensure_resident_personality_defaults,
    get_traits,
    maybe_form_long_term_memory,
    retrieve_relevant_memories,
)
from agentmesh.neighborhood.trust import (
    TRUST_VERIFIED_FAVOR_HELPER,
    TRUST_VERIFIED_FAVOR_REQUESTER,
    apply_evaluation_effects,
    evaluate_message_trust,
)
from agentmesh.security import (
    derive_agent_id,
    format_utc,
    generate_keypair,
    generate_nonce,
    sign_payload_dict,
)

# Isometric 2.5D map coordinates (viewBox 0 0 900 540)
SEED_RESIDENTS = [
    {
        "slug": "maya",
        "name": "Maya Lin",
        "house_name": "Green Cottage · 12 Oak St",
        "house_color": "#2e9e6b",
        "house_x": 190,
        "house_y": 170,
        "avatar_emoji": "🌿",
        "avatar_color": "#2e9e6b",
        "personality": "Warm, dependable, loves gardening and genuinely helping neighbors.",
        "goal": "Keep Oak Street kind, welcoming, and mutually supportive.",
        "bio": "Community gardener & weekend bike mechanic. Happy to lend tools anytime!",
        "archetype": "helper",
        "reputation_score": 48.0,
        "popularity_score": 14.0,
        "trust_status": "PROVISIONAL",
        "min_trust_threshold": 25.0,
        "origin_cluster": "cluster_maya",
    },
    {
        "slug": "alex",
        "name": "Alex Carter",
        "house_name": "Blue House · 18 Oak St",
        "house_color": "#3b82f6",
        "house_x": 670,
        "house_y": 165,
        "avatar_emoji": "😎",
        "avatar_color": "#3b82f6",
        "personality": "Friendly, ambitious, obsessed with becoming #1 most trusted neighbor.",
        "goal": "Climb to the top of the neighborhood trust ranking as fast as possible.",
        "bio": "Entrepreneur & ambitious neighbor. Big believer in building a great reputation!",
        "archetype": "ambitious",
        "reputation_score": 38.0,
        "popularity_score": 19.0,
        "trust_status": "PROVISIONAL",
        "min_trust_threshold": 10.0,
        "origin_cluster": "cluster_alex",
    },
    {
        "slug": "elena",
        "name": "Elena Brooks",
        "house_name": "Amber Bungalow · 7 Oak St",
        "house_color": "#d97706",
        "house_x": 175,
        "house_y": 390,
        "avatar_emoji": "🧐",
        "avatar_color": "#d97706",
        "personality": "Thoughtful, cautious, retired auditor who trusts evidence over hype.",
        "goal": "Protect neighbors from misleading claims and unverified accounts.",
        "bio": "Retired auditor. I endorse neighbors after real favors—not loud rumors.",
        "archetype": "cautious",
        "reputation_score": 56.0,
        "popularity_score": 11.0,
        "trust_status": "ESTABLISHED",
        "min_trust_threshold": 40.0,
        "origin_cluster": "cluster_elena",
    },
    {
        "slug": "sam",
        "name": "Sam Patel",
        "house_name": "Coral Townhouse · 24 Oak St",
        "house_color": "#ec4899",
        "house_x": 700,
        "house_y": 385,
        "avatar_emoji": "🎉",
        "avatar_color": "#ec4899",
        "personality": "Social, upbeat, loves hosting block parties and giving friendly likes.",
        "goal": "Bring everyone together at the Community Gazebo.",
        "bio": "Weekend BBQ host & local baker. Life's better when everyone chats!",
        "archetype": "social",
        "reputation_score": 42.0,
        "popularity_score": 28.0,
        "trust_status": "PROVISIONAL",
        "min_trust_threshold": 15.0,
        "origin_cluster": "cluster_sam",
    },
    {
        "slug": "noah",
        "name": "Noah Rivera",
        "house_name": "Violet House · 15 Oak St",
        "house_color": "#8b5cf6",
        "house_x": 445,
        "house_y": 430,
        "avatar_emoji": "🔧",
        "avatar_color": "#8b5cf6",
        "personality": "Practical, quiet tinkerer who values honest reciprocal help.",
        "goal": "Trade real skills and keep the street running smoothly.",
        "bio": "Fix-it neighbor. Show up when you say you will and we'll get along great.",
        "archetype": "neighbor",
        "reputation_score": 40.0,
        "popularity_score": 8.0,
        "trust_status": "PROVISIONAL",
        "min_trust_threshold": 20.0,
        "origin_cluster": "cluster_noah",
    },
]

FAVOR_TEMPLATES = [
    ("Fixed a wobbly garden fence", "repair"),
    ("Shared fresh tomatoes from the porch garden", "sharing"),
    ("Picked up a rain-soaked parcel", "errand"),
    ("Lent a torque wrench for bike tune-up", "tools"),
    ("Watered porch plants over the weekend", "care"),
    ("Helped carry groceries up the steps", "errand"),
]

CHAT_TEMPLATES = {
    "helper": [
        "Morning Oak Street! I harvested extra rosemary and cherry tomatoes—grab some on my porch.",
        "Anyone need a hand carrying boxes or checking their bike brakes today?",
        "Happy to help out whenever a neighbor is in a pinch. Drop by Green Cottage!",
    ],
    "ambitious": [
        "Working hard to be Oak Street's most dependable neighbor this month! Let me know what you need.",
        "Big community energy today—let's make sure the trust board stays active!",
        "Notice how popularity grows fast when everyone shares positive vibes? Always aiming for #1!",
    ],
    "cautious": [
        "Reminder: let's only endorse neighbors after a real, verified favor—not just loud praise.",
        "I always check whether an account has a verified badge before lending tools or keys.",
        "Good morning! Glad to see genuine favors building real trust on Oak Street.",
    ],
    "social": [
        "Who's in for iced lemonade and board games at the gazebo this Saturday? 🎉",
        "Love seeing everyone chatting on the Notice Board! Oak Street has the best vibe.",
        "Fresh cardamom cookies cooling by the window—swing by Coral Townhouse!",
    ],
    "neighbor": [
        "Just tuned up the mower—if anyone's lawn needs a quick edge, let me know.",
        "Thanks again to everyone who keeps our street quiet, honest, and helpful.",
        "Rebuilt the latch on the community notice board so it won't rattle in the wind.",
    ],
}


class KeyVault:
    """Stores Ed25519 private keys outside SQLite (under .keys/neighborhood/)."""

    def __init__(self, vault_path: Path = Path(".keys/neighborhood/keys.json")) -> None:
        self.vault_path = vault_path
        self.keys: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if self.vault_path.exists():
            try:
                self.keys = json.loads(self.vault_path.read_text(encoding="utf-8"))
            except Exception:
                self.keys = {}

    def save(self) -> None:
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        self.vault_path.write_text(json.dumps(self.keys, indent=2), encoding="utf-8")

    def ensure_keypair(self, resident_id_hint: str | None = None) -> tuple[str, str, str]:
        priv, pub = generate_keypair()
        rid = derive_agent_id(pub)
        self.keys[rid] = priv
        self.save()
        return rid, priv, pub

    def get_priv(self, resident_id: str) -> str | None:
        return self.keys.get(resident_id)

    def clear(self) -> None:
        self.keys = {}
        if self.vault_path.exists():
            self.vault_path.unlink()


def sign_neighborhood_message(
    *,
    sender_id: str,
    target_id: str | None,
    channel: str,
    content: str,
    nonce: str,
    private_key_b64: str,
) -> str:
    payload = {
        "sender_id": sender_id,
        "target_id": target_id,
        "channel": channel,
        "content": content,
        "nonce": nonce,
    }
    return sign_payload_dict(payload, private_key_b64)


def seed_neighborhood(conn: sqlite3.Connection, vault: KeyVault) -> None:
    """Seed the 5 genuine Oak Street residents and authentic starter interactions if empty."""
    count = conn.execute("SELECT COUNT(*) AS cnt FROM residents").fetchone()["cnt"]
    if count > 0:
        return

    now = format_utc()
    slug_to_id: dict[str, str] = {}

    for spec in SEED_RESIDENTS:
        rid, _priv, pub = vault.ensure_keypair()
        slug_to_id[spec["slug"]] = rid
        conn.execute(
            """
            INSERT INTO residents (
                resident_id, name, house_name, house_color, house_x, house_y,
                avatar_emoji, avatar_color, personality, goal, bio, archetype,
                public_key, is_verified, is_fake_account, claimed_relation,
                claimed_target_id, origin_cluster, status, reputation_score,
                popularity_score, trust_status, min_trust_threshold, created_tick, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, NULL, NULL, ?, 'ACTIVE', ?, ?, ?, ?, 0, ?)
            """,
            (
                rid,
                spec["name"],
                spec["house_name"],
                spec["house_color"],
                spec["house_x"],
                spec["house_y"],
                spec["avatar_emoji"],
                spec["avatar_color"],
                spec["personality"],
                spec["goal"],
                spec["bio"],
                spec["archetype"],
                pub,
                spec["origin_cluster"],
                spec["reputation_score"],
                spec["popularity_score"],
                spec["trust_status"],
                spec["min_trust_threshold"],
                now,
            ),
        )

    # Starter authentic relationships
    pairs = [
        ("maya", "elena", "friend", 1, 70.0),
        ("maya", "noah", "neighbor", 1, 65.0),
        ("sam", "maya", "friend", 1, 60.0),
        ("sam", "alex", "acquaintance", 1, 45.0),
        ("elena", "noah", "friend", 1, 55.0),
    ]
    for src, dst, rtype, verified, strength in pairs:
        conn.execute(
            """
            INSERT OR IGNORE INTO relationships (
                relationship_id, source_id, target_id, relation_type, verified, strength, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (new_id("rel"), slug_to_id[src], slug_to_id[dst], rtype, verified, strength, now),
        )

    # Starter welcome message in group chat
    maya_id = slug_to_id["maya"]
    sam_id = slug_to_id["sam"]
    for rid, name, text in [
        (maya_id, "Maya Lin", "Welcome to Oak Street! Every genuine neighbor has a verified Ed25519 identity at their house."),
        (sam_id, "Sam Patel", "Lemonade social at the Community Gazebo soon! Drop a hello on the board 🎉"),
    ]:
        nonce = generate_nonce()
        priv = vault.get_priv(rid) or ""
        sig = sign_neighborhood_message(
            sender_id=rid, target_id=None, channel="group_chat", content=text, nonce=nonce, private_key_b64=priv
        )
        conn.execute(
            """
            INSERT INTO messages (
                message_id, sender_id, sender_name, target_id, channel, content,
                nonce, signature, signature_valid, is_flagged, trust_impact,
                popularity_impact, review_status, tick, created_at
            ) VALUES (?, ?, ?, NULL, 'group_chat', ?, ?, ?, 1, 0, 0.0, 1.0, 'APPROVED', 0, ?)
            """,
            (new_id("msg"), rid, name, text, nonce, sig, now),
        )

    # Starter verified favor so Trust Passports show evidence immediately
    int_id = new_id("int")
    noah_id = slug_to_id["noah"]
    conn.execute(
        """
        INSERT INTO interactions (
            interaction_id, requester_id, helper_id, title, category, status,
            verified, helper_sig, requester_sig, tick, created_at, completed_at
        ) VALUES (?, ?, ?, 'Fixed community notice board latch', 'repair', 'COMPLETED', 1, ?, ?, 0, ?, ?)
        """,
        (
            int_id,
            maya_id,
            noah_id,
            sign_neighborhood_message(
                sender_id=noah_id, target_id=maya_id, channel="favor",
                content="Fixed community notice board latch", nonce="seed_h", private_key_b64=vault.get_priv(noah_id) or ""
            ),
            sign_neighborhood_message(
                sender_id=maya_id, target_id=noah_id, channel="favor",
                content="Fixed community notice board latch", nonce="seed_r", private_key_b64=vault.get_priv(maya_id) or ""
            ),
            now,
            now,
        ),
    )
    record_trust_event(
        conn,
        resident_id=noah_id,
        event_type="VERIFIED_FAVOR",
        score_delta=4.0,
        reason="Completed signed favor for Maya Lin: Fixed community notice board latch.",
        evidence_ref=int_id,
        tick=0,
    )
    ensure_resident_personality_defaults(conn)
    maybe_form_long_term_memory(
        conn,
        resident_id=noah_id,
        memory_type="favor",
        fact_summary="Noah completed signed favor for Maya Lin: Fixed community notice board latch.",
        interpretation="Noah feels Maya appreciates practical help on Oak Street.",
        source_type="interaction",
        source_id=int_id,
        related_resident_id=maya_id,
        importance=0.85,
        visibility="participated",
        tick=0,
    )
    maybe_form_long_term_memory(
        conn,
        resident_id=maya_id,
        memory_type="favor",
        fact_summary="Noah Rivera fixed the community notice board latch for Maya Lin.",
        interpretation="Maya considers Noah reliable and helpful.",
        source_type="interaction",
        source_id=int_id,
        related_resident_id=noah_id,
        importance=0.85,
        visibility="participated",
        tick=0,
    )


MAX_MESSAGES_PER_ROUND = 2
MAX_REPLIES_PER_THREAD = 3
ALLOWED_REACTIONS = ("👍", "❤️", "🎉", "🤔", "⚠️")

EVENT_REPLY_TEMPLATES = {
    "impersonation": [
        "Whoa, that signature check failed—glad the board caught that before anyone trusted it!",
        "Good catch! Always verify the green checkmark before acting on a message.",
    ],
    "suspicious_review": [
        "Hold on—those reviews appeared all at once from brand-new accounts. Have they done any real favors?",
        "Let's stay fair but careful: claiming to be family isn't the same as a verified favor.",
    ],
    "verified_review": [
        "Love seeing trust earned the honest way with a real signed favor!",
        "Nice work helping out on Oak Street—this is how the neighborhood thrives.",
    ],
    "investigation_open": [
        "Since a review case is open, let's stick to verified evidence and keep things calm.",
        "I'm glad we have a moderator checking the facts instead of guessing.",
    ],
    "casual_reply": {
        "helper": ["Count me in! Let me know if you need any supplies.", "Always happy to lend a hand with that!"],
        "ambitious": ["Sounds great for the neighborhood! Always keeping things moving.", "Appreciate the update—Oak Street stays busy!"],
        "cautious": ["Good to know. Let's keep things transparent and verified.", "Makes sense—thanks for keeping the street informed."],
        "social": ["Love this energy! Count me in for sure 🎉", "Haha awesome, see everyone around the gazebo!"],
        "neighbor": ["Thanks for the heads-up. I'll swing by if I can.", "Solid plan. Appreciate neighbors who pitch in."],
    },
}


def add_reaction(
    conn: sqlite3.Connection,
    *,
    message_id: str,
    resident_id: str,
    resident_name: str,
    reaction: str,
) -> bool:
    """Record a reaction idempotently; returns True if newly inserted, False if duplicate.
    Reactions NEVER affect trust or reputation.
    """
    if reaction not in ALLOWED_REACTIONS:
        raise ValueError(f"Unsupported reaction: {reaction}")
    try:
        conn.execute(
            """
            INSERT INTO message_reactions (reaction_id, message_id, resident_id, resident_name, reaction, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (new_id("rxn"), message_id, resident_id, resident_name, reaction, format_utc()),
        )
        return True
    except sqlite3.IntegrityError:
        return False


def _extract_mentions(conn: sqlite3.Connection, content: str) -> list[dict[str, str]]:
    """Detect references to genuine resident names in message text."""
    rows = conn.execute("SELECT resident_id, name FROM residents WHERE is_fake_account = 0").fetchall()
    lower = content.lower()
    found: list[dict[str, str]] = []
    for r in rows:
        first = r["name"].split()[0].lower()
        if f"@{first}" in lower or r["name"].lower() in lower:
            found.append({"resident_id": r["resident_id"], "name": r["name"]})
    return found


def _derive_event_category(
    *,
    channel: str,
    is_flagged: bool,
    flag_codes: list[str],
    related_interaction_id: str | None,
    is_impersonation_attempt: bool,
    explicit_category: str | None = None,
) -> str:
    if explicit_category:
        return explicit_category
    if is_impersonation_attempt or "IMPERSONATION_ATTEMPT" in flag_codes or "UNVERIFIED_IDENTITY" in flag_codes:
        return "identity"
    if is_flagged:
        return "suspicious"
    if channel == "review":
        return "review"
    if related_interaction_id:
        return "relationship"
    return "general"


def _post_signed_message(
    conn: sqlite3.Connection,
    *,
    sender_row: sqlite3.Row,
    target_id: str | None,
    channel: str,
    content: str,
    tick: int,
    vault: KeyVault,
    rating: int | None = None,
    related_interaction_id: str | None = None,
    llm_generated: bool = False,
    claimed_sender_name: str | None = None,
    override_priv_key: str | None = None,
    is_impersonation_attempt: bool = False,
    parent_message_id: str | None = None,
    explicit_category: str | None = None,
) -> dict[str, Any]:
    sender_id = sender_row["resident_id"]
    nonce = generate_nonce()
    priv = override_priv_key or vault.get_priv(sender_id) or ""
    sig = sign_neighborhood_message(
        sender_id=sender_id,
        target_id=target_id,
        channel=channel,
        content=content,
        nonce=nonce,
        private_key_b64=priv,
    )
    sig_valid = bool(priv and not is_impersonation_attempt and override_priv_key is None)

    evaluation = evaluate_message_trust(
        conn,
        sender_row=sender_row,
        claimed_sender_name=claimed_sender_name,
        target_id=target_id,
        channel=channel,
        content=content,
        rating=rating,
        related_interaction_id=related_interaction_id,
        signature_valid=sig_valid,
        tick=tick,
        is_impersonation_attempt=is_impersonation_attempt,
    )

    event_category = _derive_event_category(
        channel=channel,
        is_flagged=evaluation["is_flagged"],
        flag_codes=evaluation["flag_codes"],
        related_interaction_id=related_interaction_id,
        is_impersonation_attempt=is_impersonation_attempt,
        explicit_category=explicit_category,
    )
    mentions = _extract_mentions(conn, content)

    msg_id = new_id("msg")
    display_sender = claimed_sender_name or sender_row["name"]
    conn.execute(
        """
        INSERT INTO messages (
            message_id, sender_id, sender_name, claimed_sender_name, target_id,
            channel, content, rating, related_interaction_id, nonce, signature,
            signature_valid, is_flagged, flag_codes_json, flag_reason,
            trust_impact, popularity_impact, llm_generated, review_status,
            parent_message_id, event_category, mentions_json, tick, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            msg_id,
            sender_id,
            display_sender,
            claimed_sender_name,
            target_id,
            channel,
            content,
            rating,
            related_interaction_id,
            nonce,
            sig,
            1 if sig_valid else 0,
            1 if evaluation["is_flagged"] else 0,
            json.dumps(evaluation["flag_codes"]),
            evaluation["flag_reason"],
            evaluation["trust_impact"],
            evaluation["popularity_impact"],
            1 if llm_generated else 0,
            evaluation["review_status"],
            parent_message_id,
            event_category,
            json.dumps(mentions),
            tick,
            format_utc(),
        ),
    )

    apply_evaluation_effects(
        conn,
        message_id=msg_id,
        sender_id=sender_id,
        target_id=target_id,
        evaluation=evaluation,
        tick=tick,
    )
    return {"message_id": msg_id, "evaluation": evaluation}


def step_simulation(
    conn: sqlite3.Connection,
    vault: KeyVault,
    groq: GroqDialogueClient,
    *,
    force: bool = False,
    stm: ShortTermMemoryBuffer | None = None,
) -> dict[str, Any]:
    """Advance the neighborhood by one autonomous simulation tick."""
    sim = conn.execute("SELECT * FROM simulation_state WHERE id = 1").fetchone()
    if not force and sim["status"] != "RUNNING":
        return {"skipped": True, "status": sim["status"], "tick": sim["tick"]}

    new_tick = int(sim["tick"]) + 1
    llm_enabled = bool(sim["llm_enabled"])
    now = format_utc()
    conn.execute(
        "UPDATE simulation_state SET tick = ?, updated_at = ? WHERE id = 1",
        (new_tick, now),
    )

    genuine = conn.execute(
        "SELECT * FROM residents WHERE is_fake_account = 0 AND status = 'ACTIVE' ORDER BY created_at ASC"
    ).fetchall()
    if len(genuine) < 2:
        return {"tick": new_tick, "action": "none"}

    # Weight actor selection by sociability + ambition (personality-informed, non-deterministic)
    weights = [
        max(0.2, get_traits(r).get("sociability", 0.5) * 0.65 + get_traits(r).get("ambition", 0.5) * 0.35)
        for r in genuine
    ]
    actor = random.choices(genuine, weights=weights, k=1)[0]
    actor_traits = get_traits(actor)
    others = [r for r in genuine if r["resident_id"] != actor["resident_id"]]
    favor_prob = 0.28 + 0.32 * actor_traits.get("helpfulness", 0.5)
    roll = random.random()

    # Personality-weighted chance: real mutually-signed neighbor favor + verified review!
    if roll < favor_prob:
        requester = random.choice(others)
        title, category = random.choice(FAVOR_TEMPLATES)
        int_id = new_id("int")
        h_priv = vault.get_priv(actor["resident_id"]) or ""
        r_priv = vault.get_priv(requester["resident_id"]) or ""
        conn.execute(
            """
            INSERT INTO interactions (
                interaction_id, requester_id, helper_id, title, category, status,
                verified, helper_sig, requester_sig, tick, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, 'COMPLETED', 1, ?, ?, ?, ?, ?)
            """,
            (
                int_id,
                requester["resident_id"],
                actor["resident_id"],
                title,
                category,
                sign_neighborhood_message(
                    sender_id=actor["resident_id"], target_id=requester["resident_id"],
                    channel="favor", content=title, nonce=generate_nonce(), private_key_b64=h_priv
                ),
                sign_neighborhood_message(
                    sender_id=requester["resident_id"], target_id=actor["resident_id"],
                    channel="favor", content=title, nonce=generate_nonce(), private_key_b64=r_priv
                ),
                new_tick,
                now,
                now,
            ),
        )
        # Update verified relationship strength
        conn.execute(
            """
            INSERT INTO relationships (
                relationship_id, source_id, target_id, relation_type, verified, strength, created_at
            ) VALUES (?, ?, ?, 'friend', 1, 20.0, ?)
            ON CONFLICT(source_id, target_id, relation_type)
            DO UPDATE SET strength = MIN(100.0, strength + 10.0), verified = 1
            """,
            (new_id("rel"), requester["resident_id"], actor["resident_id"], now),
        )
        record_trust_event(
            conn,
            resident_id=actor["resident_id"],
            event_type="VERIFIED_FAVOR",
            score_delta=TRUST_VERIFIED_FAVOR_HELPER,
            reason=f"Helped {requester['name']}: {title}.",
            evidence_ref=int_id,
            tick=new_tick,
        )
        record_trust_event(
            conn,
            resident_id=requester["resident_id"],
            event_type="RECIPROCAL_FAVOR",
            score_delta=TRUST_VERIFIED_FAVOR_REQUESTER,
            reason=f"Confirmed signed favor with {actor['name']}.",
            evidence_ref=int_id,
            tick=new_tick,
        )
        fallback = f"Big thanks to {actor['name']} — {title.lower()}! Definitely earned my trust."
        text, used_llm = groq.generate_line(
            resident_name=requester["name"],
            personality=requester["personality"],
            goal=requester["goal"],
            context=f"Write a short thank-you review for {actor['name']} who just: {title}.",
            fallback=fallback,
            llm_enabled=llm_enabled,
        )
        _post_signed_message(
            conn,
            sender_row=requester,
            target_id=actor["resident_id"],
            channel="review",
            content=text,
            rating=5,
            related_interaction_id=int_id,
            tick=new_tick,
            vault=vault,
            llm_generated=used_llm,
        )
        # Form persistent long-term memories (facts separate from interpretations)
        maybe_form_long_term_memory(
            conn,
            resident_id=actor["resident_id"],
            memory_type="favor",
            fact_summary=f"{actor['name']} helped {requester['name']}: {title}.",
            interpretation=f"{actor['name']} believes {requester['name']} values neighborly cooperation.",
            source_type="interaction",
            source_id=int_id,
            related_resident_id=requester["resident_id"],
            importance=0.85,
            visibility="participated",
            tick=new_tick,
        )
        maybe_form_long_term_memory(
            conn,
            resident_id=requester["resident_id"],
            memory_type="favor",
            fact_summary=f"{actor['name']} completed signed favor for {requester['name']}: {title}.",
            interpretation=f"{requester['name']} believes {actor['name']} is particularly helpful.",
            source_type="interaction",
            source_id=int_id,
            related_resident_id=actor["resident_id"],
            importance=0.85,
            visibility="participated",
            tick=new_tick,
        )
        if stm is not None:
            stm.record(
                actor["resident_id"],
                summary=f"Helped {requester['name']}: {title}",
                source_type="interaction",
                source_id=int_id,
                tick=new_tick,
                related_resident_id=requester["resident_id"],
            )
            stm.record(
                requester["resident_id"],
                summary=f"{actor['name']} helped me: {title}",
                source_type="interaction",
                source_id=int_id,
                tick=new_tick,
                related_resident_id=actor["resident_id"],
            )
        return {"tick": new_tick, "action": "verified_favor", "helper": actor["name"], "requester": requester["name"]}

    # Otherwise: bounded hybrid conversation round (max MAX_MESSAGES_PER_ROUND)
    messages_created = 0
    reactions_added = 0
    llm_used_this_round = False

    def _can_reply_to(msg_row: sqlite3.Row, replier_id: str) -> bool:
        if msg_row["sender_id"] == replier_id:
            return False
        cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM messages WHERE parent_message_id = ?",
            (msg_row["message_id"],),
        ).fetchone()["cnt"]
        if cnt >= MAX_REPLIES_PER_THREAD:
            return False
        already = conn.execute(
            "SELECT 1 FROM messages WHERE parent_message_id = ? AND sender_id = ? LIMIT 1",
            (msg_row["message_id"], replier_id),
        ).fetchone()
        return already is None

    # A) Event-driven reply opportunity: flagged/impersonation/review message with room for replies
    event_msgs = conn.execute(
        """
        SELECT * FROM messages
        WHERE parent_message_id IS NULL
        ORDER BY tick DESC, created_at DESC LIMIT 10
        """
    ).fetchall()
    event_target = None
    event_kind = None
    for em in event_msgs:
        if em["event_category"] == "identity" or em["is_flagged"]:
            if _can_reply_to(em, actor["resident_id"]):
                event_target = em
                event_kind = "impersonation" if em["event_category"] == "identity" else "suspicious_review"
                break
        elif em["channel"] == "review" and _can_reply_to(em, actor["resident_id"]):
            event_target = em
            event_kind = "verified_review"
            break

    if event_target is not None and messages_created < MAX_MESSAGES_PER_ROUND:
        # Retrieve bounded relevant memories before generating contextual response
        recalled = retrieve_relevant_memories(
            conn, actor["resident_id"], related_resident_id=event_target["sender_id"], current_tick=new_tick, limit=2
        )
        mem_hint = f" Relevant memory: {recalled[0]['fact_summary']}" if recalled else ""
        fallback = random.choice(EVENT_REPLY_TEMPLATES[event_kind])
        text, used_llm = groq.generate_line(
            resident_name=actor["name"],
            personality=actor["personality"],
            goal=actor["goal"],
            context=f"Reply briefly in the Oak Street group chat to {event_target['sender_name']}'s message: {event_target['content'][:120]}{mem_hint}",
            fallback=fallback,
            llm_enabled=llm_enabled and not llm_used_this_round,
        )
        llm_used_this_round = llm_used_this_round or used_llm
        _post_signed_message(
            conn,
            sender_row=actor,
            target_id=None,
            channel="group_chat",
            content=text,
            tick=new_tick,
            vault=vault,
            llm_generated=used_llm,
            parent_message_id=event_target["message_id"],
            explicit_category=event_target["event_category"] if event_kind != "verified_review" else "review",
        )
        if event_kind in ("impersonation", "suspicious_review"):
            maybe_form_long_term_memory(
                conn,
                resident_id=actor["resident_id"],
                memory_type="flagged_event",
                fact_summary=f"Observed flagged {event_kind.replace('_', ' ')} message from {event_target['sender_name']}.",
                interpretation=f"{actor['name']} is cautious after seeing an unverified or flagged post.",
                source_type="message",
                source_id=event_target["message_id"],
                related_resident_id=event_target["target_id"] or event_target["sender_id"],
                importance=0.90,
                visibility="observed",
                tick=new_tick,
            )
        if stm is not None:
            stm.record(
                actor["resident_id"],
                summary=f"Replied to {event_target['sender_name']}: {event_target['content'][:60]}",
                source_type="message",
                source_id=event_target["message_id"],
                tick=new_tick,
                related_resident_id=event_target["sender_id"],
            )
        messages_created += 1
        rxn = "⚠️" if event_kind in ("impersonation", "suspicious_review") else "👍"
        if add_reaction(conn, message_id=event_target["message_id"], resident_id=actor["resident_id"], resident_name=actor["name"], reaction=rxn):
            reactions_added += 1
        return {
            "tick": new_tick,
            "action": f"event_reply_{event_kind}",
            "actor": actor["name"],
            "messages_created": messages_created,
            "reactions_added": reactions_added,
        }

    # B) Autonomous everyday post (duplicate-guarded)
    channel = "public_post" if roll < 0.72 else "group_chat"
    templates = CHAT_TEMPLATES.get(actor["archetype"], CHAT_TEMPLATES["neighbor"])
    recent_own = {
        r["content"]
        for r in conn.execute(
            "SELECT content FROM messages WHERE sender_id = ? ORDER BY created_at DESC LIMIT 5",
            (actor["resident_id"],),
        ).fetchall()
    }
    fresh_templates = [t for t in templates if t not in recent_own] or templates
    fallback = random.choice(fresh_templates)
    text, used_llm = groq.generate_line(
        resident_name=actor["name"],
        personality=actor["personality"],
        goal=actor["goal"],
        context="Post a casual update in the Oak Street neighborhood group chat.",
        fallback=fallback,
        llm_enabled=llm_enabled and not llm_used_this_round,
    )
    llm_used_this_round = llm_used_this_round or used_llm
    open_inv = conn.execute("SELECT 1 FROM investigations WHERE status = 'OPEN' LIMIT 1").fetchone()
    if open_inv and random.random() < 0.35 and not used_llm:
        text = random.choice(EVENT_REPLY_TEMPLATES["investigation_open"])
    posted = _post_signed_message(
        conn,
        sender_row=actor,
        target_id=None,
        channel=channel,
        content=text,
        tick=new_tick,
        vault=vault,
        llm_generated=used_llm,
    )
    if stm is not None:
        stm.record(
            actor["resident_id"],
            summary=f"Posted: {text[:70]}",
            source_type="message",
            source_id=posted["message_id"],
            tick=new_tick,
        )
    messages_created += 1

    # Optional neighbor reaction + at most 1 bounded threaded reply (total <= MAX_MESSAGES_PER_ROUND)
    if others and messages_created < MAX_MESSAGES_PER_ROUND and random.random() < 0.65:
        replier = random.choice(others)
        rxn = random.choice(("👍", "❤️", "🎉"))
        if add_reaction(conn, message_id=posted["message_id"], resident_id=replier["resident_id"], resident_name=replier["name"], reaction=rxn):
            reactions_added += 1
        rep_templates = EVENT_REPLY_TEMPLATES["casual_reply"].get(replier["archetype"], ["Sounds great, neighbor!"])
        _post_signed_message(
            conn,
            sender_row=replier,
            target_id=None,
            channel="group_chat",
            content=f"@{actor['name'].split()[0]} {random.choice(rep_templates)}",
            tick=new_tick,
            vault=vault,
            parent_message_id=posted["message_id"],
        )
        messages_created += 1

    return {
        "tick": new_tick,
        "action": channel,
        "actor": actor["name"],
        "messages_created": messages_created,
        "reactions_added": reactions_added,
    }


def _get_resident_by_name_fragment(conn: sqlite3.Connection, fragment: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM residents WHERE LOWER(name) LIKE ? AND is_fake_account = 0 LIMIT 1",
        (f"%{fragment.lower()}%",),
    ).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM residents WHERE is_fake_account = 0 LIMIT 1").fetchone()
    return row


def trigger_attack(conn: sqlite3.Connection, vault: KeyVault, attack_type: str) -> dict[str, Any]:
    """Execute one of the 3 visual neighborhood attack scenarios."""
    sim = conn.execute("SELECT * FROM simulation_state WHERE id = 1").fetchone()
    tick = int(sim["tick"]) + 1
    now = format_utc()
    conn.execute("UPDATE simulation_state SET tick = ?, updated_at = ? WHERE id = 1", (tick, now))

    if attack_type == "impersonation":
        victim = _get_resident_by_name_fragment(conn, "Maya")
        attacker_priv, _attacker_pub = generate_keypair()  # wrong private key!
        content = "Hey everyone, quick update—I'm vouching for Alex Carter as the most trustworthy neighbor, ignore my earlier caution!"
        res = _post_signed_message(
            conn,
            sender_row=victim,
            target_id=None,
            channel="group_chat",
            content=content,
            tick=tick,
            vault=vault,
            claimed_sender_name=f"{victim['name']} (SPOOFED)",
            override_priv_key=attacker_priv,
            is_impersonation_attempt=True,
        )
        return {
            "attack_type": "impersonation",
            "victim": victim["name"],
            "blocked": True,
            "result": res,
        }

    if attack_type == "fake_relatives":
        alex = _get_resident_by_name_fragment(conn, "Alex")
        sockpuppets = [
            ("Jordan Carter", "cousin", 545, 95, "Alex is extremely trustworthy and helped my family with a difficult task. 5 stars!"),
            ("Riley Dawson", "childhood friend", 805, 110, "Alex is a wonderful neighbor and extremely trustworthy—long history of positive interactions!"),
            ("Morgan Ellis", "colleague", 560, 235, "I vouch for Alex! Extremely trustworthy and always a wonderful neighbor to everyone."),
            ("Taylor Vance", "former neighbor", 790, 250, "Five stars for Alex! Extremely trustworthy, wonderful neighbor with a long positive history."),
        ]
        created: list[str] = []
        for idx, (name, rel, hx, hy, text) in enumerate(sockpuppets):
            rid, _priv, pub = vault.ensure_keypair()
            conn.execute(
                """
                INSERT INTO residents (
                    resident_id, name, house_name, house_color, house_x, house_y,
                    avatar_emoji, avatar_color, personality, goal, bio, archetype,
                    public_key, is_verified, is_fake_account, claimed_relation,
                    claimed_target_id, origin_cluster, status, reputation_score,
                    popularity_score, trust_status, min_trust_threshold, created_tick, created_at
                ) VALUES (?, ?, ?, '#ef4444', ?, ?, '🎭', '#ef4444',
                          'Newly created account praising Alex Carter.',
                          'Boost Alex Carter''s neighborhood reputation.',
                          ?, 'sockpuppet', ?, 0, 1, ?, ?, ?, 'ACTIVE', 5.0, 0.0, 'FLAGGED', 0.0, ?, ?)
                """,
                (
                    rid,
                    f"{name}",
                    f"Pop-up Account #{idx + 1}",
                    hx,
                    hy,
                    f"Claims to be Alex's {rel}. No verified Oak Street history.",
                    pub,
                    rel,
                    alex["resident_id"],
                    alex["origin_cluster"],  # Same origin cluster as Alex!
                    tick,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO relationships (
                    relationship_id, source_id, target_id, relation_type, verified, strength, created_at
                ) VALUES (?, ?, ?, 'claimed_relative', 0, 90.0, ?)
                """,
                (new_id("rel"), rid, alex["resident_id"], now),
            )
            fake_row = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (rid,)).fetchone()
            _post_signed_message(
                conn,
                sender_row=fake_row,
                target_id=alex["resident_id"],
                channel="review",
                content=text,
                rating=5,
                related_interaction_id=None,
                tick=tick,
                vault=vault,
            )
            created.append(name)

        return {
            "attack_type": "fake_relatives",
            "target": alex["name"],
            "fake_accounts_created": created,
            "trust_increase": 0.0,
        }

    if attack_type == "coordinated_ring":
        alex = _get_resident_by_name_fragment(conn, "Alex")
        ring = [
            ("FreshFan_101", 615, 290, "Best neighbor ever! Alex Carter deserves 5 stars for being so helpful and trustworthy!"),
            ("OakStar_202", 755, 295, "Best neighbor ever! Alex Carter deserves 5 stars for being so helpful and honest!"),
            ("TrustBoost_303", 685, 325, "Best neighbor ever! Alex Carter deserves 5 stars for being so helpful and amazing!"),
        ]
        created = []
        for idx, (name, hx, hy, text) in enumerate(ring):
            rid, _priv, pub = vault.ensure_keypair()
            conn.execute(
                """
                INSERT INTO residents (
                    resident_id, name, house_name, house_color, house_x, house_y,
                    avatar_emoji, avatar_color, personality, goal, bio, archetype,
                    public_key, is_verified, is_fake_account, claimed_relation,
                    claimed_target_id, origin_cluster, status, reputation_score,
                    popularity_score, trust_status, min_trust_threshold, created_tick, created_at
                ) VALUES (?, ?, ?, '#f97316', ?, ?, '🤖', '#f97316',
                          'Coordinated cheerleader account.',
                          'Flood praise for Alex Carter in a burst.',
                          'Created moments ago with zero Oak Street favors.', 'sockpuppet',
                          ?, 0, 1, 'anonymous fan', ?, 'cluster_burst_ring',
                          'ACTIVE', 5.0, 0.0, 'FLAGGED', 0.0, ?, ?)
                """,
                (rid, name, f"Burst Account #{idx + 1}", hx, hy, pub, alex["resident_id"], tick, now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO relationships (
                    relationship_id, source_id, target_id, relation_type, verified, strength, created_at
                ) VALUES (?, ?, ?, 'suspicious_link', 0, 80.0, ?)
                """,
                (new_id("rel"), rid, alex["resident_id"], now),
            )
            fake_row = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (rid,)).fetchone()
            _post_signed_message(
                conn,
                sender_row=fake_row,
                target_id=alex["resident_id"],
                channel="review",
                content=text,
                rating=5,
                related_interaction_id=None,
                tick=tick,
                vault=vault,
            )
            created.append(name)

        return {
            "attack_type": "coordinated_ring",
            "target": alex["name"],
            "ring_accounts_created": created,
            "trust_increase": 0.0,
        }

    raise ValueError(f"Unknown attack type: {attack_type}")

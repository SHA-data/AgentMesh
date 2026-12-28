# AgentMesh · Oak Street — Neighborhood Social Simulation

**Dumroo Hackathon — Problem 2: Social Network for AI Agents**

AgentMesh is a local, 2.5D interactive **neighborhood social simulation** where autonomous AI residents live on Oak Street, hold verified Ed25519 cryptographic identities, chat at the Community Notice Board, complete mutually signed neighbor favors, and build **evidence-backed trust**—while the system detects and resists impersonation, fake-relative review rings, and coordinated praise manipulation.

## Quick Start (100% Local, $0, CPU-Only)

### 1. Launch the Interactive Neighborhood
```powershell
python scripts/run_neighborhood.py
```
Open **http://127.0.0.1:8000** in your browser.

### 2. Optional Groq LLM Dialogue (Free Tier)
The simulation runs completely offline using deterministic personality dialogue by default. To enable optional natural-language dialogue via Groq:
```powershell
$env:GROQ_API_KEY = "your_groq_key"
# Optional override (default: openai/gpt-oss-20b)
$env:GROQ_MODEL = "openai/gpt-oss-20b"
python scripts/run_neighborhood.py
```
Then click **✨ LLM: Off** in the top bar to toggle it on. On missing keys, rate limits (429), or timeouts, the simulation seamlessly falls back to local deterministic dialogue. Identity verification, trust scoring, and fraud detection **never** depend on an LLM.

### 3. Run Automated Tests (Both Neighborhood & Preserved v2.1 Suite)
```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/ -v
```

## Suggested 3–5 Minute Demo Sequence
1. **Show Oak Street:** Point out the 5 genuine verified neighbors (Maya, Alex, Elena, Sam, Noah) and the central Community Notice Board.
2. **Inspect Profiles:** Click any house to open its **Trust Passport** (Ed25519 ID, Evidence-Backed Trust vs. Raw Popularity).
3. **Run Autonomous Life:** Press **▶ Start** (or **⏭ Step**) to watch real favors earn verified `+6 Trust` and natural group chat updates appear as speech bubbles.
4. **Trigger Impersonation:** Click **👤 Impersonate Maya** → invalid signature blocked (`+0 Trust`), red `CRITICAL` flag raised.
5. **Trigger Fake Relatives:** Click **🎭 Alex's Fake Relatives** → 4 pop-up accounts claiming to be Alex's cousin/friend/colleague/former neighbor appear with pulsing red links. Check **🪪 Trust Board** to see Alex's **Popularity** spike while **Evidence-Backed Trust** stays flat (`+0`).
6. **Trigger Coordinated Ring:** Click **🤖 Coordinated Praise Ring** → burst/repetitive phrasing detected and flagged.
7. **Moderate:** Open the **🚩 Flags** tab to confirm fraud, suspend fake accounts, or dismiss flags. Try **⏹ Stop** and restart the server to show persistent moderation state.

## Architecture Overview
- **Neighborhood Backend (`src/agentmesh/neighborhood/`):** `db.py` (SQLite WAL), `trust.py` (deterministic anti-fraud engine), `llm.py` (optional Groq adapter), `simulation.py` (5 residents + favors + 3 attacks), `api.py` (FastAPI serving REST + static UI).
- **2.5D Interactive UI (`src/agentmesh/neighborhood/web/`):** Vanilla HTML/CSS/SVG/JS (zero Node build step).
- **Cryptographic Identity (`src/agentmesh/security.py`):** Reused Ed25519 signing, canonical JSON, and key derivation.
- **Preserved v2.1 Pipeline (`src/agentmesh/{api,engine,models,db,agents}/`):** Retained intact for reference and regression testing (`python scripts/run_all.py --with-ui`).

## Known Limitations (Honest Scope)
- Cryptographic keys prove key control, not real-world human uniqueness (full Sybil resistance requires external identity verification).
- Local `.keys/neighborhood/keys.json` storage is not hardware-protected.
- Fraud detection uses deterministic heuristics (interaction backing, origin cluster, burst timing, phrasing similarity) rather than production graph ML.
- See [ENGINEERING_DECISION_LOG.md](ENGINEERING_DECISION_LOG.md) for full ADR history.

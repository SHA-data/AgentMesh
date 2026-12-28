"""Launch the AgentMesh Oak Street Neighborhood Social Simulation on localhost."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main() -> None:
    _load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Run AgentMesh Neighborhood Social Simulation.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    os.environ.setdefault("PYTHONPATH", str(ROOT / "src"))
    print(f"🏡 AgentMesh · Oak Street running at http://{args.host}:{args.port}")
    if os.environ.get("GROQ_API_KEY"):
        print(f"✨ Groq API key detected (model: {os.environ.get('GROQ_MODEL', 'openai/gpt-oss-20b')})")
    else:
        print("ℹ Running in 100% local deterministic mode (no GROQ_API_KEY set).")

    uvicorn.run(
        "agentmesh.neighborhood.api:create_neighborhood_app",
        factory=True,
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()

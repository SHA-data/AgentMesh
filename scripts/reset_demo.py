"""Reset the local AgentMesh demo database and regenerate keys if requested."""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset AgentMesh demo database.")
    parser.add_argument("--db-path", default="data/agentmesh.db")
    parser.add_argument("--clear-keys", action="store_true")
    args = parser.parse_args()

    db = Path(args.db_path)
    for suffix in ("", "-wal", "-shm"):
        target = Path(f"{db}{suffix}")
        if target.exists():
            target.unlink()
            print(f"Removed {target}")

    if args.clear_keys:
        keys_dir = Path(".keys")
        if keys_dir.exists():
            for p in keys_dir.iterdir():
                p.unlink()
            print("Cleared .keys/")


if __name__ == "__main__":
    main()

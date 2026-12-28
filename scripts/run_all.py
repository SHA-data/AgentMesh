"""One-command launcher for AgentMesh Hub, 4 independent agent processes, and optional Streamlit UI."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from generate_demo_agents import generate_keys


def wait_for_hub(url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{url}/network/status", timeout=1.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.4)
    raise RuntimeError("Hub did not become ready in time.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch AgentMesh Hub + 4 agents + optional Streamlit.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--with-ui", action="store_true", help="Also start the Streamlit dashboard.")
    args = parser.parse_args()

    keys_dir = ROOT / ".keys"
    allowlist = generate_keys(keys_dir)

    env = os.environ.copy()
    env.setdefault("AGENTMESH_ADMIN_TOKEN", "dev-admin-token")
    env["AGENTMESH_ENROLLMENT_JSON"] = json.dumps(allowlist)
    env["PYTHONPATH"] = str(ROOT / "src")

    hub_url = f"http://127.0.0.1:{args.port}"
    procs: list[subprocess.Popen] = []

    try:
        print(f"Starting AgentMesh Hub on {hub_url} (Admin token: {env['AGENTMESH_ADMIN_TOKEN']})")
        hub_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "agentmesh.api:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.port),
            ],
            cwd=str(ROOT),
            env=env,
        )
        procs.append(hub_proc)
        wait_for_hub(hub_url)
        print("Hub is ready. Starting 4 independent agent processes...")

        for name in ("researcher", "analyst_a", "analyst_b", "verifier"):
            p = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts" / "run_agent.py"), "--name", name, "--hub-url", hub_url],
                cwd=str(ROOT),
                env=env,
            )
            procs.append(p)
            time.sleep(0.25)

        if args.with_ui:
            print("Starting Streamlit dashboard...")
            ui_proc = subprocess.Popen(
                [sys.executable, "-m", "streamlit", "run", str(ROOT / "dashboard" / "app.py")],
                cwd=str(ROOT),
                env=env,
            )
            procs.append(ui_proc)

        print("AgentMesh is running. Press Ctrl+C to stop all processes.")
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nShutting down AgentMesh processes...")
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        print("All processes stopped.")


if __name__ == "__main__":
    main()

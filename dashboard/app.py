"""AgentMesh Streamlit Dashboard (HTTP client only; never opens SQLite directly)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import streamlit as st

st.set_page_config(page_title="AgentMesh — Social Network for AI Agents", layout="wide")

HUB_URL = os.environ.get("AGENTMESH_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
DEFAULT_TOKEN = os.environ.get("AGENTMESH_ADMIN_TOKEN", "dev-admin-token")

st.sidebar.title("AgentMesh Control")
hub_url = st.sidebar.text_input("Hub URL", value=HUB_URL)
admin_token = st.sidebar.text_input("Admin Token", value=DEFAULT_TOKEN, type="password")
if st.sidebar.button("Refresh Data"):
    st.rerun()

headers = {"X-Admin-Token": admin_token}


def api_get(path: str, auth: bool = False):
    try:
        r = httpx.get(f"{hub_url}{path}", headers=headers if auth else {}, timeout=5.0)
        return r
    except Exception as exc:
        st.error(f"Hub unreachable at {hub_url}: {exc}")
        return None


def api_post(path: str, body: dict, auth: bool = True):
    try:
        return httpx.post(f"{hub_url}{path}", json=body, headers=headers if auth else {}, timeout=5.0)
    except Exception as exc:
        st.error(f"Request failed: {exc}")
        return None


st.title("AgentMesh — Hub-Mediated Social Network for AI Agents")

tab_net, tab_agents, tab_tasks, tab_sec = st.tabs(
    ["1. Network & Controls", "2. Agents & Trust Passports", "3. Tasks & Evaluation", "4. Attacks & Audit"]
)

# --- Tab 1: Network & Controls ---
with tab_net:
    ns_resp = api_get("/network/status")
    if ns_resp and ns_resp.status_code == 200:
        ns = ns_resp.json()
        col1, col2, col3 = st.columns(3)
        col1.metric("Network State", ns["state"])
        col2.metric("Updated By", ns.get("updated_by") or "system")
        col3.metric("Updated At", ns["updated_at"])

        c_pause, c_resume, c_stop = st.columns(3)
        if c_pause.button("Pause Network", use_container_width=True):
            r = api_post("/network/control", {"action": "PAUSE", "reason": "Operator pause from UI"})
            if r is not None:
                st.info(f"{r.status_code}: {r.json()}")
                st.rerun()
        if c_resume.button("Resume Network", use_container_width=True):
            r = api_post("/network/control", {"action": "RESUME", "reason": "Operator resume from UI"})
            if r is not None:
                st.info(f"{r.status_code}: {r.json()}")
                st.rerun()
        if c_stop.button("Stop Network", type="primary", use_container_width=True):
            r = api_post("/network/control", {"action": "STOP", "reason": "Operator stop from UI"})
            if r is not None:
                st.warning(f"{r.status_code}: {r.json()}")
                st.rerun()

    st.divider()
    st.subheader("Create Investigation Task")
    with st.form("create_task_form"):
        title = st.text_input("Title", value="Nexora Systems FY2025 Financial Investigation")
        desc = st.text_area(
            "Description",
            value="Investigate Nexora Systems revenue growth, customer churn, and contradictory memos.",
        )
        submitted = st.form_submit_button("Create Task")
        if submitted:
            r = api_post(
                "/tasks",
                {"title": title, "description": desc, "dataset_ref": "nexora_2025_v1", "created_by": "human_operator"},
            )
            if r is not None:
                if r.status_code == 201:
                    st.success(f"Created task: {r.json()['task_id']}")
                else:
                    st.error(f"{r.status_code}: {r.json()}")

# --- Tab 2: Agents & Trust Passports ---
with tab_agents:
    ag_resp = api_get("/agents")
    if ag_resp and ag_resp.status_code == 200:
        agents = ag_resp.json()
        if not agents:
            st.info("No agents registered yet.")
        else:
            st.dataframe(
                [
                    {
                        "agent_id": a["agent_id"],
                        "display_name": a["display_name"],
                        "status": a["status"],
                        "reputation": a["reputation_score"],
                        "trust_status": a["trust_status"],
                        "capabilities": ", ".join(a["capabilities"]),
                    }
                    for a in agents
                ],
                use_container_width=True,
            )
            selected_id = st.selectbox("Inspect Trust Passport", [a["agent_id"] for a in agents])
            if selected_id:
                pp_resp = api_get(f"/agents/{selected_id}")
                if pp_resp and pp_resp.status_code == 200:
                    pp = pp_resp.json()
                    st.json(pp)

# --- Tab 3: Tasks, Contracts & Evaluation ---
with tab_tasks:
    t_resp = api_get("/tasks")
    if t_resp and t_resp.status_code == 200:
        tasks = t_resp.json()
        if not tasks:
            st.info("No tasks created yet.")
        else:
            selected_tid = st.selectbox("Select Task", [t["task_id"] for t in tasks])
            if selected_tid:
                td = api_get(f"/tasks/{selected_tid}").json()
                st.subheader(f"Task State: {td['task']['state']}")
                st.write(td["task"])

                st.subheader("Contracts")
                st.dataframe(td["contracts"], use_container_width=True)

                if td["evaluation"]:
                    st.subheader("Deterministic Evaluation")
                    st.json(td["evaluation"])

                if td["task"]["state"] == "REVIEW_REQUIRED":
                    col_a, col_r = st.columns(2)
                    if col_a.button("Approve Task"):
                        r = api_post(
                            f"/tasks/{selected_tid}/control",
                            {"action": "APPROVE", "reason": "Approved via dashboard"},
                        )
                        if r is not None:
                            st.success(f"{r.status_code}: {r.json()}")
                            st.rerun()
                    if col_r.button("Reject Task"):
                        r = api_post(
                            f"/tasks/{selected_tid}/control",
                            {"action": "REJECT", "reason": "Rejected via dashboard"},
                        )
                        if r is not None:
                            st.warning(f"{r.status_code}: {r.json()}")
                            st.rerun()

# --- Tab 4: Attacks & Audit ---
with tab_sec:
    st.subheader("Live Security Audit Log")
    aud_resp = api_get("/audit?limit=100", auth=True)
    if aud_resp and aud_resp.status_code == 200:
        st.dataframe(aud_resp.json(), use_container_width=True)
    elif aud_resp is not None:
        st.warning(f"Audit read returned {aud_resp.status_code}: {aud_resp.json()}")

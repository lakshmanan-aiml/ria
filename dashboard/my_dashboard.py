"""Monitored profile dashboard, with a Refresh button.

Refresh starts the monitoring workflow on GitHub (Scopus, Google Scholar, Researgence), waits for it to
finish, then loads the updated database from the repository.
Needs two Streamlit secrets:  GITHUB_TOKEN (fine-grained token: Actions read/write, Contents read)
and GITHUB_REPO (e.g. "yourname/RIA"). Without them the dashboard works, but the button is disabled."""
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import importlib  # noqa: E402

from ria import html_dashboard  # noqa: E402
from ria.config import load_config  # noqa: E402

importlib.reload(html_dashboard)      # pick up new dashboard code after each push, without a reboot

API = "https://api.github.com"
WORKFLOW = "daily.yml"


def _secret(name):
    try:
        v = st.secrets.get(name)
    except Exception:  # noqa: BLE001 - no secrets file locally
        v = None
    return v or os.environ.get(name)


TOKEN, REPO = _secret("GITHUB_TOKEN"), _secret("GITHUB_REPO")
H = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
     "X-GitHub-Api-Version": "2022-11-28"}


def latest_sha():
    """Newest commit on main: asking for the file at this exact commit avoids GitHub's short-lived cache."""
    r = requests.get(f"{API}/repos/{REPO}/commits/main", headers=H, timeout=30)
    r.raise_for_status()
    return r.json()["sha"]


@st.cache_data(ttl=3600, show_spinner=False)
def db_at(sha):
    r = requests.get(f"{API}/repos/{REPO}/contents/data/ria.db", params={"ref": sha},
                     headers={**H, "Accept": "application/vnd.github.raw"}, timeout=30)
    r.raise_for_status()
    return r.content


def refresh():
    started = datetime.now(timezone.utc).replace(microsecond=0)
    r = requests.post(f"{API}/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches", headers=H, timeout=30,
                      json={"ref": "main", "inputs": {"mode": "refresh"}})
    if r.status_code != 204:
        st.error(f"Could not start the check (GitHub said {r.status_code}). Check GITHUB_TOKEN and GITHUB_REPO.")
        return
    with st.status("Checking Scopus, Google Scholar and Researgence. This takes 2 to 4 minutes.",
                   expanded=False) as box:
        run = None
        for _ in range(60):                                   # up to 10 minutes
            time.sleep(10)
            runs = requests.get(f"{API}/repos/{REPO}/actions/workflows/{WORKFLOW}/runs", headers=H, timeout=30,
                                params={"event": "workflow_dispatch", "per_page": 5}).json().get("workflow_runs", [])
            run = next((x for x in runs if x["created_at"] >= started.isoformat().replace("+00:00", "Z")), None)
            if run:
                box.update(label={"queued": "Waiting for GitHub to start the check…",
                                  "in_progress": "Checking Scopus, Google Scholar and Researgence…"}
                           .get(run["status"], "Finishing…"))
                if run["status"] == "completed":
                    break
        if not run or run["status"] != "completed":
            box.update(label="Still running on GitHub. Reload this page in a few minutes.", state="error")
            return
        if run["conclusion"] != "success":
            box.update(label="The check did not finish. Open GitHub → Actions to see why.", state="error")
            return
        box.update(label="Done. Loading the new data…", state="complete")
    st.rerun()


cfg = load_config()
db = os.environ.get("RIA_DB", cfg["paths"]["database"])
can_refresh = bool(TOKEN and REPO)
if can_refresh:
    try:
        tmp = Path(tempfile.gettempdir()) / "ria_latest.db"
        tmp.write_bytes(db_at(latest_sha()))
        db = str(tmp)
    except Exception:  # noqa: BLE001 - fall back to the copy deployed with the app
        pass

_, right = st.columns([5, 1])
with right:
    if st.button("Refresh now", type="primary", use_container_width=True, disabled=not can_refresh,
                 help="Check all profiles again now" if can_refresh else
                 "Add GITHUB_TOKEN and GITHUB_REPO to the app's secrets to enable this"):
        refresh()

if not Path(db).exists():
    st.info("No data yet. The dashboard fills in after the first check.")
    st.stop()
con = sqlite3.connect(db)
con.row_factory = sqlite3.Row
run = con.execute("SELECT run_id, run_date FROM runs WHERE status IN ('Success','Partial Success') "
                  "ORDER BY started_at DESC LIMIT 1").fetchone()
if not run:
    st.info("No completed check yet.")
    st.stop()
cfg["paths"]["reports_dir"] = str(Path(tempfile.gettempdir()) / "ria_dash")
path = html_dashboard.build(con, cfg, run["run_id"], run["run_date"])
n = con.execute("SELECT COUNT(*) FROM canonical").fetchone()[0]
st.iframe(Path(path), height=1700 + 95 * n)

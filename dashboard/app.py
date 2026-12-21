"""Research profile dashboard (password-protected). Shows the weekly monitored profile.
Run locally:  python -m streamlit run dashboard/app.py
Streamlit Cloud secrets: DASHBOARD_PASSWORD,."""
import hmac
import os
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="Research profile", layout="wide")
st.markdown("<style>#MainMenu,footer,[data-testid='stToolbar'],header[data-testid='stHeader']{display:none}"
            "[data-testid='stAppViewContainer']>.main,[data-testid='stMain']{padding-top:0}"
            ".block-container{padding:10px 0 0 !important;max-width:100% !important}"
            "[data-testid='stHorizontalBlock']{max-width:1120px;margin:0 auto;padding:0 24px}"
            "iframe{display:block}</style>", unsafe_allow_html=True)


def _secret(name):
    try:
        v = st.secrets.get(name)
    except Exception:  # noqa: BLE001 - no secrets file locally
        v = None
    return v or os.environ.get(name)


# Streamlit Cloud secrets -> environment, so the agent code can read API keys the same way everywhere
for k in ("ELSEVIER_API_KEY", "ELSEVIER_INSTTOKEN", "SERPAPI_KEY"):
    v = _secret(k)
    if v and not os.environ.get(k):
        os.environ[k] = str(v)

pw = _secret("DASHBOARD_PASSWORD")
if pw and not st.session_state.get("ok"):
    _, mid, _ = st.columns([1, 1, 1])
    with mid:
        st.markdown("### Research profile")
        entered = st.text_input("Password", type="password")
        if entered:
            if hmac.compare_digest(entered, pw):
                st.session_state["ok"] = True
                st.rerun()
            st.error("That password is not correct.")
    st.stop()

exec(open(Path(__file__).with_name("my_dashboard.py"), encoding="utf-8").read(),
     {"__file__": str(Path(__file__).with_name("my_dashboard.py")), "__name__": "__main__"})

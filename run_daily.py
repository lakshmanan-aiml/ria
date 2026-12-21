"""Entry point.  Examples:
    python run_daily.py                       # real run (uses config.yaml + env secrets)
    python run_daily.py --no-email            # real run, skip email
    python run_daily.py --demo                # 5 simulated days with synthetic data, separate demo DB
    python run_daily.py --check               # connector readiness check only (no writes)
"""
import argparse
import json
import logging
import sys
from datetime import date, timedelta

from ria.config import load_config, secret
from ria.orchestrator import run

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def check(cfg):
    need = {"Scopus": ["ELSEVIER_API_KEY"], "Google Scholar": ["SERPAPI_KEY"],
            "Email": ["SMTP_HOST", "SMTP_USER", "SMTP_PASS"]}
    for k, names in need.items():
        missing = [n for n in names if not secret(n)]
        print(f"{k:15s} {'ready' if not missing else 'MISSING ' + ', '.join(missing)}")
    rg = cfg["researgence"]
    if not rg.get("enabled", True):
        print(f"{'Researgence':15s} switched off")
    elif rg.get("mode") == "browser":
        missing = [n for n in ("RESEARGENCE_USERNAME", "RESEARGENCE_PASSWORD") if not secret(n)]
        if not str(rg.get("profile_id") or "").strip():
            missing.append("profile_id in config.yaml")
        try:
            import playwright  # noqa: F401
        except ImportError:
            missing.append("playwright (pip install playwright; python -m playwright install chromium)")
        print(f"{'Researgence':15s} {'ready' if not missing else 'MISSING ' + ', '.join(missing)}")
    else:
        print(f"{'Researgence':15s} mode={rg['mode']} inbox={rg['inbox_dir']}")
    print("(values of secrets are never printed)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-email", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--resend", action="store_true", help="send today's report email again")
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.check:
        return check(cfg)
    if a.resend:
        cfg["_resend"] = True
        a.force = True
    if a.demo:
        cfg["paths"]["database"] = cfg["paths"]["database"].replace("ria.db", "ria_demo.db")
        cfg["paths"]["reports_dir"] = cfg["paths"]["reports_dir"] + "/demo"
        cfg["researcher"].update(full_name="Lakshmanan Muthusamy",
                                 name_variants=["Lakshmanan M", "Muthusamy M", "M. Lakshmanan"])
        start = date.today() - timedelta(days=a.days - 1)
        for d in range(a.days):
            s = run(cfg, (start + timedelta(days=d)).isoformat(), demo_day=d, force=True,
                    send_email=not a.no_email)
            print(json.dumps({k: s[k] for k in ("run_id", "overall", "events", "excel") if k in s}))
        return
    s = run(cfg, force=a.force, send_email=not a.no_email)
    print(json.dumps(s, indent=2, default=str))
    sys.exit(1 if s.get("overall") == "Failed" else 0)


if __name__ == "__main__":
    main()

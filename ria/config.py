import os
from pathlib import Path

import yaml

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # optional
    pass

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | None = None) -> dict:
    p = Path(path) if path else ROOT / "config.yaml"
    if not p.exists():
        p = ROOT / "config.example.yaml"
    with open(p, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    for key in ("database", "reports_dir"):
        cfg["paths"][key] = str((ROOT / cfg["paths"][key]).resolve())
    rg = cfg.get("researgence", {})
    if rg.get("inbox_dir"):
        rg["inbox_dir"] = str((ROOT / rg["inbox_dir"]).resolve())
    return cfg


def secret(name: str) -> str | None:
    """Secrets come only from the environment (SRS 8.2). Never logged."""
    v = os.environ.get(name)
    return v.strip() if v else None

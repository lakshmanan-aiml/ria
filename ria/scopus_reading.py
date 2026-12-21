"""Save a Scopus profile reading taken in the researcher's own browser.

Usage:  python -m ria.scopus_reading "550|214|125|16;105055353369:0,85215617379:37,..."
        (citations|citing documents|documents|h-index ; Scopus id:citations, ...)
Writes data/scopus_web/latest.json (and a dated copy) for the daily agent.
"""
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import ROOT, load_config


def parse(compact: str):
    head, _, body = compact.strip().partition(";")
    nums = [int(x) for x in head.split("|")]
    if len(nums) != 4:
        raise ValueError("header must be citations|citing_documents|documents|h_index")
    docs = []
    for item in filter(None, (x.strip() for x in body.split(","))):
        sid, _, c = item.partition(":")
        if not sid.isdigit():
            raise ValueError(f"bad Scopus id: {sid!r}")
        docs.append({"eid": f"2-s2.0-{sid}", "citations": int(c) if c.strip().isdigit() else None})
    profile = dict(zip(("citations", "citing_documents", "documents", "h_index"), nums))
    if len(docs) != profile["documents"]:
        raise ValueError(f"page listed {len(docs)} documents but the profile says {profile['documents']}")
    return profile, docs


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    cfg = load_config()
    profile, docs = parse(argv[1])
    now = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Kolkata")))
    data = {"read_date": now.date().isoformat(), "read_at": now.isoformat(timespec="seconds"),
            "author_id": str(cfg["scopus"]["author_id"]), "source": "Scopus profile page in the researcher's browser",
            "profile": profile, "documents": docs}
    out = ROOT / "data" / "scopus_web"
    out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=1)
    (out / "latest.json").write_text(text, encoding="utf-8")
    (out / f"{now.date().isoformat()}.json").write_text(text, encoding="utf-8")
    print(f"Saved: {profile['documents']} documents, {profile['citations']} citations, h-index {profile['h_index']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

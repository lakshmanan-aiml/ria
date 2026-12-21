"""Scopus refused off campus -> Scopus filled from Researgence; later the real API takes over silently."""
import sqlite3

from ria.collectors import base, researgence, scholar, scopus
from ria.collectors.base import CollectionResult, Publication
from ria.config import load_config
from ria.orchestrator import run

RG = [Publication(source_id=f"pub:{i}", title=t, doi=d, year=2025, category="conference",
                  raw={"publication_id": str(i), "db_citations": dbc})
      for i, (t, d, dbc) in enumerate([
          ("Energy aware optimal routing for sensor networks", "10.1/a", "IEEE-;SCOPUS:37;GS:3"),
          ("Traffic capacity multi objective function", "10.1/b", "SCOPUS:22;GS:0"),
          ("Smart irrigation with IoT and machine learning", "10.1/c", "IEEE:0;GS:1"),     # not in Scopus list
      ])] + [Publication(source_id="patent:9", title="A soil probe", category="patent", raw={"stage": "Published"})]
GS = [Publication(source_id=f"gs:{i}", title=t, doi=d, year=2025, category="conference", citations=5)
      for i, (t, d) in enumerate([("Energy aware optimal routing for sensor networks", "10.1/a"),
                                  ("Traffic capacity multi objective function", "10.1/b"),
                                  ("Smart irrigation with IoT and machine learning", "10.1/c")])]


def _cfg(tmp_path):
    cfg = load_config()
    cfg["paths"].update(database=str(tmp_path / "t.db"), reports_dir=str(tmp_path / "rep"))
    cfg["researgence"].update(enabled=True, mode="browser")
    cfg["scopus"].update(duplicate_search=False, researgence_fallback=True)
    cfg["email"]["dashboard_url"] = ""
    return cfg


def test_fallback_then_api(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(scholar, "collect", lambda c: CollectionResult("google_scholar", "success",
                                                                        {"total_publications": 3}, {}, list(GS)))
    monkeypatch.setattr(researgence, "collect", lambda c: CollectionResult("researgence", "success",
                                                                            {"total_records": 4}, {}, list(RG)))
    monkeypatch.setattr(scopus, "collect", lambda c: CollectionResult(
        "scopus", "reauthorization_required", message="HTTP 403: Requestor configuration settings insufficient"))
    for d in ("2026-01-01", "2026-01-02"):
        s = run(cfg, d, force=True, send_email=False)
    assert s["platforms"]["scopus"]["status"] == "partial" and s["platforms"]["scopus"]["records"] == 2
    assert "via Researgence" in s["platforms"]["scopus"]["message"]
    con = sqlite3.connect(cfg["paths"]["database"])
    con.row_factory = sqlite3.Row
    m = {r["metric"]: r["value"] for r in con.execute(
        "SELECT metric, value FROM metric_snapshots WHERE platform='scopus' AND run_date='2026-01-02'")}
    assert m == {"total_documents": 2, "total_citations": 59, "h_index": 2}
    pres = {r["title"][:6]: r["in_scopus"] for r in con.execute("SELECT title, in_scopus FROM canonical")}
    assert pres["Energy"] == "Available" and pres["Smart "] == "Not known (via Researgence)"
    status = {r["title"][:6]: r["status"] for r in con.execute("SELECT title, status FROM canonical")}
    assert status["Energy"] == "Verified across all three"
    assert status["Smart "] == "Verified across Google Scholar & Researgence"   # Scopus not known, not "missing"
    assert status["A soil"] == "Researgence only"                              # patent

    # the institutional token arrives: real Scopus API data, different ids -> no flood of alerts
    api = [Publication(source_id=f"2-s2.0-{i}", title=g.title, doi=g.doi, year=2025, category="conference",
                       citations=40) for i, g in enumerate(GS)]
    monkeypatch.setattr(scopus, "collect", lambda c: CollectionResult("scopus", "success", {"total_documents": 3},
                                                                       {}, list(api)))
    for d in ("2026-01-03", "2026-01-04", "2026-01-05"):
        run(cfg, d, force=True, send_email=False)
    bad = con.execute("SELECT type, message FROM events WHERE platform='scopus' AND run_date>='2026-01-03' AND "
                      "type IN ('New publication','Missing – verification pending','Persistent disappearance')"
                      ).fetchall()
    assert bad == []
    pres = {r["title"][:6]: r["in_scopus"] for r in con.execute(
        "SELECT title, in_scopus FROM canonical WHERE category != 'patent'")}
    assert set(pres.values()) == {"Available"}          # patents are correctly not in Scopus
    ops = [tuple(r) for r in con.execute("SELECT type, message FROM events WHERE severity='Operational'")]
    assert ops == []                                     # Excel, weekly list and dashboard all built

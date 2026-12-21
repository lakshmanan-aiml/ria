"""Automated checks mapped to SRS acceptance tests (AT-xx). Run: pytest -q"""
import sqlite3

import pandas as pd
import pytest

from ria.collectors import researgence
from ria.config import load_config
from ria.matching import score_pair
from ria.orchestrator import run

M = {"verified_threshold": 0.90, "medium_threshold": 0.75, "low_threshold": 0.60}


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    d = tmp_path_factory.mktemp("ria")
    cfg = load_config()
    cfg["paths"].update(database=str(d / "t.db"), reports_dir=str(d / "rep"))
    cfg["researcher"].update(full_name="Lakshmanan Muthusamy", name_variants=["Lakshmanan M", "Muthusamy M"])
    cfg["researgence"]["enabled"] = True                 # tests cover all three platforms
    cfg["monitoring"]["missing_rechecks"] = 3
    cfg["email"].update(dashboard_url="")
    for day in range(5):
        run(cfg, f"2026-01-0{day + 1}", demo_day=day, force=True)
    con = sqlite3.connect(cfg["paths"]["database"])
    con.row_factory = sqlite3.Row
    return con, d


def ev(con, typ, date=None):
    sql, a = "SELECT * FROM events WHERE type=?", [typ]
    if date:
        sql += " AND run_date=?"
        a.append(date)
    return con.execute(sql, a).fetchall()


# --- matching (AT-11, SRS 13)
def test_doi_exact():
    s, cat, _ = score_pair({"title": "A", "doi": "10.1/X", "authors": []}, {"title": "B", "doi": "https://doi.org/10.1/x", "authors": []}, M)
    assert s == 1.0 and cat == "Exact Match"


def test_different_doi_never_merges():
    s, cat, _ = score_pair({"title": "Same title here", "doi": "10.1/a"}, {"title": "Same title here 2", "doi": "10.1/b"}, M)
    assert cat == "No Match"


def test_title_variant_matches():
    a = {"title": "Federated learning for privacy-preserving healthcare analytics: a survey", "authors": ["Lakshmanan M"], "year": 2024}
    b = {"title": "Federated Learning for Privacy Preserving Healthcare Analytics - A Survey", "authors": ["L Muthusamy", "M Lakshmanan"], "year": 2024}
    assert score_pair(a, b, M)[0] >= 0.9


def test_medium_is_not_merged(demo_db):
    con, _ = demo_db
    assert con.execute("SELECT COUNT(*) FROM possible_matches").fetchone()[0] >= 1


# --- change detection
def test_AT04_new_publication(demo_db):
    con, _ = demo_db
    assert any("Quantum-inspired" in e["message"] for e in ev(con, "New publication", "2026-01-02"))


def test_baseline_has_no_new_events(demo_db):
    con, _ = demo_db
    assert not ev(con, "New publication", "2026-01-01")


def test_AT05_disappearance_rechecked(demo_db):
    con, _ = demo_db
    assert ev(con, "Missing – verification pending", "2026-01-03")
    assert not ev(con, "Persistent disappearance", "2026-01-03")
    assert not ev(con, "Persistent disappearance", "2026-01-04")
    assert ev(con, "Persistent disappearance", "2026-01-05")       # after 3 successful absences


def test_AT06_citation_deltas(demo_db):
    con, _ = demo_db
    deltas = {r[0] for r in con.execute("SELECT delta FROM citation_snapshots WHERE delta IS NOT NULL")}
    assert any(d > 0 for d in deltas) and any(d < 0 for d in deltas) and 0 in deltas


def test_AT07_metrics_separate(demo_db):
    con, _ = demo_db
    plats = {r[0] for r in con.execute("SELECT DISTINCT platform FROM metric_snapshots WHERE metric='total_citations'")}
    assert plats == {"scopus", "google_scholar"}


def test_AT08_duplicate_author_no_merge(demo_db):
    con, _ = demo_db
    rows = con.execute("SELECT name, confidence FROM dup_candidates WHERE run_date='2026-01-05'").fetchall()
    assert ("M. Lakshmanan", "High") in [tuple(r) for r in rows]
    assert ("Muthusamy M", "Low") in [tuple(r) for r in rows]


def test_AT12_cross_platform_missing(demo_db):
    con, _ = demo_db
    st = {r["title"]: r["status"] for r in con.execute("SELECT title, status FROM canonical")}
    assert st["Lightweight YOLO variant for drone-based crowd counting"] == "Missing in Scopus"
    assert st["Corrosion behaviour of welded stainless steel joints"] == "Google Scholar only"
    assert sum(v == "Verified across all three" for v in st.values()) == 6


def test_AT13_failure_is_not_zero_or_missing(demo_db):
    con, _ = demo_db
    day4 = "2026-01-04"
    assert not con.execute("SELECT 1 FROM metric_snapshots WHERE platform='google_scholar' AND run_date=?", (day4,)).fetchone()
    assert not con.execute("SELECT 1 FROM events WHERE platform='google_scholar' AND run_date=? AND type LIKE 'Missing%'", (day4,)).fetchone()
    assert {r[0] for r in con.execute("SELECT status FROM reconciliation_history WHERE run_date=?", (day4,))} == \
        {"Indeterminate – source retrieval incomplete"}
    assert con.execute("SELECT status FROM runs WHERE run_date=?", (day4,)).fetchone()[0] == "Partial Success"


def test_AT14_excel_history_kept(demo_db):
    con, d = demo_db
    from openpyxl import load_workbook
    wb = load_workbook(d / "rep" / "RIA_Report_latest.xlsx")
    assert len(wb.sheetnames) == 23
    dates = {r[0] for r in wb["Scopus Citation History"].iter_rows(min_row=2, values_only=True)}
    assert len(dates) == 5


def test_AT16_emails_daily_on_change_and_friday_report(tmp_path, monkeypatch):
    from ria import notify
    sent = []
    monkeypatch.setattr(notify, "_send", lambda c, subj, body, att=None: sent.append((subj, att)) or ("delivered", None, "me"))
    cfg = load_config()
    cfg["paths"].update(database=str(tmp_path / "t.db"), reports_dir=str(tmp_path / "rep"))
    cfg["email"].update(weekly_report_day="Friday", dashboard_url="https://example.streamlit.app")
    cfg["researgence"]["enabled"] = True
    days = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]   # Mon..Fri
    for i, d in enumerate(days):
        run(cfg, d, demo_day=i, force=True)
    subjects = [s for s, _ in sent]
    assert subjects[0].startswith("Research profile monitoring started")
    assert any(s.startswith("Research profile update – 15 Dec 2026") and "new paper" in s for s in subjects)
    assert subjects[-1].startswith("Weekly Research Profile Report")
    assert sent[-1][1] and sent[-1][1].endswith(".xlsx")          # Excel attached only on Friday
    assert all(att is None for _, att in sent[:-1])
    # same day again: no duplicate email
    run(cfg, days[-1], demo_day=4, force=True)
    assert len(sent) == len(subjects)


def test_AT19_no_secrets_in_outputs(demo_db, monkeypatch):
    con, d = demo_db
    blob = " ".join(str(r) for t in ("events", "audit", "agent_exec") for r in con.execute(f"SELECT * FROM {t}"))
    for word in ("password", "apikey", "api_key=", "insttoken"):
        assert word not in blob.lower()


def test_researgence_export_parsing(tmp_path):
    f = tmp_path / "export.xlsx"
    with pd.ExcelWriter(f) as w:
        pd.DataFrame({"Title of the Paper": ["Paper A"], "Author(s)": ["X; Y"], "DOI": ["https://doi.org/10.1/A"],
                      "Year of Publication": ["2024"], "Journal Name": ["J"]}).to_excel(w, sheet_name="Journals", index=False)
        pd.DataFrame({"Patent Title": ["Device B"], "Inventor(s)": ["X"], "Application Number": ["2024410001"],
                      "Year": ["2024"]}).to_excel(w, sheet_name="Patents", index=False)
    pubs = researgence.parse_export(f)
    cats = {p.category for p in pubs}
    assert cats == {"journal", "patent"} and pubs[0].doi == "10.1/A"


def test_researgence_disabled(tmp_path):
    cfg = load_config()
    cfg["paths"].update(database=str(tmp_path / "t.db"), reports_dir=str(tmp_path / "rep"))
    cfg["researgence"]["enabled"] = False
    for day in range(2):
        s = run(cfg, f"2026-01-0{day + 1}", demo_day=day, force=True)
    assert s["overall"] == "Success"
    con = sqlite3.connect(cfg["paths"]["database"])
    st = [r[0] for r in con.execute("SELECT status FROM canonical")]
    assert not any(x.startswith("Indeterminate") for x in st)
    assert "Verified across Scopus & Google Scholar" in st
    assert {r[0] for r in con.execute("SELECT in_researgence FROM canonical")} == {"Not monitored"}

"""Researgence sign-in mode: parsing of the profile page's publication/patent lists (no network)."""
import copy

from ria import db
from ria.changes import EventSink, process_platform
from ria.collectors import base, researgence, researgence_browser
from ria.config import load_config

PUBS = [
    {"publicationId": "253381", "publicationTitle": "Blockchain-Based HSFO Framework for Privacy Preservation",
     "doi": "10.1109/rmkmate64874.2025.11042708", "year": "2025", "articleType": "Conference",
     "sourcePublication": "2025 2nd International Conference RMKMATE", "authors": None,
     "homeAuthors": "Lakshmanan Muthusamy", "publicationDBCitation": "IEEE:0;SCOPUS:37;GS:0",
     "isIndexed": "1", "link": "https://doi.org/10.1109/rmkmate64874.2025.11042708"},
    {"publicationId": "417944", "publicationTitle": "Advances in Blockchain-Enabled Deep Learning",
     "doi": "https://doi.org/10.1007/978-981-95-7289-2_15", "year": "2026", "articleType": "Book Chapter",
     "sourcePublication": "Springer book", "authors": "A Kumar, Lakshmanan Muthusamy"},
    {"publicationId": "5", "publicationTitle": "A journal paper", "year": "2024", "articleType": "Journal"},
    {"publicationId": "6", "publicationTitle": "   ", "year": "2024", "articleType": "Journal"},
]
PATENTS = [
    {"patentId": "16485", "applicationNumber": "202541083564", "patentNumber": "TBD",
     "patentTitle": "Blockchain-Enabled Biometric Rental Agreement System",
     "inventors": "Lakshmanan Muthusamy,Jayavrinda V Vadakkeparambil",
     "filingDate": "09/02/2025 00:00:00", "publishedDate": "09/26/2025 00:00:00",
     "patentOfficeName": "India", "patentStageName": "Examination Awaited"},
]


def _cfg(tmp_path=None):
    cfg = load_config()
    cfg["researgence"].update(enabled=True, mode="browser", profile_id="551202")
    if tmp_path is not None:
        cfg["paths"].update(database=str(tmp_path / "t.db"), reports_dir=str(tmp_path / "rep"))
    return cfg


def test_parse_api():
    pubs = researgence.parse_api(PUBS, PATENTS)
    by = {p.source_id: p for p in pubs}
    assert len(pubs) == 4                                   # blank title skipped
    c = by["pub:253381"]
    assert (c.category, c.year, c.doi, c.authors) == ("conference", 2025, "10.1109/rmkmate64874.2025.11042708",
                                                      ["Lakshmanan Muthusamy"])
    assert by["pub:417944"].category == "book_chapter" and by["pub:417944"].doi == "10.1007/978-981-95-7289-2_15"
    assert by["pub:5"].category == "journal"
    pt = by["patent:16485"]
    assert pt.category == "patent" and pt.year == 2025 and pt.raw["stage"] == "Examination Awaited"
    assert pt.authors == ["Lakshmanan Muthusamy", "Jayavrinda V Vadakkeparambil"]
    assert "202541083564" in pt.venue


def test_collect_browser_success(monkeypatch):
    monkeypatch.setattr(researgence_browser, "fetch_profile", lambda cfg: (PUBS, PATENTS))
    res = researgence.collect(_cfg())
    assert res.status == "success"
    assert res.metrics == {"conference_count": 1, "book_chapter_count": 1, "journal_count": 1,
                           "patent_count": 1, "total_records": 4}


def test_collect_browser_login_rejected_is_reauth(monkeypatch):
    def bad(cfg):
        raise base.AuthError("Researgence login rejected")
    monkeypatch.setattr(researgence_browser, "fetch_profile", bad)
    res = researgence.collect(_cfg())
    assert res.status == "reauthorization_required" and not res.publications


def test_collect_browser_crash_is_failed_not_empty(monkeypatch):
    def boom(cfg):
        raise TimeoutError("page did not load")
    monkeypatch.setattr(researgence_browser, "fetch_profile", boom)
    res = researgence.collect(_cfg())
    assert res.status == "failed" and res.metrics == {}


def test_patents_unreadable_is_partial(monkeypatch):
    monkeypatch.setattr(researgence_browser, "fetch_profile", lambda cfg: (PUBS, None))
    assert researgence.collect(_cfg()).status == "partial"


def test_patent_stage_change_event(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    con = db.connect(cfg["paths"]["database"])
    later = copy.deepcopy(PATENTS)
    later[0]["patentStageName"] = "Granted"
    for i, pats in enumerate((PATENTS, later)):
        monkeypatch.setattr(researgence_browser, "fetch_profile", lambda cfg, p=pats: (PUBS, p))
        res = researgence.collect(cfg)
        sink = EventSink(con, f"R{i}", f"2026-01-0{i + 1}", f"2026-01-0{i + 1}T10:00:00+05:30")
        process_platform(con, cfg, res, f"R{i}", f"2026-01-0{i + 1}", f"2026-01-0{i + 1}T10:00:00+05:30", sink)
    evs = con.execute("SELECT message FROM events WHERE type='Patent stage changed'").fetchall()
    assert len(evs) == 1 and "Examination Awaited -> Granted" in evs[0]["message"]

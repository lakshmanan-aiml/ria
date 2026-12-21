"""Research Analytics Agent (A10): period comparisons from validated snapshots only (SRS 16).
All values here are source-reported; anything computed is labelled 'calculated'."""
from datetime import date, timedelta

PERIODS = {"Weekly": 7, "Monthly": 30, "Three-Month": 91, "Six-Month": 182, "Yearly": 365}
KEY_METRICS = ["total_documents", "total_publications", "total_records", "total_citations", "h_index",
               "i10_index", "journal_count", "conference_count", "book_chapter_count", "patent_count"]


def _value_at(con, platform, metric, on_or_before):
    r = con.execute("SELECT value, run_date FROM metric_snapshots WHERE platform=? AND metric=? AND run_date<=? "
                    "ORDER BY run_date DESC, id DESC LIMIT 1", (platform, metric, on_or_before)).fetchone()
    return (r["value"], r["run_date"]) if r else (None, None)


def _first(con, platform, metric):
    r = con.execute("SELECT value, run_date FROM metric_snapshots WHERE platform=? AND metric=? "
                    "ORDER BY run_date, id LIMIT 1", (platform, metric)).fetchone()
    return (r["value"], r["run_date"]) if r else (None, None)


def period_rows(con, end: str, days: int):
    start = (date.fromisoformat(end) - timedelta(days=days)).isoformat()
    rows = []
    pm = con.execute("SELECT DISTINCT platform, metric FROM metric_snapshots").fetchall()
    for r in pm:
        if r["metric"] not in KEY_METRICS:
            continue
        v_end, d_end = _value_at(con, r["platform"], r["metric"], end)
        v_start, d_start = _value_at(con, r["platform"], r["metric"], start)
        note = ""
        if v_start is None:                       # history shorter than period: compare with baseline
            v_start, d_start = _first(con, r["platform"], r["metric"])
            note = "history shorter than period - compared with baseline"
        if v_end is None:
            continue
        rows.append({"platform": r["platform"], "metric": r["metric"], "from_date": d_start, "from": v_start,
                     "to_date": d_end, "to": v_end, "change (calculated)": None if v_start is None else v_end - v_start,
                     "note": note})
    ev = con.execute("SELECT type, platform, COUNT(*) n FROM events WHERE run_date>? AND run_date<=? "
                     "GROUP BY type, platform ORDER BY type", (start, end)).fetchall()
    return rows, [dict(e) for e in ev]


def latest_metrics(con):
    out = {}
    for r in con.execute("SELECT platform, metric, value, observed_at FROM metric_snapshots m WHERE id = "
                         "(SELECT MAX(id) FROM metric_snapshots WHERE platform=m.platform AND metric=m.metric)"):
        out.setdefault(r["platform"], {})[r["metric"]] = r["value"]
    return out

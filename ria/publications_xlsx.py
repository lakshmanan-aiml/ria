"""What changed in a date window (one day for the daily alert, seven days for the Friday report),
and the Excel report attached to the Friday email. Dates only, no clock times."""
import json
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PL = {"scopus": "Scopus", "google_scholar": "Google Scholar", "researgence": "Researgence"}
METRICS = {"total_documents": "Papers", "total_publications": "Papers", "total_records": "Records",
           "total_citations": "Citations", "h_index": "h-index", "i10_index": "i10-index"}
HEAD = PatternFill("solid", fgColor="3730A3")
GREEN = PatternFill("solid", fgColor="DCFCE7")
RED = PatternFill("solid", fgColor="FEE2E2")
BLUE = PatternFill("solid", fgColor="DBEAFE")
AMBER = PatternFill("solid", fgColor="FEF3C7")


def enabled_platforms(cfg):
    return [p for p in ("scopus", "google_scholar", "researgence") if cfg[p].get("enabled", True)]


def _start_dates(con):
    """Date each platform was first read: papers first seen that day were already on the profile."""
    return {r["platform"]: r["d"] for r in con.execute(
        "SELECT platform, MIN(substr(first_seen,1,10)) d FROM source_records GROUP BY platform")}


def _presence(con, cfg):
    """(platform, source_id) -> {platform: True/False} for the paper's group across platforms."""
    out = {}
    for c in con.execute("SELECT members_json, in_scopus, in_scholar, in_researgence FROM canonical"):
        where = {"scopus": c["in_scopus"] == "Available", "google_scholar": c["in_scholar"] == "Available",
                 "researgence": c["in_researgence"] == "Available"}
        for plat, sid in json.loads(c["members_json"]):
            out[(plat, sid)] = where
    return out


def window_changes(con, cfg, start, end):
    """Changes with start < date <= end. Returns lists of plain dicts."""
    en = enabled_platforms(cfg)
    st = _start_dates(con)
    pres = _presence(con, cfg)
    recs = {(r["platform"], r["source_id"]): dict(r) for r in con.execute("SELECT * FROM source_records")}

    def missing_on(plat, sid):
        w = pres.get((plat, sid), {})
        return [PL[p] for p in en if p != plat and not w.get(p)]

    new = []
    for (plat, sid), r in recs.items():
        d = r["first_seen"][:10]
        if start < d <= end and d != st.get(plat):
            new.append({"date": d, "platform": PL[plat], "title": r["title"], "venue": r["venue"], "year": r["year"],
                        "not_on": missing_on(plat, sid)})
    gone, back = [], []
    for t in con.execute("SELECT * FROM state_transitions WHERE substr(at,1,10)>? AND substr(at,1,10)<=? ORDER BY id",
                         (start, end)):
        r = recs.get((t["platform"], t["source_id"]), {})
        item = {"date": t["at"][:10], "platform": PL[t["platform"]], "title": r.get("title", ""), "venue": r.get("venue")}
        if t["to_state"] == "active":
            back.append(item)
        else:
            item["status"] = "Removed (confirmed)" if t["to_state"] == "missing_confirmed" else "Not found (rechecking)"
            gone.append(item)
    cites = []
    for c in con.execute("SELECT * FROM citation_snapshots WHERE run_date>? AND run_date<=? AND delta IS NOT NULL "
                         "AND delta!=0 ORDER BY run_date, platform", (start, end)):
        r = recs.get((c["platform"], c["source_id"]), {})
        cites.append({"date": c["run_date"], "platform": PL[c["platform"]], "title": r.get("title", ""),
                      "before": c["prev_citations"], "after": c["citations"], "change": c["delta"]})
    metrics = []
    for plat in en:
        for m, label in METRICS.items():
            a = con.execute("SELECT value, kind FROM metric_snapshots WHERE platform=? AND metric=? AND run_date<=? "
                            "ORDER BY run_date DESC, id DESC LIMIT 1", (plat, m, start)).fetchone()
            b = con.execute("SELECT value, kind FROM metric_snapshots WHERE platform=? AND metric=? AND run_date<=? "
                            "ORDER BY run_date DESC, id DESC LIMIT 1", (plat, m, end)).fetchone()
            if not b:
                continue
            if not a:   # history starts inside the window: compare with the first reading
                a = con.execute("SELECT value, kind FROM metric_snapshots WHERE platform=? AND metric=? "
                                "ORDER BY run_date, id LIMIT 1", (plat, m)).fetchone()
            same_kind = a["kind"] == b["kind"]
            metrics.append({"platform": PL[plat], "metric": label, "before": a["value"], "after": b["value"],
                            "change": (b["value"] - a["value"]) if same_kind else None})
    return {"new": sorted(new, key=lambda x: x["date"]), "gone": gone, "back": back, "cites": cites,
            "metrics": metrics}


def has_changes(ch):
    return bool(ch["new"] or ch["gone"] or ch["back"] or ch["cites"] or
                any(m["change"] for m in ch["metrics"]))


# ---------------------------------------------------------------- Excel (Friday report)

def _sheet(ws, headers, rows, widths):
    ws.append(headers)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions


def _d(s):
    return date.fromisoformat(s).strftime("%d-%m-%Y") if s else ""


def build(con, cfg, run_id, run_date, days=7):
    end = run_date
    start = (date.fromisoformat(run_date) - timedelta(days=days)).isoformat()
    ch = window_changes(con, cfg, start, end)
    en = enabled_platforms(cfg)
    wb = Workbook()

    # 1. Summary
    ws = wb.active
    ws.title = "Weekly summary"
    rows = [[m["platform"], m["metric"], m["before"], m["after"],
             m["change"] if m["change"] is not None else "not comparable"] for m in ch["metrics"]]
    _sheet(ws, ["Platform", "Measure", f"On {_d(start)}", f"On {_d(end)}", "Change"], rows, [18, 14, 14, 14, 16])
    for row in ws.iter_rows(min_row=2):
        v = row[4].value
        if isinstance(v, (int, float)) and v:
            row[4].fill = GREEN if v > 0 else RED
    r0 = ws.max_row + 2
    for i, (label, n) in enumerate([("Papers added", len(ch["new"])), ("Papers removed or not found", len(ch["gone"])),
                                    ("Papers back again", len(ch["back"])),
                                    ("Citations gained", sum(c["change"] for c in ch["cites"] if c["change"] > 0)),
                                    ("Citations lost", -sum(c["change"] for c in ch["cites"] if c["change"] < 0))]):
        ws.cell(row=r0 + i, column=1, value=label).font = Font(bold=True)
        ws.cell(row=r0 + i, column=2, value=n)

    # 2. Papers added / removed
    ws = wb.create_sheet("Papers added or removed")
    rows = [[_d(x["date"]), x["platform"], "Added", x["title"], x["venue"],
             ", ".join(x["not_on"]) if x["not_on"] else "All monitored platforms"] for x in ch["new"]]
    rows += [[_d(x["date"]), x["platform"], x["status"], x["title"], x["venue"], ""] for x in ch["gone"]]
    rows += [[_d(x["date"]), x["platform"], "Back again", x["title"], x["venue"], ""] for x in ch["back"]]
    if not rows:
        rows = [["", "", "No papers were added or removed this week.", "", "", ""]]
    _sheet(ws, ["Date", "Platform", "Change", "Title", "Journal / Conference", "Not yet listed on"], rows,
           [12, 15, 20, 60, 34, 26])
    for row in ws.iter_rows(min_row=2):
        row[2].fill = BLUE if row[2].value == "Added" else GREEN if row[2].value == "Back again" else \
            AMBER if (row[2].value or "").startswith("Not found") else RED if row[2].value else row[2].fill

    # 3. Citation changes by day
    ws = wb.create_sheet("Citation changes")
    rows = [[_d(c["date"]), c["platform"], c["title"], c["before"], c["after"], c["change"]] for c in ch["cites"]]
    if not rows:
        rows = [["", "", "No citation changes this week.", "", "", ""]]
    _sheet(ws, ["Date", "Platform", "Title", "Before", "After", "Change"], rows, [12, 15, 64, 9, 9, 9])
    for row in ws.iter_rows(min_row=2):
        if isinstance(row[5].value, int):
            row[5].fill = GREEN if row[5].value > 0 else RED

    # 4. Profile totals by day
    ws = wb.create_sheet("Totals by day")
    pivot = {}
    for r in con.execute("SELECT run_date, platform, metric, value FROM metric_snapshots WHERE run_date>? AND run_date<=? "
                         "ORDER BY id", (start, end)):
        if r["metric"] in METRICS:
            pivot.setdefault((r["run_date"], r["platform"]), {})[METRICS[r["metric"]]] = r["value"]
    rows = [[_d(d), PL[p], v.get("Papers", v.get("Records")), v.get("Citations"), v.get("h-index"), v.get("i10-index")]
            for (d, p), v in sorted(pivot.items())]
    _sheet(ws, ["Date", "Platform", "Papers", "Citations", "h-index", "i10-index"], rows, [12, 15, 9, 10, 9, 9])

    # 5. All publications: where listed and since when
    ws = wb.create_sheet("All publications")
    st = _start_dates(con)
    recs = {(r["platform"], r["source_id"]): dict(r) for r in con.execute("SELECT * FROM source_records")}
    rows = []
    for c in con.execute("SELECT * FROM canonical ORDER BY year DESC, title"):
        members = [recs[(p, s)] for p, s in json.loads(c["members_json"]) if (p, s) in recs]
        title = next((m["title"] for m in members if m["platform"] == "scopus"), c["title"])
        venue = next((m["venue"] for m in members if m["venue"]), None)
        row = [title, c["year"], venue, c["doi"]]
        for p in ("scopus", "google_scholar", "researgence"):
            if p not in en:
                row += ["Not connected", None]
                continue
            m = next((m for m in members if m["platform"] == p and m["state"] == "active"), None)
            if m:
                d = m["first_seen"][:10]
                row += [f"Listed since {_d(d)}" + (" (start)" if d == st.get(p) else ""), m["citations"]]
            elif p == "scopus" and (c["in_scopus"] or "").startswith("Not known"):
                row += ["Not known (via Researgence)", None]
            else:
                gone = next((m for m in members if m["platform"] == p and m["state"] != "superseded"), None)
                row += [f"Not found since {_d((gone['missing_since'] or '')[:10])}" if gone else "Not listed", None]
        rows.append(row)
    _sheet(ws, ["Title", "Year", "Journal / Conference", "DOI", "Scopus", "Scopus citations", "Google Scholar",
                "Scholar citations", "Researgence", "Researgence citations"], rows,
           [60, 7, 34, 24, 24, 10, 24, 10, 18, 10])
    for row in ws.iter_rows(min_row=2):
        for i in (4, 6, 8):
            v = row[i].value or ""
            if v.startswith("Listed"):
                row[i].fill = GREEN
            elif v.startswith(("Not listed", "Not found")):
                row[i].fill = RED

    name = (cfg["researcher"].get("display_name") or cfg["researcher"]["full_name"]).replace(".", "").replace(" ", "_")
    out = Path(cfg["paths"]["reports_dir"]) / f"Weekly_Report_{name}_{run_date}.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return str(out)

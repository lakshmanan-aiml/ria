"""Database & Excel Management Agent (A11) - the 23-sheet workbook of SRS section 17.
Generated entirely from the database; contains no secrets. Versioned file per run + 'latest' copy."""
import json
import shutil
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .analytics import PERIODS, latest_metrics, period_rows
from .reconcile import LABEL

GREEN = PatternFill("solid", fgColor="D1FADF")
RED = PatternFill("solid", fgColor="FEE4E2")
AMBER = PatternFill("solid", fgColor="FEF0C7")
GREY = PatternFill("solid", fgColor="EAECF0")
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F3A68")


def _table(ws, headers, rows, name, link_cols=(), delta_cols=(), status_col=None, widths=None):
    ws.append(headers)
    for r in rows:
        ws.append([("" if v is None else v) for v in r])
    for c in ws[1]:
        c.font, c.fill, c.alignment = HEAD, HEAD_FILL, Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"
    n = len(rows) + 1
    last = get_column_letter(len(headers))
    if rows:
        t = Table(displayName=name, ref=f"A1:{last}{n}")
        t.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
        ws.add_table(t)
    else:
        ws.auto_filter.ref = f"A1:{last}1"
    for i, h in enumerate(headers, 1):
        col = get_column_letter(i)
        w = (widths or {}).get(h) or min(60, max(10, len(h) + 2, *(len(str(r[i - 1] or ""))
                                                               for r in rows[:200]) if rows else [10]))
        ws.column_dimensions[col].width = w
        if h in link_cols:
            for row in range(2, n + 1):
                cell = ws[f"{col}{row}"]
                if isinstance(cell.value, str) and cell.value.startswith("http"):
                    cell.hyperlink, cell.style = cell.value, "Hyperlink"
        if h in delta_cols and rows:
            rng = f"{col}2:{col}{n}"
            ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
            ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=RED))
            ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=["0"], fill=GREY))
    if status_col and rows:
        col = get_column_letter(headers.index(status_col) + 1)
        rng = f"{col}2:{col}{n}"
        for text, fill in (("Missing", RED), ("pending", AMBER), ("Not Retrieved", AMBER),
                           ("Indeterminate", AMBER), ("Verified", GREEN), ("Available", GREEN), ("only", AMBER)):
            ws.conditional_formatting.add(rng, FormulaRule(formula=[f'ISNUMBER(SEARCH("{text}",{col}2))'], fill=fill))


def _q(con, sql, args=()):
    return [tuple(r) for r in con.execute(sql, args)]


def _records(con, platform, categories=None):
    sql = ("SELECT title, authors_json, doi, year, venue, doc_type, citations, state, first_seen, last_seen, url, "
           "source_id FROM source_records WHERE platform=?")
    args = [platform]
    if categories:
        sql += f" AND category IN ({','.join('?' * len(categories))})"
        args += categories
    out = []
    for r in con.execute(sql + " ORDER BY year DESC, title", args):
        authors = ", ".join(json.loads(r["authors_json"] or "[]"))
        state = {"active": "Available", "missing_pending": "Missing – verification pending",
                 "missing_confirmed": "Missing – confirmed after rechecks"}[r["state"]]
        out.append((r["title"], authors, r["doi"], r["year"], r["venue"], r["doc_type"], r["citations"], state,
                    r["first_seen"][:10], r["last_seen"][:10], r["url"], r["source_id"]))
    return out


REC_H = ["Title", "Authors", "DOI", "Year", "Venue", "Type", "Citations", "Status", "First Seen", "Last Seen",
         "Source Link", "Source ID"]


def _metric_history(con, platform):
    rows = _q(con, "SELECT run_date, metric, value, kind, observed_at FROM metric_snapshots WHERE platform=? "
                   "ORDER BY run_date, metric", (platform,))
    return rows


def _citation_history(con, platform):
    return _q(con, "SELECT c.run_date, s.title, c.citations, c.prev_citations, c.delta, c.observed_at, c.source_id "
                   "FROM citation_snapshots c LEFT JOIN source_records s ON s.platform=c.platform AND "
                   "s.source_id=c.source_id WHERE c.platform=? ORDER BY c.run_date DESC, s.title", (platform,))


def _period_sheet(wb, title, con, run_date, days, tname):
    ws = wb.create_sheet(title)
    rows, evs = period_rows(con, run_date, days)
    _table(ws, ["Platform", "Metric", "From Date", "From", "To Date", "To", "Change (calculated)", "Note"],
           [(LABEL.get(r["platform"], r["platform"]), r["metric"], r["from_date"], r["from"], r["to_date"], r["to"],
             r["change (calculated)"], r["note"]) for r in rows], tname, delta_cols=("Change (calculated)",))
    start = len(rows) + 4
    ws.cell(row=start, column=1, value=f"Events in last {days} days").font = Font(bold=True)
    ws.cell(row=start + 1, column=1, value="Event type").font = Font(bold=True)
    ws.cell(row=start + 1, column=2, value="Platform").font = Font(bold=True)
    ws.cell(row=start + 1, column=3, value="Count").font = Font(bold=True)
    for i, e in enumerate(evs):
        ws.cell(row=start + 2 + i, column=1, value=e["type"])
        ws.cell(row=start + 2 + i, column=2, value=LABEL.get(e["platform"], e["platform"]))
        ws.cell(row=start + 2 + i, column=3, value=e["n"])


def build(con, cfg, run_id, run_date):
    wb = Workbook()
    ws = wb.active
    ws.title = "Dashboard Summary"
    lm = latest_metrics(con)
    ps = {r["platform"]: dict(r) for r in con.execute("SELECT * FROM platform_status")}
    ws.append([f"Research Intelligence Agent – {cfg['researcher'].get('display_name') or cfg['researcher']['full_name']}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Report date {run_date} · run {run_id} · values are platform-reported unless marked calculated"])
    ws.append([])
    ws.append(["Platform", "Metric", "Latest Value", "Last Attempt", "Last Success", "Last Status"])
    for c in ws[4]:
        c.font, c.fill = HEAD, HEAD_FILL
    for p in ("scopus", "google_scholar", "researgence"):
        s = ps.get(p, {})
        for m, v in sorted(lm.get(p, {}).items()):
            ws.append([LABEL[p], m, v, s.get("last_attempt"), s.get("last_success"), s.get("last_status")])
    r0 = ws.max_row + 2
    ws.cell(row=r0, column=1, value="Reconciliation status").font = Font(bold=True)
    for i, (st, n) in enumerate(_q(con, "SELECT status, COUNT(*) FROM canonical GROUP BY status ORDER BY 2 DESC")):
        ws.cell(row=r0 + 1 + i, column=1, value=st)
        ws.cell(row=r0 + 1 + i, column=2, value=n)
    r1 = ws.max_row + 2
    ws.cell(row=r1, column=1, value="Latest changes (this run)").font = Font(bold=True)
    for i, (sev, typ, msg) in enumerate(_q(con, "SELECT severity, type, message FROM events WHERE run_id=? "
                                                "ORDER BY CASE severity WHEN 'High' THEN 0 WHEN 'Operational' THEN 1 "
                                                "WHEN 'Medium' THEN 2 ELSE 3 END LIMIT 40", (run_id,))):
        ws.cell(row=r1 + 1 + i, column=1, value=sev)
        ws.cell(row=r1 + 1 + i, column=2, value=typ)
        ws.cell(row=r1 + 1 + i, column=3, value=msg)
    for col, w in zip("ABCDEF", (22, 30, 70, 26, 26, 22)):
        ws.column_dimensions[col].width = w
    # citation trend chart (hidden helper data in columns H..K)
    dates = [d for (d,) in _q(con, "SELECT DISTINCT run_date FROM metric_snapshots ORDER BY run_date")]
    ws["H4"], ws["I4"], ws["J4"] = "Date", "Scopus citations", "Scholar citations"
    for i, d in enumerate(dates):
        ws.cell(row=5 + i, column=8, value=d)
        for j, p in enumerate(("scopus", "google_scholar")):
            v = con.execute("SELECT value FROM metric_snapshots WHERE platform=? AND metric='total_citations' AND "
                            "run_date=? ORDER BY id DESC LIMIT 1", (p, d)).fetchone()
            ws.cell(row=5 + i, column=9 + j, value=v["value"] if v else None)
    if dates:
        ch = LineChart()
        ch.title, ch.y_axis.title, ch.height, ch.width = "Total citations by platform", "Citations", 7.5, 16
        ch.add_data(Reference(ws, min_col=9, max_col=10, min_row=4, max_row=4 + len(dates)), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=8, min_row=5, max_row=4 + len(dates)))
        ws.add_chart(ch, "H" + str(6 + len(dates)))

    # 2-5 Scopus
    _table(wb.create_sheet("Scopus Profile"), ["Date", "Metric", "Value", "Kind", "Observed At"],
           _metric_history(con, "scopus"), "ScopusProfile")
    _table(wb.create_sheet("Scopus Publications"), REC_H, _records(con, "scopus"), "ScopusPubs",
           link_cols=("Source Link",), status_col="Status")
    _table(wb.create_sheet("Scopus Citation History"),
           ["Date", "Title", "Citations", "Previous", "Delta", "Observed At", "Source ID"],
           _citation_history(con, "scopus"), "ScopusCites", delta_cols=("Delta",))
    dups = _q(con, "SELECT run_date, author_id, name, affiliation, doc_count, confidence, score, supporting, "
                   "conflicting, url FROM dup_candidates WHERE run_id=(SELECT MAX(run_id) FROM dup_candidates "
                   "WHERE run_date=(SELECT MAX(run_date) FROM dup_candidates)) ORDER BY score DESC")
    dups = [d[:7] + ("; ".join(json.loads(d[7])), "; ".join(json.loads(d[8])), d[9]) for d in dups]
    _table(wb.create_sheet("Scopus Duplicate Profiles"),
           ["Date", "Author ID", "Name", "Affiliation", "Documents", "Confidence", "Score", "Supporting Evidence",
            "Conflicting Evidence", "Profile Link"], dups, "ScopusDups", link_cols=("Profile Link",))
    # 6-8 Scholar
    _table(wb.create_sheet("Google Scholar Profile"), ["Date", "Metric", "Value", "Kind", "Observed At"],
           _metric_history(con, "google_scholar"), "ScholarProfile")
    _table(wb.create_sheet("Google Scholar Publications"), REC_H, _records(con, "google_scholar"), "ScholarPubs",
           link_cols=("Source Link",), status_col="Status")
    _table(wb.create_sheet("Google Scholar Citation History"),
           ["Date", "Title", "Citations", "Previous", "Delta", "Observed At", "Source ID"],
           _citation_history(con, "google_scholar"), "ScholarCites", delta_cols=("Delta",))
    # 9-13 Researgence
    _table(wb.create_sheet("Researgence Summary"), ["Date", "Metric", "Value", "Kind", "Observed At"],
           _metric_history(con, "researgence"), "RGSummary")
    for sheet, cats, tn in (("Researgence Journals", ["journal"], "RGJ"),
                            ("Researgence Conferences", ["conference"], "RGC"),
                            ("Researgence Book Chapters", ["book_chapter", "book"], "RGB"),
                            ("Researgence Patents", ["patent"], "RGP")):
        _table(wb.create_sheet(sheet), REC_H, _records(con, "researgence", cats), tn,
               link_cols=("Source Link",), status_col="Status")
    # 14-16 reconciliation
    can = _q(con, "SELECT title, doi, authors, year, category, in_scopus, in_scholar, in_researgence, status, "
                  "confidence, match_category, evidence, first_detected, last_detected, next_action FROM canonical "
                  "ORDER BY status, year DESC")
    can = [r[:12] + (r[12][:10], r[13][:10], r[14]) for r in can]
    _table(wb.create_sheet("Cross-Platform Comparison"),
           ["Title", "DOI", "Authors", "Year", "Category", "Scopus", "Google Scholar", "Researgence", "Status",
            "Match Confidence", "Match Category", "Match Evidence", "First Detected", "Last Detected", "Next Action"],
           can, "Recon", status_col="Status")
    ws_r = wb["Cross-Platform Comparison"]
    for col in "FGH":
        rng = f"{col}2:{col}{len(can) + 1}"
        ws_r.conditional_formatting.add(rng, FormulaRule(formula=[f'{col}2="Available"'], fill=GREEN))
        ws_r.conditional_formatting.add(rng, FormulaRule(formula=[f'{col}2="Missing"'], fill=RED))
        ws_r.conditional_formatting.add(rng, FormulaRule(formula=[f'{col}2="Not Retrieved"'], fill=AMBER))
    pm = _q(con, "SELECT platform_a, title_a, platform_b, title_b, score, category, evidence FROM possible_matches "
                 "WHERE run_id=?", (run_id,))
    missing = [r for r in can if r[8] not in ("Verified across all three",)]
    ws_m = wb.create_sheet("Missing Publications")
    _table(ws_m, ["Title", "DOI", "Authors", "Year", "Category", "Scopus", "Google Scholar", "Researgence", "Status",
                  "Match Confidence", "Match Category", "Match Evidence", "First Detected", "Last Detected",
                  "Next Action"], missing, "Missing", status_col="Status")
    r0 = ws_m.max_row + 3
    ws_m.cell(row=r0, column=1, value="Possible matches NOT merged – please review").font = Font(bold=True)
    for i, h in enumerate(["Platform A", "Title A", "Platform B", "Title B", "Score", "Category", "Evidence"], 1):
        ws_m.cell(row=r0 + 1, column=i, value=h).font = Font(bold=True)
    for k, r in enumerate(pm):
        for i, v in enumerate(r, 1):
            ws_m.cell(row=r0 + 2 + k, column=i, value=LABEL.get(v, v) if i in (1, 3) else v)
    removed = _q(con, "SELECT s.platform, s.title, s.doi, s.year, s.state, s.missing_since, s.miss_count, s.last_seen, "
                      "s.url FROM source_records s WHERE s.state!='active' ORDER BY s.missing_since")
    removed = [(LABEL[r[0]],) + r[1:5] + ((r[5] or "")[:10], r[6], (r[7] or "")[:10], r[8]) for r in removed]
    _table(wb.create_sheet("Removed Publications"),
           ["Platform", "Title", "DOI", "Year", "State", "Missing Since", "Rechecks Absent", "Last Seen", "Source Link"],
           removed, "Removed", link_cols=("Source Link",), status_col="State")
    # 17 daily changes, 18-22 periods, 23 full history
    daily = _q(con, "SELECT run_date, severity, type, platform, message, ref FROM events WHERE run_date>=? "
                    "ORDER BY run_date DESC, id", ((date.fromisoformat(run_date) - timedelta(days=31)).isoformat(),))
    daily = [(d[0], d[1], d[2], LABEL.get(d[3], d[3]), d[4], d[5]) for d in daily]
    _table(wb.create_sheet("Daily Changes"), ["Date", "Severity", "Type", "Platform", "Change", "Reference"], daily,
           "Daily", status_col="Severity")
    for (title, days), tn in zip(PERIODS.items(), ("Wk", "Mo", "Q3", "H6", "Yr")):
        _period_sheet(wb, f"{title} Analytics", con, run_date, days, f"P{tn}")
    hist = _q(con, "SELECT e.created_at, e.run_id, e.severity, e.type, e.platform, e.ref, e.message, e.evidence "
                   "FROM events e ORDER BY e.id DESC")
    hist = [(h[0], h[1], h[2], h[3], LABEL.get(h[4], h[4]), h[5], h[6], h[7]) for h in hist]
    _table(wb.create_sheet("Complete Change History"),
           ["Timestamp", "Run ID", "Severity", "Type", "Platform", "Reference", "Change", "Evidence"], hist, "History")

    out_dir = Path(cfg["paths"]["reports_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"RIA_Report_{run_date}.xlsx"
    tmp = path.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    tmp.replace(path)                                    # atomic: last good workbook is never half-written
    shutil.copyfile(path, out_dir / "RIA_Report_latest.xlsx")
    return str(path)

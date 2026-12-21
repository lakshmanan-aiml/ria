"""Readable HTML dashboard (A13), generated from the database after every run.
One self-contained file: opens offline, in Streamlit (link), or as an email attachment."""
import base64
import html
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from urllib.parse import quote

from .matching import norm_title
from .sjr import SJR

SCOPUS_FEEDBACK = "https://www.scopus.com/feedback/author/home.uri"


def _link(url, text):
    return f'<a class="go" href="{E(url)}" target="_blank" rel="noopener">{E(text)}</a>' if url else ""


def _scopus_search(title):
    return ("https://www.scopus.com/results/results.uri?src=s&sot=b&sdt=b&s="
            + quote(f'TITLE("{" ".join(title.split())[:200]}")'))

E = html.escape
TYPES = {"journal": "Journal", "conference": "Conference", "book_chapter": "Book chapter",
         "book": "Book", "patent": "Patent"}


def _type_of(plat, rec):
    """Journal / Conference / Book chapter / Patent from the best available source."""
    raw = json.loads(rec.get("raw_json") or "{}")
    if plat == "scopus":
        agg = (raw.get("prism:aggregationType") or "").lower()
        if "chapter" in (rec.get("doc_type") or "").lower():
            return "book_chapter"
        if "conference" in agg:
            return "conference"
        if "book" in agg:
            return "book_chapter"
        return "journal"
    if plat == "researgence" and rec.get("category") in TYPES:
        return rec["category"]
    v = (rec.get("venue") or "").lower()
    if not v:
        return None
    if "patent" in v:
        return "patent"
    if "chapter" in v or " book" in f" {v}" or "lecture notes" in v:
        return "book_chapter"
    if any(k in v for k in ("conference", "symposium", "congress", "proceedings")) \
            and "institution of mechanical engineers" not in v and "proceedings of the royal" not in v:
        return "conference"
    return "journal"


def _photo_html(cfg, name):
    root = Path(__file__).resolve().parent.parent
    names = [cfg["researcher"].get("photo")] if cfg["researcher"].get("photo") else \
        ["assets/photo.jpg", "assets/photo.jpeg", "assets/photo.png"]
    f = next((Path(n) if Path(n).is_absolute() else root / n for n in names
              if (Path(n) if Path(n).is_absolute() else root / n).exists()), None)
    if f:
        mime = "image/jpeg" if f.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        return f'<img class="ph" src="data:{mime};base64,{base64.b64encode(f.read_bytes()).decode()}" alt="">'
    ini = "".join(w[0] for w in name.replace("Dr.", "").split()[:2]).upper()
    return f'<span class="ph ini">{E(ini)}</span>'


PL = {"scopus": "Scopus", "google_scholar": "Google Scholar", "researgence": "Researgence"}


def _fmt_date(d):
    try:
        return datetime.fromisoformat(d[:19]).strftime("%d %b %Y")
    except Exception:  # noqa: BLE001
        return d or "–"


def _fmt_dt(d):
    try:
        return datetime.fromisoformat(d[:19]).strftime("%d %b %Y, %I:%M %p")
    except Exception:  # noqa: BLE001
        return d or "never"


def _metric(con, plat, m, on_or_before=None):
    sql, a = "SELECT value, run_date, kind FROM metric_snapshots WHERE platform=? AND metric=?", [plat, m]
    if on_or_before:
        sql += " AND run_date<=?"
        a.append(on_or_before)
    r = con.execute(sql + " ORDER BY run_date DESC, id DESC LIMIT 1", a).fetchone()
    return (r["value"], r["run_date"], r["kind"]) if r else (None, None, None)


def _first(con, plat, m):
    r = con.execute("SELECT value, run_date FROM metric_snapshots WHERE platform=? AND metric=? ORDER BY run_date, id LIMIT 1",
                    (plat, m)).fetchone()
    return (r["value"], r["run_date"]) if r else (None, None)


def _delta_html(cur, old, since):
    if cur is None or old is None:
        return ""
    d = cur - old
    if d == 0:
        return f'<span class="chg flat">no change since {since}</span>'
    cls = "up" if d > 0 else "down"
    return f'<span class="chg {cls}">{"+" if d > 0 else "−"}{abs(d):g} since {since}</span>'


def _bar_svg(rows, w=520, h=190):
    """Papers per year, stacked: in Scopus vs only elsewhere."""
    if not rows:
        return '<p class="empty">No dated papers yet.</p>'
    years = sorted(rows)
    mx = max(a + b for a, b in rows.values())
    pad_l, pad_b, top = 28, 26, 12
    bw = (w - pad_l) / len(years)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Papers per year">']
    for t in range(0, mx + 1, max(1, mx // 4 or 1)):
        y = h - pad_b - (h - pad_b - top) * t / mx
        out.append(f'<line x1="{pad_l}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>'
                   f'<text x="{pad_l - 6}" y="{y + 4:.1f}" class="ax" text-anchor="end">{t}</text>')
    for i, yr in enumerate(years):
        a, b = rows[yr]
        x = pad_l + i * bw + bw * 0.18
        bwid = bw * 0.64
        ha = (h - pad_b - top) * a / mx
        hb = (h - pad_b - top) * b / mx
        y0 = h - pad_b
        out.append(f'<rect x="{x:.1f}" y="{y0 - ha:.1f}" width="{bwid:.1f}" height="{ha:.1f}" class="b-sc"><title>{yr}: {a} in Scopus</title></rect>')
        out.append(f'<rect x="{x:.1f}" y="{y0 - ha - hb:.1f}" width="{bwid:.1f}" height="{hb:.1f}" class="b-gs"><title>{yr}: {b} only in Google Scholar</title></rect>')
        out.append(f'<text x="{x + bwid / 2:.1f}" y="{h - 8}" class="ax" text-anchor="middle">{yr}</text>')
    out.append("</svg>")
    return "".join(out)


def _line_svg(series, w=520, h=190):
    """Total citations over time, one line per platform."""
    dates = sorted({d for s in series.values() for d, _ in s})
    if len(dates) < 2:
        return ('<p class="empty">The citation trend appears here once the agent has run on two or more days. '
                'Today is the starting point.</p>')
    vals = [v for s in series.values() for _, v in s]
    lo, hi = min(vals), max(vals)
    lo, hi = lo - (hi - lo) * 0.1 - 1, hi + (hi - lo) * 0.1 + 1
    pad_l, pad_b, top = 36, 26, 12
    X = lambda d: pad_l + (w - pad_l - 8) * dates.index(d) / (len(dates) - 1)
    Y = lambda v: h - pad_b - (h - pad_b - top) * (v - lo) / (hi - lo)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Citations over time">']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        out.append(f'<line x1="{pad_l}" x2="{w}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="grid"/>'
                   f'<text x="{pad_l - 6}" y="{Y(v) + 4:.1f}" class="ax" text-anchor="end">{v:.0f}</text>')
    step = max(1, len(dates) // 6)
    for d in dates[::step]:
        out.append(f'<text x="{X(d):.1f}" y="{h - 8}" class="ax" text-anchor="middle">{datetime.fromisoformat(d).strftime("%d %b")}</text>')
    for plat, s in series.items():
        if not s:
            continue
        cls = "l-sc" if plat == "scopus" else "l-gs"
        pts = " ".join(f"{X(d):.1f},{Y(v):.1f}" for d, v in s)
        out.append(f'<polyline points="{pts}" class="{cls}"/>')
        d, v = s[-1]
        out.append(f'<circle cx="{X(d):.1f}" cy="{Y(v):.1f}" r="3.5" class="{cls}-dot"/>'
                   f'<text x="{X(d) - 6:.1f}" y="{Y(v) - 8:.1f}" class="lbl" text-anchor="end">{PL[plat]} {v:.0f}</text>')
    out.append("</svg>")
    return "".join(out)


def _clip(t, n):
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _attention(con, run_id, cfg, dup_titles=None):
    items = []
    ps = {r["platform"]: dict(r) for r in con.execute("SELECT * FROM platform_status")}
    for p, s in ps.items():
        if not cfg.get(p, {}).get("enabled", True):
            continue
        if s["last_status"] == "reauthorization_required":
            items.append(("urgent", f"{PL[p]} could not be read",
                          f"The key or login for {PL[p]} was refused. Numbers shown are from {_fmt_date(s['last_success'])}.",
                          "Check the key in your settings, or connect to the DSU network."))
        elif s["last_status"] == "failed":
            items.append(("urgent", f"{PL[p]} could not be read today",
                          f"{s['last_message'] or ''} Numbers shown are from {_fmt_date(s['last_success'])}.",
                          "Nothing to do unless this repeats tomorrow."))
        elif s["last_message"] and "calculated" in (s["last_message"] or ""):
            items.append(("info", "Scopus totals were calculated today",
                          "Scopus did not share its profile totals on this network, so documents, citations and h-index "
                          "were counted from your paper list.", "Ask the DSU library for the Scopus institutional token."))
    for r in con.execute("SELECT * FROM dup_candidates WHERE run_id=? AND confidence IN ('High','Medium')", (run_id,)):
        items.append(("urgent", f"Possible second Scopus profile: {r['name']}",
                      f"{r['doc_count']} papers at {r['affiliation']}. Evidence: {'; '.join(json.loads(r['supporting'])[:3])}.",
                      f'<a href="{E(r["url"])}" target="_blank" rel="noopener">Open the profile</a> and, if it is yours, '
                      "request a merge through Scopus author feedback. "
                      + _link(SCOPUS_FEEDBACK, "Open Scopus author feedback")))
    for r in con.execute("SELECT platform, title, missing_since, state FROM source_records WHERE state!='active'"):
        if r["state"] == "missing_confirmed":
            items.append(("urgent", f"Paper no longer on {PL[r['platform']]}",
                          f"“{r['title']}” has been missing since {_fmt_date(r['missing_since'])}.",
                          f"Check your {PL[r['platform']]} profile and restore it if it was removed by mistake. "
                          + _link(cfg[r["platform"]].get("profile_url"), f"Open {PL[r['platform']]} profile")
                          + (_link(SCOPUS_FEEDBACK, "Scopus author feedback") if r["platform"] == "scopus" else "")))
        else:
            items.append(("watch", f"Paper not found on {PL[r['platform']]} today",
                          f"“{r['title']}” did not appear today. The agent will recheck before raising an alert.",
                          "No action yet."))
    for r in con.execute("SELECT * FROM possible_matches WHERE run_id=(SELECT MAX(run_id) FROM possible_matches) "
                         "AND score>=?", (cfg["matching"]["medium_threshold"],)):
        if r["platform_a"] != r["platform_b"]:
            gs = r["title_b"] if r["platform_b"] == "google_scholar" else r["title_a"]
            other = r["title_a"] if gs == r["title_b"] else r["title_b"]
            if dup_titles is not None:
                dup_titles.add(gs)
            items.append(("tidy", "Google Scholar has a duplicate entry",
                          f"“{_clip(gs, 150)}” looks like a badly formatted copy of “{_clip(other, 120)}”.",
                          "In Google Scholar, tick both entries and choose Merge. "
                          + _link(cfg["google_scholar"].get("profile_url"), "Open Google Scholar profile")))
    return items


def build(con, cfg, run_id, run_date):
    r = cfg["researcher"]
    enabled = [p for p in ("scopus", "google_scholar", "researgence") if cfg[p].get("enabled", True)]
    ps = {x["platform"]: dict(x) for x in con.execute("SELECT * FROM platform_status")}
    week_ago = (date.fromisoformat(run_date) - timedelta(days=7)).isoformat()

    # ---------- headline numbers
    def block(p, metrics):
        cells = []
        for m, label in metrics:
            cur, _, kind = _metric(con, p, m)
            old, od, _ = _metric(con, p, m, week_ago)
            since = "last week"
            if old is None:
                old, od = _first(con, p, m)
                since = _fmt_date(od) if od and od != run_date else None
            chg = _delta_html(cur, old, since) if since else ""
            note = ' <span class="calc" title="Counted from the paper list">counted</span>' if kind == "calculated" else ""
            cells.append(f'<div class="num"><b>{"–" if cur is None else f"{cur:g}"}</b><span>{label}{note}</span>{chg}</div>')
        s = ps.get(p, {})
        ok = s.get("last_status") in ("success", "partial")
        state = ("Read today" if ok and (s.get("last_success") or "")[:10] == run_date else
                 f"Last read {_fmt_date(s.get('last_success'))}" if s.get("last_success") else "Not read yet")
        url = cfg[p].get("profile_url", "#")
        first = not con.execute("SELECT 1 FROM metric_snapshots WHERE platform=? AND run_date<? LIMIT 1",
                                (p, run_date)).fetchone()
        foot = '<p class="first">Today is the first reading. Changes show from the next check.</p>' if first else ""
        if p == "scopus" and (s.get("last_message") or "").startswith("Scopus profile read in your browser"):
            state = state.replace("Read today", "Read today from your Scopus profile")
        if p == "scopus" and (s.get("last_message") or "").startswith("Scopus document list via ORCID"):
            state = state.replace("Read today", "Read today via ORCID")
            no_cites = "not available" in (s.get("last_message") or "")
            foot += ('<p class="first">Scopus refuses off-campus requests without an institutional token, so the '
                     'list of your Scopus documents is read from your ORCID record, where Scopus itself sends it. '
                     + ("Scopus citation counts were not available today. " if no_cites else
                        "Citation counts come from Elsevier for each document. ")
                     + 'Totals are counted from that list and can differ slightly from your Scopus profile page.</p>')
        if p == "scopus" and (s.get("last_message") or "").startswith("Scopus data via Researgence"):
            state = state.replace("Read today", "Read today via Researgence")
            foot += ('<p class="first">Scopus refuses off-campus requests without an institutional token, so these '
                     'numbers come from the Scopus data Researgence keeps. Its citation counts can lag '
                     'scopus.com. Add the institutional token (ELSEVIER_INSTTOKEN) for live Scopus data.</p>')
        return (f'<section class="src src-{p}"><header><h3>{PL[p]}</h3>'
                f'<span class="state {"ok" if ok else "bad"}">{state}</span>'
                f'<a class="open" href="{E(url)}" target="_blank" rel="noopener">Open profile</a></header>'
                f'<div class="nums">{"".join(cells)}</div>{foot}</section>')

    blocks = []
    if "scopus" in enabled:
        blocks.append(block("scopus", [("total_documents", "papers"), ("total_citations", "citations"),
                                       ("h_index", "h-index")]))
    if "google_scholar" in enabled:
        blocks.append(block("google_scholar", [("total_publications", "papers"), ("total_citations", "citations"),
                                               ("h_index", "h-index"), ("i10_index", "i10-index")]))
    if "researgence" in enabled:
        blocks.append(block("researgence", [("total_records", "records"), ("journal_count", "journals"),
                                            ("conference_count", "conferences"), ("patent_count", "patents")]))
    else:
        blocks.append('<section class="src src-researgence off"><header><h3>Researgence</h3>'
                      '<span class="state bad">Not connected</span></header>'
                      '<p class="first">Researgence is not connected yet, so its column shows a dash.</p></section>')

    # ---------- one row per paper: where it is listed and since when
    recs = {(x["platform"], x["source_id"]): dict(x) for x in con.execute("SELECT * FROM source_records")}
    start = {x["platform"]: x["d"] for x in con.execute(
        "SELECT platform, MIN(substr(first_seen,1,10)) d FROM source_records GROUP BY platform")}

    def cites_at(plat, sid, d):
        x = con.execute("SELECT citations FROM citation_snapshots WHERE platform=? AND source_id=? AND run_date<=? "
                        "ORDER BY run_date DESC, id DESC LIMIT 1", (plat, sid, d)).fetchone()
        return x["citations"] if x else None

    cols = ("scopus", "google_scholar", "researgence")
    sjr = SJR()
    papers = []
    for c in con.execute("SELECT * FROM canonical"):
        members = json.loads(c["members_json"])
        cell, sort_new, missing, title, venue, maxc = {}, "", 0, c["title"], None, 0
        kinds, quart, issns, venues = {}, None, [], []
        for p in cols:
            mine = [recs[(pl, sid)] for pl, sid in members if pl == p and (pl, sid) in recs
                    and recs[(pl, sid)]["state"] != "superseded"]
            if p not in enabled:
                cell[p] = '<td><span class="pill na">Not connected</span></td>'
                continue
            act = [m for m in mine if m["state"] == "active"]
            if act:
                m = act[0]
                kinds[p] = _type_of(p, m)
                raw = json.loads(m.get("raw_json") or "{}")
                issns += [raw.get("prism:issn"), raw.get("prism:eIssn")]
                venues.append(m["venue"])
                d = m["first_seen"][:10]
                if p == "scopus":
                    title = m["title"]
                venue = venue or m["venue"]
                is_start = d == start.get(p)
                sort_new = max(sort_new, "" if is_start else d)
                when = f"{_fmt_date(d)} (start)" if is_start else f"Added {_fmt_date(d)}"
                cit = ""
                if m["citations"] is not None:
                    wk = cites_at(p, m["source_id"], week_ago)
                    chg = m["citations"] - wk if wk is not None else 0
                    cit = f'<small>{m["citations"]} citation{"" if m["citations"] == 1 else "s"}' + (
                        f' <b class="{"up" if chg > 0 else "down"}">{chg:+d} this week</b>' if chg else "") + "</small>"
                maxc = max(maxc, m["citations"] or 0)
                cell[p] = f'<td><span class="pill ok">✓ {when}</span>{cit}</td>'
            elif mine and mine[0]["state"] == "missing_pending":
                missing += 1
                cell[p] = (f'<td><span class="pill warn">⚠ Not found {_fmt_date(mine[0]["missing_since"])}</span>'
                           f'<small>being rechecked</small></td>')
            elif mine:
                missing += 1
                cell[p] = f'<td><span class="pill no">✗ Removed {_fmt_date(mine[0]["missing_since"])}</span></td>'
            elif p == "scopus" and (c["in_scopus"] or "").startswith("Not known"):
                cell[p] = ('<td><span class="pill na">? Not known</span>'
                           '<small>not in Researgence&#39;s Scopus list</small></td>')
            else:
                missing += 1
                cell[p] = '<td><span class="pill no">✗ Not listed</span></td>'
        kind = kinds.get("scopus") or kinds.get("researgence") or kinds.get("google_scholar")
        for vv in venues:
            quart = quart or sjr.lookup(issns, vv)
        qo = {k.lower(): v for k, v in (cfg.get("quartiles") or {}).items()}
        quart = qo.get((venue or "").lower(), quart)
        if kind != "journal":
            quart = None
        papers.append(dict(title=title, venue=venue, year=c["year"], cell=cell, new=sort_new, missing=missing,
                           cites=maxc, kind=kind, quart=quart))
    papers.sort(key=lambda x: (-(x["year"] or 0), x["title"].lower()))          # newest first
    week_start = week_ago
    rows = []
    for p in papers:
        tag = "new" if p["new"] and p["new"] > week_start else ""
        rows.append(f'<tr data-q="{E(norm_title(p["title"] + " " + (p["venue"] or "")))}" '
                    f'data-m="{p["missing"]}" data-n="{1 if tag else 0}" data-y="{p["year"] or 0}" '
                    f'data-a="{p["new"].replace("-", "") or 0}" data-c="{p["cites"]}" data-t="{E(p["title"].lower())}">'
                    f'<td class="sn"></td>'
                    f'<td class="t">{E(p["title"])}{"<em class=new>new</em>" if tag else ""}'
                    f'<small>{E(p["venue"] or "")}{"" if not p["year"] or str(p["year"]) in (p["venue"] or "") else (", " if p["venue"] else "") + str(p["year"])}</small></td>'
                    + f'<td class="ty">{TYPES.get(p["kind"], "–")}</td>'
                    + (f'<td class="qu"><span class="q q{p["quart"][1]}">{p["quart"]}</span></td>' if p["quart"]
                       else '<td class="qu"><span class="q-none">–</span></td>')
                    + "".join(p["cell"][k] for k in cols) + "</tr>")
    n_all = sum(1 for p in papers if p["missing"] == 0)
    n_miss = sum(1 for p in papers if p["missing"] > 0)
    plats = " and ".join(PL[p] for p in enabled)
    lead = (f"{len(papers)} papers tracked: {n_all} listed on {'both ' if len(enabled) == 2 else 'all of '}"
            f"{plats}" + (f", {n_miss} missing on at least one." if n_miss else "."))
    both_label = f"Listed on {'both' if len(enabled) == 2 else 'all'} platforms"

    last_run = con.execute("SELECT finished_at, started_at FROM runs WHERE run_id=?", (run_id,)).fetchone()
    updated = _fmt_dt((last_run["finished_at"] or last_run["started_at"]) if last_run else run_date)

    doc = TEMPLATE.format(
        qnote=E(f"Quartile = SJR best quartile from scimagojr.com ({sjr.year or 'latest'} file); \"–\" for conferences, "
                 "book chapters, patents and journals not ranked by SJR" if sjr else
                 "Quartile: add the SJR file from scimagojr.com to the data/sjr folder to fill this column"),
        photo=_photo_html(cfg, r.get("display_name") or r["full_name"]),
        name=E(r.get("display_name") or r["full_name"]), when=E(cfg.get("schedule_text") or "Checked automatically " + cfg.get("schedule_label", "every day at 10 AM")),
        sub=E(", ".join(x for x in (r.get("department"), r.get("institution")) if x)), updated=updated,
        lead=E(lead), blocks="".join(blocks), rows="".join(rows), n=len(papers), n_all=n_all, n_miss=n_miss,
        both_label=both_label)
    out = Path(cfg["paths"]["reports_dir"]) / "dashboard.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return str(out)


TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Research profile – {name}</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-sans@5/400.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-sans@5/600.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/source-serif-4@5/400.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/source-serif-4@5/600.css">
<style>
:root{{--bg:#F3F5FB;--paper:#FFFFFF;--ink:#1E2340;--muted:#5D6485;--rule:#E3E6F2;
--sc:#1D6FA5;--gs:#E08A00;--red:#DC2626;--amber:#D97706;--green:#16A34A;--purple:#7C3AED;--pink:#DB2777;--teal:#0F9488;
--sans:"IBM Plex Sans",system-ui,sans-serif;--serif:"Source Serif 4",Georgia,serif}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--sans)}}
a{{color:inherit}} a:focus-visible,input:focus-visible,select:focus-visible{{outline:3px solid #A5B4FC;outline-offset:2px}}
.hero{{background:linear-gradient(120deg,#312E81 0%,#1D4ED8 45%,#0F9488 100%);color:#fff}}
.hero .in{{max-width:1120px;margin:0 auto;padding:30px 24px 84px;display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;align-items:flex-end}}
.hero h1{{font:600 32px/1.15 var(--serif);margin:0}}
.hero p{{margin:6px 0 0;color:#DDE3FF}}
.hero .upd{{font-size:13px;color:#DDE3FF;text-align:right}}
.wrap{{max-width:1120px;margin:-60px auto 0;padding:0 24px 40px}}
.lead{{background:var(--paper);border-left:6px solid var(--purple);font:400 22px/1.4 var(--serif);margin:0 0 20px;padding:18px 22px;box-shadow:0 6px 20px rgba(49,46,129,.12);border-radius:8px}}
.sources{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}}
.src{{background:var(--tint);border-radius:10px;padding:16px 18px 18px;border:1px solid var(--edge)}}
.src-scopus{{--c:var(--sc);--tint:#EAF4FB;--edge:#BFDDF0}} .src-google_scholar{{--c:var(--gs);--tint:#FFF5E1;--edge:#F6D9A0}}
.src header{{display:flex;align-items:center;gap:10px}}
.src h3{{margin:0;font-size:17px;color:var(--c)}}
.state{{font-size:12px;padding:2px 9px;border-radius:12px;font-weight:600}}
.state.ok{{background:#DCFCE7;color:#15803D}} .state.bad{{background:#FEE2E2;color:var(--red)}}
.open{{margin-left:auto;font-size:13px;font-weight:600;color:var(--c);background:#fff;padding:3px 10px;border-radius:14px;text-decoration:none;border:1px solid var(--edge)}}
.nums{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:14px}}
.num{{background:#fff;border-radius:8px;padding:10px 12px;border-top:4px solid var(--k)}}
.num:nth-child(1){{--k:#2563EB}} .num:nth-child(2){{--k:var(--green)}} .num:nth-child(3){{--k:var(--purple)}} .num:nth-child(4){{--k:var(--pink)}}
.num b{{display:block;font:600 32px/1.05 var(--sans);color:var(--k);font-variant-numeric:tabular-nums}}
.num span{{font-size:13px;color:var(--muted)}}
.calc{{font-size:11px;border:1px solid var(--rule);padding:0 5px;border-radius:8px;margin-left:4px}}
.first{{margin:12px 0 0;font-size:13px;color:var(--muted)}}
.chg{{display:block;font-size:12.5px;margin-top:2px;font-weight:600}}
.chg.up{{color:var(--green)}} .chg.down{{color:var(--red)}} .chg.flat{{color:#9AA0B8;font-weight:400}}
h2{{font:600 21px/1.3 var(--serif);margin:36px 0 12px;display:flex;align-items:center;gap:10px}}
h2::before{{content:"";width:8px;height:22px;border-radius:4px;background:var(--h,var(--purple))}}
h2.h-att{{--h:var(--pink)}} h2.h-pap{{--h:#2563EB}}
h2 small{{font:400 14px var(--sans);color:var(--muted)}}
.att{{list-style:none;margin:0;padding:0;display:grid;gap:10px}}
.att>li{{display:grid;grid-template-columns:96px 1fr;gap:14px;padding:14px 18px;border-radius:10px;background:var(--t);border-left:6px solid var(--a)}}
.a-urgent{{--a:var(--red);--t:#FEF2F2}} .a-watch{{--a:var(--amber);--t:#FFFBEB}} .a-tidy{{--a:var(--gs);--t:#FFF7E6}}
.a-info{{--a:var(--sc);--t:#EFF6FF}} .a-ok{{--a:var(--green);--t:#F0FDF4}}
.att p{{margin:3px 0 0;color:var(--muted)}} .att .do{{color:var(--ink);font-weight:600}}
.tag{{font-size:12px;font-weight:700;align-self:start;color:var(--a);padding-top:1px}}
.go{{display:inline-block;margin:6px 8px 0 0;padding:3px 11px;border-radius:14px;background:#fff;border:1px solid var(--a);color:var(--a);font:600 12.5px var(--sans);text-decoration:none}}
.go:hover{{background:var(--a);color:#fff}}
.mini li{{margin-bottom:8px}}
.mini{{margin:6px 0 0;padding-left:18px;color:var(--ink)}} .mini small{{color:var(--muted)}}
.tools{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}}
.tools input,.tools select{{font:inherit;padding:8px 12px;border:1px solid #C7CDE6;background:var(--paper);border-radius:8px}}
.tools input{{flex:1;min-width:220px}}
table{{width:100%;border-collapse:separate;border-spacing:0;background:var(--paper);border-radius:10px;overflow:hidden;box-shadow:0 2px 10px rgba(30,35,64,.06)}}
th{{text-align:left;font-size:12.5px;font-weight:700;color:#fff;background:#3730A3;padding:11px 12px}}
td{{padding:12px;border-bottom:1px solid var(--rule);vertical-align:top}}
tbody tr:nth-child(even) td{{background:#F8F9FE}}
tbody tr:hover td{{background:#EEF2FF}}
td.t{{font:400 15.5px/1.4 var(--serif);max-width:520px}}
td.t a{{text-decoration:none}} td.t a:hover{{text-decoration:underline;color:#3730A3}}
td.t small{{display:block;font:13px/1.4 var(--sans);color:var(--teal);margin-top:3px}}
td.yr{{color:var(--purple);font-weight:600;font-variant-numeric:tabular-nums}}
.new{{font:700 11px var(--sans);color:#fff;background:var(--green);padding:1px 7px;border-radius:9px;margin-left:8px}}
.dupe{{font:700 11px var(--sans);color:#fff;background:var(--gs);padding:1px 7px;border-radius:9px;margin-left:8px}}
.chip{{display:inline-block;font-size:12px;font-weight:600;padding:2px 9px;border-radius:12px;margin:0 4px 4px 0;white-space:nowrap}}
.chip.on{{background:#DBEAFE;color:#1D4ED8}} .chip.on.gs{{background:#FEF0C7;color:#9A5B00}}
.chip.off{{background:#FEE2E2;color:var(--red);text-decoration:line-through}}
.chip.unk{{background:#F1F3F9;color:#9AA0B8}}
td.cit{{width:210px}}
.cb{{display:flex;align-items:center;gap:8px;height:18px}}
.cb i{{display:block;height:8px;border-radius:4px}}
.cb-scopus i{{background:linear-gradient(90deg,#60A5FA,var(--sc))}} .cb-google_scholar i{{background:linear-gradient(90deg,#FCD34D,var(--gs))}}
.cb em{{font-style:normal;font-size:13px;font-weight:600;font-variant-numeric:tabular-nums;min-width:24px}}
td.wk{{width:64px;text-align:right}}
.legend{{font-size:13px;color:var(--muted);margin:8px 0 0}}
.sw{{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 5px 0 12px;vertical-align:-1px}}
.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:18px}}
.chart{{background:var(--paper);padding:16px 18px;border-radius:10px;border-top:5px solid var(--cc);box-shadow:0 2px 10px rgba(30,35,64,.06)}}
.chart:nth-child(1){{--cc:var(--teal)}} .chart:nth-child(2){{--cc:var(--purple)}}
.chart h3{{margin:0 0 8px;font-size:15px}}
svg{{width:100%;height:auto;display:block}}
.grid{{stroke:#ECEEF6}} .ax{{font:11px var(--sans);fill:#9AA0B8}} .lbl{{font:600 11px var(--sans);fill:var(--ink)}}
.b-sc{{fill:var(--sc)}} .b-gs{{fill:var(--gs)}}
.l-sc{{fill:none;stroke:var(--sc);stroke-width:2.5}} .l-gs{{fill:none;stroke:var(--gs);stroke-width:2.5}}
.l-sc-dot{{fill:var(--sc)}} .l-gs-dot{{fill:var(--gs)}}
.empty{{color:var(--muted);margin:8px 0}}
table.pres td.yes span{{color:#15803D;font-weight:600}} table.pres td.no span{{color:var(--red);font-weight:600}}
table.pres td.warn span{{color:var(--amber);font-weight:600}} table.pres td.na{{color:#9AA0B8;text-align:center}}
table.pres td small{{display:block;color:var(--muted);font-size:12.5px;margin-top:2px}}
table.pres td small b.up{{color:var(--green)}} table.pres td small b.down{{color:var(--red)}}
table.pres td.yes,table.pres td.no,table.pres td.warn{{width:190px;font-size:13.5px}}
em.new{{font:700 11px var(--sans);font-style:normal;color:#fff;background:var(--green);padding:1px 7px;border-radius:9px;margin-left:8px}}
.src-researgence{{--c:#6D28D9;--tint:#F3EEFF;--edge:#D9CCFA;grid-column:1/-1}} .src.off{{opacity:.85;padding:10px 18px}}
.src.off header{{gap:12px}} .src.off .first{{margin:4px 0 0}}
.hero .upd b{{display:block;font:600 16px var(--sans);color:#fff;margin-top:2px}}
.hero .in{{padding-bottom:84px}}
h2.h-sum{{--h:var(--teal)}}
.summary{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}}
.tile{{all:unset;cursor:pointer;background:var(--paper);border-radius:12px;padding:16px 18px;border:1px solid var(--rule);
 border-left:6px solid var(--k);box-shadow:0 2px 8px rgba(30,35,64,.05);transition:transform .15s,box-shadow .15s}}
.tile:hover{{transform:translateY(-2px);box-shadow:0 6px 16px rgba(30,35,64,.10)}}
.tile:focus-visible{{outline:3px solid #A5B4FC}}
.tile.on{{background:var(--kt)}}
.tile b{{display:block;font:600 34px/1.05 var(--sans);color:var(--k)}} .tile span{{color:var(--muted);font-size:14px}}
.t-all{{--k:#3730A3;--kt:#EEF0FF}} .t-both{{--k:#15803D;--kt:#ECFDF3}} .t-miss{{--k:#DC2626;--kt:#FEF2F2}}
.summary+.lead{{margin:14px 0 0;font-size:17px;box-shadow:none;border-left-width:4px;padding:12px 16px}}
.pill{{display:inline-block;font-size:12.5px;font-weight:600;padding:3px 10px;border-radius:12px;white-space:nowrap}}
.pill.ok{{background:#DCFCE7;color:#15803D}} .pill.no{{background:#FEE2E2;color:#B91C1C}}
.pill.warn{{background:#FEF3C7;color:#B45309}} .pill.na{{background:#F1F3F9;color:#9AA0B8;font-weight:500}}
table.pres td small{{margin-top:5px}}
table.pres thead th{{position:sticky;top:0;z-index:1}}
#s{{min-width:150px}}
.who{{display:flex;align-items:center;gap:18px}}
.ph{{width:84px;height:84px;border-radius:50%;object-fit:cover;object-position:center 18%;border:3px solid rgba(255,255,255,.9);
box-shadow:0 4px 14px rgba(15,23,42,.25);background:#fff;flex:none}}
.ph.ini{{display:grid;place-items:center;font:600 28px var(--serif);color:#3730A3}}
td.sn,th.sn{{width:44px;text-align:center;}} td.sn{{color:var(--muted);font-variant-numeric:tabular-nums}}
td.ty{{white-space:nowrap;font-size:14px}}
td.qu{{white-space:nowrap}}
.q{{display:inline-block;min-width:34px;text-align:center;padding:3px 8px;border-radius:6px;font-weight:600;font-size:13px}}
.q1{{background:#DCFCE7;color:#166534}} .q2{{background:#DBEAFE;color:#1E40AF}}
.q3{{background:#FEF3C7;color:#92400E}} .q4{{background:#F1F5F9;color:#475569}}
.q-none{{color:var(--muted)}}
.credit{{text-align:center;margin:40px 0 0;padding:16px 18px;border-radius:10px;background:var(--paper);
border-top:3px solid #3730A3;color:var(--muted);font-size:14px}}
.credit b{{color:#3730A3;font-weight:600;margin-left:4px}}
@media (max-width:700px){{.ph{{width:64px;height:64px}} .summary{{grid-template-columns:1fr}} .sources{{grid-template-columns:1fr}} .nums{{grid-template-columns:repeat(2,1fr)}} td.cit{{width:120px}} .att>li{{grid-template-columns:1fr}} th.where,td.where{{display:none}} .lead{{font-size:19px}}}}
</style></head><body><div class="hero"><div class="in"><div class="who">{photo}<div><h1>{name}</h1><p>{sub}</p></div></div>
<div class="upd">Last updated<b>{updated}</b></div></div></div>
<div class="wrap">
<div class="sources">{blocks}</div>

<h2 class="h-sum">Summary</h2>
<div class="summary">
<button class="tile t-all" data-f="" type="button"><b>{n}</b><span>Papers tracked</span></button>
<button class="tile t-both" data-f="both" type="button"><b>{n_all}</b><span>{both_label}</span></button>
<button class="tile t-miss" data-f="miss" type="button"><b>{n_miss}</b><span>Missing on at least one</span></button>
</div>
<p class="lead">{lead}</p>
<h2 class="h-pap" id="papers">Where each paper is listed <small id="cnt">{n} papers</small></h2>
<div class="tools"><input id="q" type="search" placeholder="Search by title or journal" aria-label="Search papers">
<select id="f" aria-label="Filter papers"><option value="">All papers</option><option value="both">Listed everywhere</option>
<option value="miss">Missing on a platform</option><option value="new">Added this week</option></select>
<select id="s" aria-label="Sort papers"><option value="y">Newest first</option><option value="yo">Oldest first</option>
<option value="a">Recently added</option><option value="c">Most cited</option><option value="t">Title A–Z</option></select></div>
<table class="pres"><thead><tr><th class="sn">S.No</th><th>Paper</th><th>Type</th><th>Quartile</th><th>Scopus</th><th>Google Scholar</th><th>Researgence</th></tr></thead>
<tbody id="rows">{rows}</tbody></table>
<p class="legend">{qnote} · ✓ listed, with the date the agent first found it ("start" = already there when monitoring began) · ✗ not listed · ⚠ not found in the latest check, being rechecked · "Not connected" = platform not linked yet</p>

<p class="credit"><span>Designed and Developed by</span> <b>Kumaravel S</b></p>
</div>
<script>
const rows=[...document.querySelectorAll('#rows tr')],tb=document.getElementById('rows'),
 q=document.getElementById('q'),f=document.getElementById('f'),so=document.getElementById('s');
function norm(t){{return t.toLowerCase().normalize('NFKD').replace(/[^a-z0-9 ]+/g,' ').replace(/\\s+/g,' ').trim()}}
function apply(){{const t=norm(q.value);let shown=0;
 rows.forEach(r=>{{let ok=!t||r.dataset.q.includes(t);
  if(f.value==='miss')ok=ok&&r.dataset.m>0;if(f.value==='both')ok=ok&&r.dataset.m==0;if(f.value==='new')ok=ok&&r.dataset.n==1;
  r.hidden=!ok;if(ok)shown++}});
 const k=so.value,cmp={{y:(a,b)=>b.dataset.y-a.dataset.y||a.dataset.t.localeCompare(b.dataset.t),
  yo:(a,b)=>a.dataset.y-b.dataset.y||a.dataset.t.localeCompare(b.dataset.t),
  a:(a,b)=>b.dataset.a-a.dataset.a||b.dataset.y-a.dataset.y,c:(a,b)=>b.dataset.c-a.dataset.c,
  t:(a,b)=>a.dataset.t.localeCompare(b.dataset.t)}}[k];
 rows.slice().sort(cmp).forEach(r=>tb.appendChild(r));
 let i=0;[...tb.children].forEach(r=>{{if(!r.hidden)r.firstElementChild.textContent=++i}});
 document.getElementById('cnt').textContent=shown+' of '+rows.length+' papers';
 document.querySelectorAll('.tile').forEach(x=>x.classList.toggle('on',x.dataset.f===f.value))}}
[q,f,so].forEach(e=>e.addEventListener('input',apply));
document.querySelectorAll('.tile').forEach(x=>x.addEventListener('click',()=>{{f.value=x.dataset.f;apply();
 document.getElementById('papers').scrollIntoView({{behavior:'smooth'}})}}));
apply();
</script></body></html>"""

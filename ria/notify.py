"""Email Notification Agent (A12) - SRS section 18.
- One daily digest per date (idempotent), subject per SRS.
- High/Critical alerts may also go out immediately; unchanged alerts are suppressed (event_key).
- 'delivered' only when the SMTP server accepted the message. Without SMTP settings, the email is
  written to reports/ as an HTML preview and recorded as 'not_configured'.
"""
import html
from datetime import date
import smtplib
import ssl
import time
from email.message import EmailMessage
from pathlib import Path

from .analytics import latest_metrics
from .config import secret
from .reconcile import LABEL

ORDER = {"High": 0, "Operational": 1, "Medium": 2, "Informational": 3}
COLOR = {"High": "#b42318", "Operational": "#7a2e0e", "Medium": "#b54708", "Informational": "#067647"}


def _status_word(s):
    return {"success": "OK", "partial": "Partial", "failed": "Failed – Not Retrieved",
            "reauthorization_required": "Reauthorization Required"}.get(s, s)


def build_html(con, cfg, run_date, events, results, overall, suppressed_keys):
    lm = latest_metrics(con)
    e = html.escape
    rows = []
    for p, (res, _) in results.items():
        m = lm.get(p, {})
        if p == "researgence":
            mt = ", ".join(f"{k.replace('_count', '')}: {int(v)}" for k, v in m.items() if k.endswith("_count"))
        else:
            mt = (f"docs {int(m.get('total_documents', m.get('total_publications', 0)))} · citations "
                  f"{int(m.get('total_citations', 0))} · h {int(m.get('h_index', 0))}"
                  + (f" · i10 {int(m['i10_index'])}" if "i10_index" in m else ""))
        stale = "" if res.status in ("success", "partial") else " (last known values)"
        rows.append(f"<tr><td><b>{LABEL[p]}</b></td><td>{_status_word(res.status)}</td><td>{e(mt)}{stale}</td>"
                    f"<td style='color:#666'>{e(res.message or '')}</td></tr>")
    evs = sorted(events, key=lambda x: (ORDER.get(x["severity"], 9), x["type"]))
    groups = {}
    for ev in evs:
        groups.setdefault(ev["severity"], []).append(ev)
    blocks = []
    for sev in ("High", "Operational", "Medium", "Informational"):
        if sev not in groups:
            continue
        items = "".join(
            f"<li><b>{e(ev['type'])}</b> – {e(ev['message'])}"
            f"{' <i>(ongoing, already alerted)</i>' if ev['event_key'] in suppressed_keys else ''}</li>"
            for ev in groups[sev][:60])
        more = f"<li>… and {len(groups[sev]) - 60} more (see Excel 'Daily Changes')</li>" if len(groups[sev]) > 60 else ""
        blocks.append(f"<h3 style='color:{COLOR[sev]};margin-bottom:4px'>{sev} ({len(groups[sev])})</h3><ul>{items}{more}</ul>")
    recon = con.execute("SELECT status, COUNT(*) n FROM canonical GROUP BY status ORDER BY n DESC").fetchall()
    rc = "".join(f"<tr><td>{e(r['status'])}</td><td align='right'>{r['n']}</td></tr>" for r in recon)
    return f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1d2939;max-width:820px">
<h2 style="margin-bottom:2px">{cfg.get("report_frequency", "Daily")} Research Profile Monitoring Report – {run_date}</h2>
<div style="color:#667085">{e(cfg['researcher'].get('display_name') or cfg['researcher']['full_name'])} · {e(cfg['researcher']['institution'])} · Run status: <b>{overall}</b></div>
<h3>Platform status</h3>
<table cellpadding="6" style="border-collapse:collapse;border:1px solid #ddd">{''.join(rows)}</table>
{''.join(blocks) or '<p>No changes detected today.</p>'}
<h3>Cross-platform reconciliation</h3>
<table cellpadding="4" style="border-collapse:collapse;border:1px solid #ddd">{rc}</table>
<p style="color:#667085;font-size:12px">'Missing' = not found in a successful retrieval at the recorded time; it does not prove
the platform removed the record. 'Not Retrieved' = the source could not be read today. Citation totals are reported per
platform and never combined. Nothing was changed on any source profile.</p></div>"""


def link_only_html(cfg, run_date, link):
    """Short email: just the dashboard link (email.dashboard_url set in config)."""
    name = html.escape(cfg["researcher"].get("display_name") or cfg["researcher"]["full_name"])
    link = html.escape(link)
    return f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;color:#1E2340">
<p>Dear {name},</p>
<p>Your research profile dashboard has been updated ({run_date}).</p>
<p><a href="{link}" style="display:inline-block;background:#3730A3;color:#ffffff;padding:10px 20px;border-radius:8px;text-decoration:none;font-weight:600">Open dashboard</a></p>
<p style="color:#5D6485;font-size:13px">{link}</p></div>"""


def _send(cfg, subject, body_html, attachment=None):
    host, user, pwd = secret("SMTP_HOST"), secret("SMTP_USER"), secret("SMTP_PASS")
    to = secret("MAIL_TO") or cfg["researcher"]["notification_email"]
    if not (host and user and pwd):
        return "not_configured", None, to
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, secret("MAIL_FROM") or user, to
    link = cfg["email"].get("dashboard_url")
    msg.set_content(subject + "\n\n" + (f"Open your dashboard: {link}\n" if link else "") +
                    "This email is best viewed in an HTML-capable mail client.")
    msg.add_alternative(body_html, subtype="html")
    if attachment and Path(attachment).exists():
        msg.add_attachment(Path(attachment).read_bytes(), maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           filename=Path(attachment).name)
    last = None
    for attempt in range(1, 4):
        try:
            with smtplib.SMTP(host, int(secret("SMTP_PORT") or 587), timeout=30) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(user, pwd)
                refused = s.send_message(msg)
            return ("delivered" if not refused else "partially_refused"), None, to
        except (smtplib.SMTPException, OSError) as ex:
            last = f"{type(ex).__name__}: {ex}"
            time.sleep(2 ** attempt)
    return "failed", last, to


def _record(con, run_id, kind, to, subject, now, status, err, attempts=1):
    con.execute("INSERT INTO notifications(run_id,kind,recipient,subject,created_at,attempts,status,error) "
                "VALUES (?,?,?,?,?,?,?,?)", (run_id, kind, to, subject, now, attempts, status, err))


def _fmt(d):
    x = date.fromisoformat(d)
    return f"{x.day} {x.strftime('%b %Y')}"


TD = 'style="padding:6px 10px;border-bottom:1px solid #E3E6F2;vertical-align:top"'
TDN = 'style="padding:6px 10px;border-bottom:1px solid #E3E6F2;vertical-align:top;white-space:nowrap"'
TH = 'style="padding:7px 10px;background:#3730A3;color:#fff;text-align:left;font-size:13px"'


def _table(headers, rows):
    h = "".join(f"<th {TH}>{html.escape(x)}</th>" for x in headers)
    b = "".join("<tr>" + "".join(f"<td {TDN if isinstance(c, str) and len(c) < 20 else TD}>{c}</td>"
                                 for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<table style="border-collapse:collapse;font-size:14px;margin:6px 0 16px">{h and "<tr>" + h + "</tr>"}{b}</table>'


def _chg(v):
    if v is None:
        return '<span style="color:#888">–</span>'
    col = "#15803D" if v > 0 else "#DC2626" if v < 0 else "#888"
    return f'<b style="color:{col}">{v:+g}</b>'


def _summary(ch):
    parts = []
    if ch["new"]:
        parts.append(f"{len(ch['new'])} new paper{'s' if len(ch['new']) > 1 else ''}")
    gone = {(g["platform"], g["title"]) for g in ch["gone"]}
    if gone:
        parts.append(f"{len(gone)} paper{'s' if len(gone) > 1 else ''} missing")
    gain = sum(c["change"] for c in ch["cites"])
    if gain:
        parts.append(f"{gain:+d} citations")
    for m in ch["metrics"]:
        if m["metric"] in ("h-index", "i10-index") and m["change"]:
            parts.append(f"{m['platform']} {m['metric']} {'up' if m['change'] > 0 else 'down'}")
    return ", ".join(dict.fromkeys(parts)) or "no changes"


def _changes_html(ch, weekly):
    e = html.escape
    out = []
    if ch["new"]:
        rows = [([_fmt(x["date"])] if weekly else []) + [x["platform"], f"<b>{e(x['title'])}</b><br><span style='color:#666'>{e(x['venue'] or '')}</span>",
                 ("<span style='color:#B45309'>Not yet on " + e(", ".join(x["not_on"])) + "</span>") if x["not_on"] else "Listed everywhere"]
                for x in ch["new"]]
        out.append("<h3 style='margin:14px 0 4px'>New papers</h3>" +
                   _table((["Date"] if weekly else []) + ["Platform", "Paper", "Other platforms"], rows))
    if ch["gone"] or ch["back"]:
        rows = [([_fmt(x["date"])] if weekly else []) + [x["platform"], e(x["title"]), x["status"]] for x in ch["gone"]]
        rows += [([_fmt(x["date"])] if weekly else []) + [x["platform"], e(x["title"]), "Back again"] for x in ch["back"]]
        out.append("<h3 style='margin:14px 0 4px'>Papers removed or not found</h3>" +
                   _table((["Date"] if weekly else []) + ["Platform", "Paper", "Status"], rows))
    if ch["cites"]:
        top = sorted(ch["cites"], key=lambda c: -abs(c["change"]))[:25]
        top.sort(key=lambda c: (c["date"], c["platform"]))
        rows = [([_fmt(c["date"])] if weekly else []) + [c["platform"], e(c["title"]),
                 f"{c['before']} → {c['after']}", _chg(c["change"])] for c in top]
        more = (f"<p style='color:#666;font-size:13px'>Showing the 25 biggest of {len(ch['cites'])} citation "
                "changes; all are in the attached Excel file.</p>") if len(ch["cites"]) > 25 else ""
        out.append("<h3 style='margin:14px 0 4px'>Citation changes</h3>" +
                   _table((["Date"] if weekly else []) + ["Platform", "Paper", "Citations", "Change"], rows) + more)
    mrows = [[m["platform"], m["metric"], f"{m['before']:g} → {m['after']:g}", _chg(m["change"])]
             for m in ch["metrics"] if weekly or m["change"]]
    if mrows:
        out.append("<h3 style='margin:14px 0 4px'>Profile totals</h3>" +
                   _table(["Platform", "Measure", "Before → Now", "Change"], mrows))
    return "".join(out) or "<p>No changes this week.</p>"


def _wrap(cfg, heading, intro, inner):
    name = html.escape(cfg["researcher"].get("display_name") or cfg["researcher"]["full_name"])
    link = cfg["email"].get("dashboard_url")
    L = html.escape(link or "")
    btn = (f'<table role="presentation" cellspacing="0" cellpadding="0" style="margin:14px 0 8px"><tr>'
           f'<td style="background:#3730A3;border-radius:8px">'
           f'<a href="{L}" target="_blank" style="display:block;padding:11px 22px;color:#ffffff;font-weight:600;'
           f'font-family:Arial,sans-serif;font-size:15px;text-decoration:none">Open dashboard</a></td></tr></table>'
           f'<p style="margin:0 0 16px"><a href="{L}" target="_blank" style="color:#1D4ED8;font-size:14px">{L}</a></p>'
           ) if link else ""
    return (f'<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;color:#1E2340;max-width:760px">'
            f'<p>Dear {name},</p><p>{intro}</p>{btn}{inner}'
            f'<p style="color:#888;font-size:12px;margin-top:18px">Research Intelligence Agent · Designed and Developed by Kumaravel S</p></div>')


def _counts_only(con, cfg):
    lm = latest_metrics(con)
    rows = []
    for p, m in lm.items():
        papers = m.get("total_documents", m.get("total_publications", m.get("total_records")))
        f = lambda k: f"{m[k]:g}" if k in m else "–"
        rows.append([LABEL[p], f"{papers:g}" if papers is not None else "–", f("total_citations"), f("h_index"),
                     f("i10_index")])
    return _table(["Platform", "Papers", "Citations", "h-index", "i10-index"], rows)


def _dashboard_html(con, cfg):
    """Email-safe copy of the dashboard: counts per platform + where each paper is listed."""
    import json
    e = html.escape
    en = [p for p in ("scopus", "google_scholar", "researgence") if cfg[p].get("enabled", True)]
    lm = latest_metrics(con)
    rows = []
    for p in ("scopus", "google_scholar", "researgence"):
        if p not in en:
            rows.append([LABEL[p], "Not connected", "–", "–", "–"])
            continue
        m = lm.get(p, {})
        papers = m.get("total_documents", m.get("total_publications", m.get("total_records")))
        f = lambda k: f"{m[k]:g}" if k in m else "–"
        rows.append([f"<b>{LABEL[p]}</b>", f"{papers:g}" if papers is not None else "–", f("total_citations"),
                     f("h_index"), f("i10_index")])
    counts = _table(["Platform", "Papers", "Citations", "h-index", "i10-index"], rows)

    recs = {(r["platform"], r["source_id"]): dict(r) for r in con.execute("SELECT * FROM source_records")}
    start = {r["platform"]: r["d"] for r in con.execute(
        "SELECT platform, MIN(substr(first_seen,1,10)) d FROM source_records GROUP BY platform")}
    ok = lambda t: f'<span style="color:#15803D;font-weight:600;white-space:nowrap">✓ {t}</span>'
    bad = lambda t: f'<span style="color:#DC2626;font-weight:600;white-space:nowrap">✗ {t}</span>'
    short = lambda d: date.fromisoformat(d).strftime("%d-%m-%Y")
    papers = []
    for c in con.execute("SELECT * FROM canonical"):
        members = [recs[(p, sid)] for p, sid in json.loads(c["members_json"]) if (p, sid) in recs]
        title = next((m["title"] for m in members if m["platform"] == "scopus"), c["title"])
        cells, missing, newest = [], 0, ""
        for p in ("scopus", "google_scholar", "researgence"):
            if p not in en:
                cells.append('<span style="color:#9AA0B8">–</span>')
                continue
            act = next((m for m in members if m["platform"] == p and m["state"] == "active"), None)
            if act:
                d = act["first_seen"][:10]
                newest = max(newest, "" if d == start.get(p) else d)
                note = ["start" if d == start.get(p) else "added"]
                if act["citations"] is not None:
                    note.append(f'{act["citations"]} citation{"" if act["citations"] == 1 else "s"}')
                cells.append(ok(short(d)) + f'<br><span style="color:#666;font-size:12px;white-space:nowrap">'
                             f'{" · ".join(note)}</span>')
            elif p == "scopus" and (c["in_scopus"] or "").startswith("Not known"):
                cells.append('<span style="color:#9AA0B8">Not known</span>')
            else:
                missing += 1
                gone = next((m for m in members if m["platform"] == p and m["state"] != "superseded"), None)
                cells.append(bad(f"Not found {short(gone['missing_since'][:10])}" if gone and gone["missing_since"]
                                 else "Not listed"))
        papers.append((newest, missing, c["year"] or 0, [f"{e(title)}<br><span style='color:#666;font-size:12px'>"
                                                          f"{c['year'] or ''}</span>"] + cells))
    papers.sort(key=lambda x: (x[0] == "", x[0] and -int(x[0].replace("-", "")) or 0, -(x[1] > 0), -x[2]))
    table = _table(["Paper", "Scopus", "Google Scholar", "Researgence"], [p[3] for p in papers])
    return ("<h3 style='margin:22px 0 4px;border-top:2px solid #3730A3;padding-top:14px'>Your dashboard</h3>"
            + counts + "<h3 style='margin:14px 0 4px'>Where each paper is listed</h3>" + table +
            "<p style='color:#666;font-size:12px'>✓ listed, with the date it was first found (start = already there "
            "when monitoring began) · ✗ not listed · – not connected</p>")


def send_daily(con, cfg, run_id, run_date, now, events, results, overall, xlsx):
    """Daily: email only when something changed. Weekly report day (default Friday): full weekly report + Excel."""
    from datetime import timedelta

    from .publications_xlsx import has_changes, window_changes
    em = cfg["email"]
    if not em.get("enabled", True):
        return "disabled"
    prev = con.execute("SELECT MAX(run_date) d FROM runs WHERE run_date<? AND status IN ('Success','Partial Success')",
                       (run_date,)).fetchone()["d"]
    failed = [LABEL[p] for p, (r, _) in results.items() if r.status not in ("success", "partial")]
    fail_note = (f"<p style='color:#B45309'>Could not read today: {', '.join(failed)}. "
                 f"Its numbers are from the last successful check.</p>") if failed else ""
    weekly_day = em.get("weekly_report_day", "Friday")
    attach = None
    if not prev:
        lm = latest_metrics(con)
        rows = []
        for p, v in lm.items():
            rows.append([LABEL[p], f"{int(v.get('total_documents', v.get('total_publications', v.get('total_records', 0))))}",
                         f"{int(v['total_citations'])}" if "total_citations" in v else "–",
                         f"{int(v['h_index'])}" if "h_index" in v else "–"])
        subj = f"Research profile monitoring started – {_fmt(run_date)}"
        body = _wrap(cfg, "Monitoring started", "From today your profiles are checked every morning. You will get an "
                     f"email whenever something changes, and a full report every {weekly_day}. Today's numbers are the "
                     "starting point:", fail_note)
        kind = "start"
    elif date.fromisoformat(run_date).strftime("%A") == weekly_day:
        start = (date.fromisoformat(run_date) - timedelta(days=7)).isoformat()
        ch = window_changes(con, cfg, start, run_date)
        first_day = (date.fromisoformat(start) + timedelta(days=1)).isoformat()
        subj = f"Weekly Research Profile Report – {_fmt(first_day)} to {_fmt(run_date)}"
        body = _wrap(cfg, "Weekly report", f"What changed on your profiles from {_fmt(first_day)} to {_fmt(run_date)} "
                     f"(<b>{_summary(ch)}</b>). Full details are in the attached Excel file.",
                     fail_note + _changes_html(ch, weekly=True))
        attach = cfg.get("_pub_xlsx")
        kind = "weekly"
    else:
        ch = window_changes(con, cfg, prev, run_date)
        needs_action = any(r.status == "reauthorization_required" for r, _ in results.values())
        if not has_changes(ch) and not needs_action:
            return {"daily": "no changes - no email"}
        subj = f"Research profile update – {_fmt(run_date)}: {_summary(ch)}"
        body = _wrap(cfg, "Profile update", f"Changes found in today's check (compared with {_fmt(prev)}):",
                     fail_note + _changes_html(ch, weekly=False))
        kind = "daily"

    preview = Path(cfg["paths"]["reports_dir"]) / f"email_{run_date}.html"
    preview.parent.mkdir(parents=True, exist_ok=True)
    preview.write_text(body, encoding="utf-8")
    sent = con.execute("SELECT 1 FROM notifications WHERE subject=? AND status='delivered'", (subj,)).fetchone()
    if sent and not cfg.get("_resend"):
        return {kind: "already_sent", "preview": str(preview)}
    st, err, to = _send(cfg, subj, body, attach)
    _record(con, run_id, kind, to, subj, now, st, err)
    if st == "failed":
        con.execute("INSERT INTO events(run_id,run_date,created_at,severity,type,platform,message,event_key) "
                    "VALUES (?,?,?,?,?,?,?,?)", (run_id, run_date, now, "Operational", "Email delivery failed",
                                                 "system", err, f"email:fail:{run_date}"))
    return {kind: st, "subject": subj, "preview": str(preview)}

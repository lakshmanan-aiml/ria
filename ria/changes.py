"""Change detection + Citation Intelligence (A03/A05/A06 diffing, A08, A14 quality checks).

Rules implemented:
- New records = not seen in any prior successful snapshot.
- A known record absent from a later SUCCESSFUL retrieval -> 'missing_pending'; only after
  `missing_rechecks` consecutive successful absences -> 'missing_confirmed' (SRS 9.3).
- Failed/reauth retrievals never mark anything missing and never write zero metrics (NFR-05).
- Sudden large drops are QA anomalies, not disappearances (SRS 23.2).
- Citation delta = current - prior observed count for the same source and document (SRS 14).
"""
import hashlib
import json

from .collectors.base import PARTIAL, SUCCESS

SEV_HIGH, SEV_MED, SEV_INFO, SEV_OPS = "High", "Medium", "Informational", "Operational"


def meta_hash(p):
    key = json.dumps([p.title, p.authors, (p.doi or "").lower(), p.year, p.venue], ensure_ascii=False)
    return hashlib.sha1(key.encode()).hexdigest()


class EventSink:
    def __init__(self, con, run_id, run_date, now):
        self.con, self.run_id, self.run_date, self.now = con, run_id, run_date, now
        self.items = []

    def add(self, severity, etype, platform, ref, message, key, evidence=None):
        ev = dict(run_id=self.run_id, run_date=self.run_date, created_at=self.now, severity=severity,
                  type=etype, platform=platform, ref=ref, message=message, event_key=key,
                  evidence=json.dumps(evidence) if evidence else None)
        self.con.execute(
            "INSERT INTO events(run_id,run_date,created_at,severity,type,platform,ref,message,event_key,evidence)"
            " VALUES (:run_id,:run_date,:created_at,:severity,:type,:platform,:ref,:message,:event_key,:evidence)", ev)
        self.items.append(ev)


def _transition(con, run_id, now, platform, sid, old, new):
    con.execute("INSERT INTO state_transitions(run_id,platform,source_id,at,from_state,to_state) VALUES (?,?,?,?,?,?)",
                (run_id, platform, sid, now, old, new))


def process_platform(con, cfg, res, run_id, run_date, now, sink: EventSink):
    plat = res.platform
    label = {"scopus": "Scopus", "google_scholar": "Google Scholar", "researgence": "Researgence"}[plat]
    if res.extra.get("via") == "researgence":
        label += " (via Researgence)"
    con.execute("INSERT INTO platform_status(platform,last_attempt,last_status,last_message) VALUES (?,?,?,?) "
                "ON CONFLICT(platform) DO UPDATE SET last_attempt=excluded.last_attempt, "
                "last_status=excluded.last_status, last_message=excluded.last_message",
                (plat, now, res.status, res.message))
    if res.status not in (SUCCESS, PARTIAL):
        sev = SEV_HIGH if res.status == "reauthorization_required" else SEV_OPS
        sink.add(sev, "Retrieval " + res.status.replace("_", " "), plat, None,
                 f"{label}: {res.message or res.status}. Data marked 'Not Retrieved' (not zero, not missing).",
                 f"{plat}:retrieval:{res.status}")
        return
    con.execute("UPDATE platform_status SET last_success=?, unsupported_fields=? WHERE platform=?",
                (now, json.dumps(res.unsupported_fields), plat))

    known = {r["source_id"]: dict(r) for r in con.execute(
        "SELECT * FROM source_records WHERE platform=? AND state != 'superseded'", (plat,))}
    # Scopus records come either from the API (EIDs) or via Researgence ("rg:" ids). When the source
    # switches, the other family's records are removed silently (their citation history stays in
    # citation_snapshots) - no flood of "new" / "missing" alerts.
    if plat == "scopus" and res.publications:
        via = res.publications[0].source_id.startswith("rg:")
        other = [k for k in known if k.startswith("rg:") != via]
        if other:
            con.executemany("DELETE FROM source_records WHERE platform=? AND source_id=?",
                            [(plat, k) for k in other])
            for k in other:
                known.pop(k)
    active_known = [k for k, r in known.items() if r["state"] != "missing_confirmed"]
    current = {p.source_id: p for p in res.publications}

    # --- QA anomaly: big drop -> don't trust absences this run
    anomaly = (len(active_known) >= 5 and
               len(current) < cfg["monitoring"]["anomaly_drop_fraction"] * len(active_known))
    if anomaly:
        sink.add(SEV_MED, "QA anomaly", plat, None,
                 f"{label} returned {len(current)} records vs {len(active_known)} known; absences not "
                 "treated as removals this run - verify manually.", f"{plat}:anomaly:{run_date}")
    is_baseline = not known

    for sid, p in current.items():
        h = meta_hash(p)
        old = known.get(sid)
        if old is None:
            con.execute(
                "INSERT INTO source_records(platform,source_id,title,authors_json,doi,year,venue,doc_type,category,url,"
                "citations,first_seen,last_seen,state,miss_count,meta_hash,raw_json) VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
                (plat, sid, p.title, json.dumps(p.authors, ensure_ascii=False), p.doi, p.year, p.venue,
                 p.doc_type, p.category, p.url, p.citations, now, now, "active", h,
                 json.dumps(p.raw, ensure_ascii=False)))
            con.execute("INSERT INTO record_versions(run_id,platform,source_id,observed_at,meta_hash,metadata_json) "
                        "VALUES (?,?,?,?,?,?)", (run_id, plat, sid, now, h, json.dumps(p.__dict__, default=str)))
            if not is_baseline:
                sink.add(SEV_INFO, "New publication", plat, sid, f"{label}: new record \"{p.title}\" ({p.year})",
                         f"{plat}:new:{sid}", {"url": p.url, "doi": p.doi})
        else:
            if old["state"] != "active":
                _transition(con, run_id, now, plat, sid, old["state"], "active")
                sink.add(SEV_INFO, "Reappeared", plat, sid, f"{label}: \"{p.title}\" is visible again "
                         f"(was {old['state'].replace('_', ' ')} since {old['missing_since']})", f"{plat}:reappeared:{sid}:{run_date}")
            if old["meta_hash"] != h:
                con.execute("INSERT INTO record_versions(run_id,platform,source_id,observed_at,meta_hash,metadata_json) "
                            "VALUES (?,?,?,?,?,?)", (run_id, plat, sid, now, h, json.dumps(p.__dict__, default=str)))
                sink.add(SEV_MED, "Metadata changed", plat, sid,
                         f"{label}: metadata changed for \"{p.title}\" (was \"{old['title']}\")",
                         f"{plat}:meta:{sid}:{h[:8]}")
            if p.category == "patent" and p.raw.get("stage"):
                try:
                    old_stage = json.loads(old["raw_json"] or "{}").get("stage")
                except (TypeError, ValueError):
                    old_stage = None
                if old_stage and old_stage != p.raw["stage"]:
                    sink.add(SEV_INFO, "Patent stage changed", plat, sid,
                             f"{label}: patent \"{p.title}\" stage {old_stage} -> {p.raw['stage']}",
                             f"{plat}:stage:{sid}:{p.raw['stage']}",
                             {"from": old_stage, "to": p.raw["stage"],
                              "application_number": p.raw.get("application_number")})
            con.execute("UPDATE source_records SET title=?,authors_json=?,doi=?,year=?,venue=?,doc_type=?,category=?,"
                        "url=?,citations=?,last_seen=?,state='active',missing_since=NULL,miss_count=0,meta_hash=?,raw_json=? "
                        "WHERE platform=? AND source_id=?",
                        (p.title, json.dumps(p.authors, ensure_ascii=False), p.doi, p.year, p.venue, p.doc_type,
                         p.category, p.url, p.citations, now, h, json.dumps(p.raw, ensure_ascii=False), plat, sid))
        # --- citation snapshot + delta (A08)
        if p.citations is not None:
            prev = con.execute("SELECT citations FROM citation_snapshots WHERE platform=? AND source_id=? "
                               "ORDER BY id DESC LIMIT 1", (plat, sid)).fetchone()
            prev_c = prev["citations"] if prev else None
            delta = None if prev_c is None else p.citations - prev_c
            con.execute("INSERT INTO citation_snapshots(run_id,run_date,platform,source_id,observed_at,citations,"
                        "prev_citations,delta) VALUES (?,?,?,?,?,?,?,?)",
                        (run_id, run_date, plat, sid, now, p.citations, prev_c, delta))
            if delta:
                sev = SEV_INFO if delta > 0 else SEV_MED
                sink.add(sev, "Citation increase" if delta > 0 else "Citation decrease", plat, sid,
                         f"{label}: \"{p.title}\" citations {prev_c} -> {p.citations} ({delta:+d})",
                         f"{plat}:cite:{sid}:{p.citations}", {"prev": prev_c, "current": p.citations})

    # --- absences (only on full SUCCESS and no anomaly)
    if res.status == SUCCESS and not anomaly:
        need = cfg["monitoring"]["missing_rechecks"]
        for sid in active_known:
            if sid in current:
                continue
            old = known[sid]
            mc = (old["miss_count"] or 0) + 1
            if old["state"] == "active":
                con.execute("UPDATE source_records SET state='missing_pending', missing_since=?, miss_count=? "
                            "WHERE platform=? AND source_id=?", (now, mc, plat, sid))
                _transition(con, run_id, now, plat, sid, "active", "missing_pending")
                sink.add(SEV_MED, "Missing – verification pending", plat, sid,
                         f"{label}: \"{old['title']}\" not found in today's successful retrieval "
                         f"(last seen {old['last_seen'][:10]}); recheck {mc}/{need}", f"{plat}:missing:{sid}",
                         {"last_seen": old["last_seen"], "url": old["url"]})
            elif mc >= need:
                con.execute("UPDATE source_records SET state='missing_confirmed', miss_count=? WHERE platform=? AND source_id=?",
                            (mc, plat, sid))
                _transition(con, run_id, now, plat, sid, "missing_pending", "missing_confirmed")
                sink.add(SEV_HIGH, "Persistent disappearance", plat, sid,
                         f"{label}: \"{old['title']}\" absent in {mc} consecutive successful checks since "
                         f"{old['missing_since'][:10]}. Prior snapshots retained.", f"{plat}:gone:{sid}",
                         {"last_seen": old["last_seen"], "url": old["url"]})
            else:
                con.execute("UPDATE source_records SET miss_count=? WHERE platform=? AND source_id=?", (mc, plat, sid))

    # --- profile metrics (platform-reported, kept separate per platform; A08)
    for m, v in res.metrics.items():
        if v is None:
            continue
        kind = "calculated" if m in res.extra.get("calculated", []) else "reported"
        prev = con.execute("SELECT value, kind FROM metric_snapshots WHERE platform=? AND metric=? ORDER BY id DESC LIMIT 1",
                           (plat, m)).fetchone()
        con.execute("INSERT INTO metric_snapshots(run_id,run_date,platform,observed_at,metric,value,kind) "
                    "VALUES (?,?,?,?,?,?,?)", (run_id, run_date, plat, now, m, v, kind))
        # compare like with like: a reported total vs a calculated total is not a real change
        if prev is not None and prev["kind"] == kind and prev["value"] != v and m in ("total_citations", "h_index", "i10_index",
                                                             "total_documents", "total_publications", "total_records"):
            d = v - prev["value"]
            sink.add(SEV_INFO if d > 0 else SEV_MED, "Metric change", plat, m,
                     f"{label} {m.replace('_', ' ')}: {prev['value']:g} -> {v:g} ({d:+g})",
                     f"{plat}:metric:{m}:{v:g}")

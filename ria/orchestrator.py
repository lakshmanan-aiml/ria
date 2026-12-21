"""Master Orchestrator (A01) - the 10-step daily sequence of SRS section 20."""
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from . import analytics, db, duplicates, reconcile
from .changes import EventSink, process_platform
from .collectors import demo as demo_col
from .collectors.base import FAILED, PARTIAL, SUCCESS, CollectionResult

log = logging.getLogger("ria")
LABEL = reconcile.LABEL


def _collect(platform, cfg, demo_day):
    started = datetime.now(ZoneInfo(cfg["timezone"])).isoformat(timespec="seconds")
    try:
        if demo_day is not None:
            res = demo_col.collect(platform, demo_day, cfg)
        elif platform == "scopus":
            from .collectors import scopus
            res = scopus.collect(cfg)
        elif platform == "google_scholar":
            from .collectors import scholar
            res = scholar.collect(cfg)
        else:
            from .collectors import researgence
            res = researgence.collect(cfg)
    except Exception as e:  # noqa: BLE001 - isolate any connector crash (NFR-04)
        res = CollectionResult(platform, FAILED, message=f"Connector crashed: {type(e).__name__}: {e}")
    return res, started


def run(cfg, run_date=None, demo_day=None, force=False, send_email=True):
    tz = ZoneInfo(cfg["timezone"])
    now_dt = datetime.now(tz)
    run_date = run_date or now_dt.date().isoformat()
    now = f"{run_date}T{now_dt.strftime('%H:%M:%S')}+05:30" if demo_day is not None else now_dt.isoformat(timespec="seconds")
    con = db.connect(cfg["paths"]["database"])

    # Step 1: unique run id; prevent duplicate execution for the same date
    done = con.execute("SELECT run_id FROM runs WHERE run_date=? AND status IN ('Success','Partial Success')",
                       (run_date,)).fetchone()
    if done and not force:
        log.info("Run for %s already completed (%s); use --force to re-run.", run_date, done["run_id"])
        return {"skipped": True, "run_id": done["run_id"]}
    run_id = f"RUN-{run_date}-{uuid.uuid4().hex[:6]}"
    con.execute("INSERT INTO runs(run_id,run_date,started_at,status,demo) VALUES (?,?,?,?,?)",
                (run_id, run_date, now, "Running", int(demo_day is not None)))
    db.audit(con, run_id, now, "orchestrator", "run_start", {"demo_day": demo_day})
    con.commit()

    # Steps 2-3: independent collectors in parallel (failure isolation)
    platforms = [p for p in ("scopus", "google_scholar", "researgence") if cfg[p].get("enabled", True)]
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {p: ex.submit(_collect, p, cfg, demo_day) for p in platforms}
        results = {p: f.result() for p, f in futs.items()}
    # Scopus API refused (off campus, no institutional token): fill Scopus from Researgence's Scopus fields
    if ("scopus" in results and "researgence" in results and cfg["scopus"].get("researgence_fallback", False)
            and results["scopus"][0].status not in (SUCCESS, PARTIAL)):
        from .collectors import scopus_via_researgence
        fb = scopus_via_researgence.build(results["researgence"][0], results["scopus"][0].message)
        if fb is not None:
            results["scopus"] = (fb, results["scopus"][1])
    cfg["_profiles"] = {p: r[0].profile for p, r in results.items()}   # e.g. author name, for on-demand checks

    sink = EventSink(con, run_id, run_date, now)
    try:
        # Steps 4-7 inside ONE transaction: no half-written snapshot can look successful (SRS 23.1)
        for p, (res, started) in results.items():
            con.execute("INSERT INTO agent_exec(run_id,agent,status,started_at,finished_at,attempts,message) "
                        "VALUES (?,?,?,?,?,?,?)", (run_id, f"{LABEL[p]} Monitoring", res.status, started,
                                                   datetime.now(tz).isoformat(timespec="seconds"), res.attempts,
                                                   res.message))
            process_platform(con, cfg, res, run_id, run_date, now, sink)
            if res.status in (SUCCESS, PARTIAL):   # a recovered connector may alert again next time it fails
                con.execute("DELETE FROM alert_state WHERE event_key LIKE ?", (f"{p}:retrieval:%",))
            db.audit(con, run_id, now, p, "retrieval", {"status": res.status, "records": len(res.publications)})

        sc = results.get("scopus", (None,))[0]
        if sc is not None and sc.extra.get("dup_candidates") is not None and cfg["scopus"].get("duplicate_search", True):
            duplicates.score_candidates(con, cfg, sc.extra["dup_candidates"], run_id, run_date,
                                        sc.publications, sc.profile, sink)
            con.execute("INSERT INTO agent_exec(run_id,agent,status,finished_at,attempts,message) VALUES (?,?,?,?,?,?)",
                        (run_id, "Scopus Affiliation Intelligence", SUCCESS, now, 1,
                         f"{len(sc.extra['dup_candidates'])} candidate(s) evaluated"))
        elif sc is not None and sc.extra.get("dup_error"):
            con.execute("INSERT INTO agent_exec(run_id,agent,status,finished_at,attempts,message) VALUES (?,?,?,?,?,?)",
                        (run_id, "Scopus Affiliation Intelligence", FAILED, now, 1, sc.extra["dup_error"]))

        # enabled platforms only; a partial result without a paper list counts as not retrieved for presence
        retrieved = {p: results[p][0].status == SUCCESS or
                     (results[p][0].status == PARTIAL and bool(results[p][0].publications)) for p in platforms}
        for p in platforms:   # a source that only knows some papers: present = yes, absent = not known
            if results[p][0].extra.get("via"):
                retrieved[p] = "partial"
        names = [cfg["researcher"]["full_name"]] + list(cfg["researcher"].get("name_variants", []))
        n_can, n_pos = reconcile.run(con, cfg, run_id, run_date, now, retrieved, sink, names)
        con.execute("INSERT INTO agent_exec(run_id,agent,status,finished_at,attempts,message) VALUES (?,?,?,?,?,?)",
                    (run_id, "Publication Verification + Reconciliation", SUCCESS, now, 1,
                     f"{n_can} canonical publications; {n_pos} possible matches for review"))
        con.commit()
    except Exception as e:
        con.rollback()
        con.execute("UPDATE runs SET status='Failed', finished_at=?, summary_json=? WHERE run_id=?",
                    (now, json.dumps({"error": str(e)}), run_id))
        db.audit(con, run_id, now, "orchestrator", "run_failed", {"error": str(e)})
        con.commit()
        raise

    statuses = [results[p][0].status for p in platforms]
    overall = ("Success" if all(s == SUCCESS for s in statuses) else
               "Failed" if all(s not in (SUCCESS, PARTIAL) for s in statuses) else "Partial Success")

    # Step 8: Excel (+ dashboard reads the DB directly)
    from . import excel_report
    try:
        xlsx = excel_report.build(con, cfg, run_id, run_date)
        con.execute("INSERT INTO workbook_exports(run_id,path,created_at,status) VALUES (?,?,?,?)",
                    (run_id, xlsx, now, "ok"))
    except Exception as e:  # noqa: BLE001 - keep last good workbook (SRS 17)
        xlsx = None
        sink.add("Operational", "Excel generation failed", "system", None, str(e), f"excel:fail:{run_date}")
    from . import publications_xlsx
    try:
        cfg["_pub_xlsx"] = publications_xlsx.build(con, cfg, run_id, run_date)
    except Exception as e:  # noqa: BLE001
        sink.add("Operational", "Publication list failed", "system", None, str(e), f"pubx:fail:{run_date}")
    from . import html_dashboard
    try:
        html_dashboard.build(con, cfg, run_id, run_date)
    except Exception as e:  # noqa: BLE001
        sink.add("Operational", "Dashboard generation failed", "system", None, str(e), f"dash:fail:{run_date}")
    con.commit()

    # Step 9: notifications
    from . import notify
    summary = {"overall": overall, "platforms": {p: {"status": results[p][0].status,
                                                     "message": results[p][0].message,
                                                     "records": len(results[p][0].publications)} for p in platforms},
               "events": len(sink.items)}
    if send_email:
        summary["email"] = notify.send_daily(con, cfg, run_id, run_date, now, sink.items, results, overall, xlsx)

    # Step 10: close run
    con.execute("UPDATE runs SET status=?, finished_at=?, summary_json=? WHERE run_id=?",
                (overall, datetime.now(tz).isoformat(timespec="seconds"), json.dumps(summary), run_id))
    db.audit(con, run_id, now, "orchestrator", "run_end", {"status": overall})
    con.commit()
    con.close()
    summary.update({"run_id": run_id, "excel": xlsx})
    return summary


def latest(con):
    return analytics.latest_metrics(con)

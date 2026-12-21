"""Cross-Platform Reconciliation Agent (A09) - SRS section 15."""
import hashlib
import json

from .matching import PLATFORMS, cluster, norm_doi, norm_title, surnames

LABEL = {"scopus": "Scopus", "google_scholar": "Google Scholar", "researgence": "Researgence"}
AVAILABLE, MISSING, UNKNOWN, NOT_MONITORED = "Available", "Missing", "Not Retrieved", "Not monitored"
NOT_KNOWN = "Not known (via Researgence)"   # partial source: only the papers it lists are known

STATUS = {  # (scopus, scholar, researgence) -> status, per SRS table 15
    (1, 1, 1): "Verified across all three",
    (1, 1, 0): "Missing in Researgence",
    (1, 0, 1): "Missing in Google Scholar",
    (0, 1, 1): "Missing in Scopus",
    (1, 0, 0): "Scopus only",
    (0, 1, 0): "Google Scholar only",
    (0, 0, 1): "Researgence only",
    (0, 0, 0): "Not found in any platform (previously seen)",
}
ACTION = {
    "Verified across all three": "None",
    "Missing in Researgence": "Add/claim the record in Researgence (manual, user-approved)",
    "Missing in Google Scholar": "Search Scholar and add the article to your profile if it is yours",
    "Missing in Scopus": "Check if the venue is Scopus-indexed; if indexed, request author-profile correction",
    "Scopus only": "Add to Scholar and Researgence if it is yours",
    "Google Scholar only": "Review: possible misattribution or non-indexed item; add to Researgence if valid",
    "Researgence only": "Check indexing; patents/chapters may legitimately be Researgence-only",
    "Indeterminate – source retrieval incomplete": "Wait for next successful retrieval",
    "Not found in any platform (previously seen)": "Review removal history",
}


def run(con, cfg, run_id, run_date, now, retrieved: dict, sink, researcher_names):
    rows = [dict(r) for r in con.execute("SELECT * FROM source_records")]
    recs = [{"platform": r["platform"], "source_id": r["source_id"], "title": r["title"],
             "authors": json.loads(r["authors_json"] or "[]"), "doi": r["doi"], "year": r["year"],
             "category": r["category"], "state": r["state"], "url": r["url"], "venue": r["venue"],
             "first_seen": r["first_seen"], "last_seen": r["last_seen"]} for r in rows]
    clusters, possible, dups = cluster(recs, cfg["matching"])

    prev_status = {r["canonical_id"]: r["status"] for r in con.execute(   # last DETERMINATE status per publication
        "SELECT canonical_id, status FROM reconciliation_history h WHERE id = (SELECT MAX(id) FROM "
        "reconciliation_history WHERE canonical_id=h.canonical_id AND status NOT LIKE 'Indeterminate%')")}
    con.execute("DELETE FROM canonical")
    con.execute("DELETE FROM possible_matches WHERE run_id=?", (run_id,))
    is_baseline = not prev_status
    own_tokens = set().union(*(surnames([n]) for n in researcher_names)) if researcher_names else set()

    for c in clusters:
        m = c["members"]
        head = sorted(m, key=lambda x: (x["first_seen"], x["platform"]))[0]
        doi = next((norm_doi(x["doi"]) for x in m if x.get("doi")), None)
        cid = "doi:" + doi if doi else "t:" + hashlib.sha1(norm_title(head["title"]).encode()).hexdigest()[:12]
        presence, bits = {}, []
        enabled = [p for p in PLATFORMS if p in retrieved]      # platforms switched off in config are ignored
        for p in PLATFORMS:
            mine = [x for x in m if x["platform"] == p]
            ok = any(x["state"] == "active" for x in mine)
            if p not in retrieved:
                presence[p] = NOT_MONITORED
                bits.append(None)
            elif retrieved[p] == "partial":
                presence[p] = AVAILABLE if ok else NOT_KNOWN
                bits.append(1 if ok else None)
            elif not retrieved[p]:
                presence[p] = UNKNOWN
                bits.append(1 if ok else 0)
            else:
                presence[p] = AVAILABLE if ok else MISSING
                bits.append(1 if ok else 0)
        if len(enabled) == 3 and None not in bits:
            status = STATUS[tuple(bits)]
        else:
            have = [p for p, b in zip(PLATFORMS, bits) if b == 1]
            lack = [p for p, b in zip(PLATFORMS, bits) if b == 0]
            if not lack and len(have) == len(enabled):
                status = "Verified across " + " & ".join(LABEL[p] for p in enabled)
            elif not lack:   # e.g. Scopus "not known (via Researgence)": name only where it was found
                status = (f"{LABEL[have[0]]} only" if len(have) == 1
                          else "Verified across " + " & ".join(LABEL[p] for p in have))
            elif len(have) == 1 and None in bits:
                status = f"{LABEL[have[0]]} only"
            elif not have:
                status = STATUS[(0, 0, 0)]
            else:
                status = "Missing in " + " & ".join(LABEL[p] for p in lack)
        if any(v == UNKNOWN for v in presence.values()):          # SRS 15: not retrieved -> indeterminate
            status = "Indeterminate – source retrieval incomplete"
        cat = head["category"]
        action = ACTION.get(status, "Add the record where it is missing, if it is yours" if status.startswith("Missing") else "None")
        if cat in ("patent", "book_chapter") and status == "Researgence only":
            action = f"{cat.replace('_', ' ').title()}: not normally indexed in Scopus/Scholar - no action"
        links = {x["platform"]: x["url"] for x in m if x.get("url")}
        con.execute(
            "INSERT OR REPLACE INTO canonical(canonical_id,run_id,title,doi,year,authors,category,in_scopus,in_scholar,"
            "in_researgence,status,confidence,match_category,evidence,members_json,first_detected,last_detected,next_action,links)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, run_id, head["title"], doi, head["year"], ", ".join(head["authors"][:6]), cat,
             presence["scopus"], presence["google_scholar"], presence["researgence"], status,
             c["confidence"], c["match_category"] or ("Single source" if len(m) == 1 else None), c["evidence"],
             json.dumps([[x["platform"], x["source_id"]] for x in m]),
             min(x["first_seen"] for x in m), max(x["last_seen"] for x in m), action, json.dumps(links)))
        con.execute("INSERT INTO reconciliation_history(run_id,run_date,canonical_id,status) VALUES (?,?,?,?)",
                    (run_id, run_date, cid, status))

        if status != prev_status.get(cid) and not status.startswith("Verified") and status not in ("Verified across all three",
                                                             "Indeterminate – source retrieval incomplete"):
            if not (cat in ("patent", "book_chapter") and status == "Researgence only"):
                sink.add("Medium", "Reconciliation discrepancy", "all", cid,
                         f"{status}: \"{head['title']}\" ({head['year']})", f"recon:{cid}:{status}",
                         {"presence": presence})
        if status == "Google Scholar only":
            toks = surnames(head["authors"])
            if own_tokens and not (toks & own_tokens):
                sink.add("High", "Suspected misattribution", "google_scholar", cid,
                         f"Google Scholar record \"{head['title']}\" lists none of your name variants as author",
                         f"misattr:{cid}")
        if status.startswith("Verified") and prev_status.get(cid) not in (None, status) and not is_baseline:
            sink.add("Informational", "Reconciled", "all", cid, f"Now verified across all three: \"{head['title']}\"",
                     f"recon:{cid}:{status}")

    for a, b, s, cat, ev in possible:
        con.execute("INSERT INTO possible_matches(run_id,platform_a,source_a,title_a,platform_b,source_b,title_b,score,"
                    "category,evidence) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (run_id, a["platform"], a["source_id"], a["title"], b["platform"], b["source_id"], b["title"],
                     s, cat, ev))
        sink.add("Medium", "Possible match – review", "all", f"{a['source_id']}~{b['source_id']}",
                 f"{cat} ({s:.2f}) between {LABEL[a['platform']]} \"{a['title']}\" and {LABEL[b['platform']]} "
                 f"\"{b['title']}\" - not merged", f"possible:{a['source_id']}~{b['source_id']}", {"evidence": ev})
    for a, b, s, ev in dups:
        sink.add("Medium", "Duplicate record in platform", a["platform"], f"{a['source_id']}~{b['source_id']}",
                 f"{LABEL[a['platform']]} has two records that look identical: \"{a['title']}\" ({ev})",
                 f"dup:{a['source_id']}~{b['source_id']}")
    return len(clusters), len(possible)

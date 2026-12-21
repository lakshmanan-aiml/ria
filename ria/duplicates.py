"""Scopus duplicate-author scoring (A04, SRS 10). Deterministic and explainable.
Never merges profiles (FR-018); output is evidence + confidence for human review."""
import json

from rapidfuzz import fuzz

from .matching import norm_doi, norm_title, surnames


def _name_sim(a, b):
    """1.0 same tokens; 0.9 shared surname + compatible initials; 0.6 shared surname only."""
    ta, tb = surnames([a]), surnames([b])
    if ta and ta == tb:
        return 1.0
    shared = {t for t in ta & tb if len(t) > 2}
    if not shared:
        return 0.7 * fuzz.token_set_ratio(a.lower(), b.lower()) / 100
    ia, ib = {t[0] for t in ta - shared}, {t[0] for t in tb - shared}
    return 0.9 if (not ia or not ib or ia & ib) else 0.6


def score_candidates(con, cfg, cands, run_id, run_date, own_pubs, own_profile, sink):
    r = cfg["researcher"]
    names = [r["full_name"]] + list(r.get("name_variants", []))
    own_dois = {norm_doi(p.doi) for p in own_pubs if p.doi}
    own_titles = [norm_title(p.title) for p in own_pubs]
    own_co = set()
    for p in own_pubs:
        own_co |= {a.lower() for a in p.authors}
    own_subj = {s.lower() for s in own_profile.get("subject_areas", []) or []}
    inst = r["institution"].lower()
    for c in cands:
        sup, con_ = [], []
        ns = max(_name_sim(n, c["name"]) for n in names)
        (sup if ns >= 0.8 else con_).append(f"name similarity {ns:.2f} to configured variants")
        aff = 1.0 if inst.strip() and inst.split()[0] in (c.get("affiliation") or "").lower() else 0.0
        (sup if aff else con_).append(f"affiliation: {c.get('affiliation') or 'unknown'}")
        doi_ov = sorted(own_dois & {norm_doi(d) for d in c.get("dois", []) if d})
        title_ov = [t for t in c.get("titles", []) if any(fuzz.ratio(norm_title(t), o) >= 92 for o in own_titles)]
        nov = max(len(doi_ov), len(title_ov))
        if nov:
            sup.append(f"{nov} overlapping document(s): " + "; ".join((doi_ov or title_ov)[:3]))
        else:
            con_.append("no overlapping documents")
        co = own_co & {a.lower() for a in c.get("coauthors", [])}
        if co:
            sup.append(f"shared co-authors: {', '.join(sorted(co)[:4])}")
        subj = own_subj & {s.lower() for s in c.get("subject_areas", [])}
        if own_subj:
            (sup if subj else con_).append(f"subject areas: {', '.join(c.get('subject_areas', [])) or 'none'}")
        score = 0.35 * ns + 0.15 * aff + 0.30 * min(1, nov) + 0.15 * (1 if co else 0) + 0.05 * (1 if subj else 0.5)
        conf = "High" if score >= 0.75 else "Medium" if score >= 0.55 else "Low"
        con.execute("INSERT INTO dup_candidates(run_id,run_date,author_id,name,affiliation,doc_count,confidence,score,"
                    "supporting,conflicting,url) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, run_date, c["author_id"], c["name"], c.get("affiliation"), c.get("doc_count"), conf,
                     round(score, 3), json.dumps(sup), json.dumps(con_), c.get("url")))
        if conf in ("High", "Medium"):
            sink.add("High", "Potential duplicate author profile", "scopus", c["author_id"],
                     f"Scopus author {c['name']} (ID {c['author_id']}, {c.get('doc_count')} docs, "
                     f"{c.get('affiliation')}) - {conf} confidence ({score:.2f}). Review only; nothing merged. "
                     f"Correction: Scopus Author Feedback Wizard.",
                     f"dupauthor:{c['author_id']}:{conf}", {"supporting": sup, "conflicting": con_, "url": c.get("url")})

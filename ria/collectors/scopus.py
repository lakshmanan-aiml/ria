"""Scopus Monitoring Agent (A03) + Affiliation Intelligence (A04) via official Elsevier APIs.

APIs used (https://dev.elsevier.com):
  Author Retrieval  GET /content/author/author_id/{id}?view=METRICS|ENHANCED
  Scopus Search     GET /content/search/scopus?query=AU-ID({id})
  Author Search     GET /content/search/author?query=AUTHLASTNAME(..) AND AF-ID(..)
"""
import json
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..config import secret
from .base import (FAILED, PARTIAL, REAUTH, SUCCESS, AuthError, CollectionResult,
                   Publication, TransientError, http_get)

BASE = "https://api.elsevier.com/content"
SEARCH_FIELDS = ("dc:identifier,eid,dc:title,prism:doi,prism:publicationName,prism:coverDate,"
                 "citedby-count,subtypeDescription,dc:creator,prism:volume,prism:issueIdentifier,"
                 "prism:pageRange,author,prism:aggregationType,source-id,prism:issn,prism:eIssn")

CATEGORY = {"Article": "journal", "Review": "journal", "Letter": "journal", "Editorial": "journal",
            "Note": "journal", "Conference Paper": "conference", "Conference Review": "conference",
            "Book Chapter": "book_chapter", "Book": "book"}


def _headers():
    key = secret("ELSEVIER_API_KEY")
    if not key:
        raise AuthError("ELSEVIER_API_KEY not configured")
    h = {"X-ELS-APIKey": key, "Accept": "application/json"}
    tok = secret("ELSEVIER_INSTTOKEN")
    if tok:
        h["X-ELS-Insttoken"] = tok
    return h


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def fetch_profile(author_id, headers, retries):
    metrics, profile, unsupported, attempts = {}, {}, [], 0
    r, a = http_get(f"{BASE}/author/author_id/{author_id}", params={"view": "METRICS"},
                    headers=headers, retries=retries)
    attempts += a
    d = r.json()["author-retrieval-response"][0]
    core = d.get("coredata", {})
    metrics["total_documents"] = _int(core.get("document-count"))
    metrics["total_citations"] = _int(core.get("citation-count") or core.get("cited-by-count"))
    metrics["h_index"] = _int(d.get("h-index"))
    try:  # richer profile needs entitlement; absence is reported, not hidden (FR-044)
        r, a = http_get(f"{BASE}/author/author_id/{author_id}", params={"view": "ENHANCED"},
                        headers=headers, retries=retries)
        attempts += a
        e = r.json()["author-retrieval-response"][0]
        pn = e.get("author-profile", {}).get("preferred-name", {})
        profile["name"] = f"{pn.get('given-name', '')} {pn.get('surname', '')}".strip()
        aff = e.get("author-profile", {}).get("affiliation-current", {}).get("affiliation", {})
        if isinstance(aff, list):
            aff = aff[0] if aff else {}
        ipd = aff.get("ip-doc", {})
        profile["affiliation"] = ipd.get("afdispname") or ipd.get("preferred-name", {}).get("$")
        areas = e.get("subject-areas", {}).get("subject-area", [])
        profile["subject_areas"] = [s.get("$") for s in areas if isinstance(s, dict)]
    except (AuthError, TransientError, KeyError):
        unsupported += ["profile.name", "profile.affiliation", "profile.subject_areas"]
    return metrics, profile, unsupported, attempts


def search_documents(query, headers, retries, max_records=2000):
    pubs, start, attempts, view = [], 0, 0, "COMPLETE"
    unsupported = []
    while True:
        params = {"query": query, "count": 25, "start": start, "view": view}
        if view == "COMPLETE":
            # the full author list is subscriber-only; off campus (no insttoken) only the STANDARD
            # view's default fields are allowed, so no field list is requested there
            params["field"] = SEARCH_FIELDS
        try:
            r, a = http_get(f"{BASE}/search/scopus", params=params, headers=headers, retries=retries)
        except AuthError:
            if view == "COMPLETE":          # full author lists need subscriber access; fall back
                view = "STANDARD"
                unsupported.append("publication.full_author_list")
                continue
            raise
        attempts += a
        sr = r.json()["search-results"]
        total = _int(sr.get("opensearch:totalResults")) or 0
        for e in sr.get("entry", []):
            if "error" in e:
                continue
            authors = [x.get("authname") for x in e.get("author", []) if x.get("authname")] \
                or ([e["dc:creator"]] if e.get("dc:creator") else [])
            eid = e.get("eid") or e.get("dc:identifier", "").replace("SCOPUS_ID:", "")
            cover = e.get("prism:coverDate") or ""
            pubs.append(Publication(
                source_id=eid, title=e.get("dc:title", ""), authors=authors,
                doi=e.get("prism:doi"), year=_int(cover[:4]), venue=e.get("prism:publicationName"),
                doc_type=e.get("subtypeDescription"),
                category=CATEGORY.get(e.get("subtypeDescription"), "other"),
                citations=_int(e.get("citedby-count")),
                url=f"https://www.scopus.com/record/display.uri?eid={eid}&origin=resultslist",
                raw={k: e.get(k) for k in ("prism:volume", "prism:issueIdentifier", "prism:pageRange",
                                           "prism:coverDate", "prism:aggregationType", "source-id",
                                           "prism:issn", "prism:eIssn")},
            ))
        start += 25
        if start >= total or start >= max_records:
            break
    return pubs, attempts, unsupported


def _list(x):
    return x if isinstance(x, list) else ([x] if x else [])


def _h_index(cites):
    c = sorted((x or 0 for x in cites), reverse=True)
    return sum(1 for i, v in enumerate(c, 1) if v >= i)


def _collect_api(cfg) -> CollectionResult:
    sc = cfg["scopus"]
    retries = cfg["monitoring"]["max_retries"]
    headers = None
    try:
        headers = _headers()
        calculated, note = [], ""
        try:
            metrics, profile, unsup, att1 = fetch_profile(sc["author_id"], headers, retries)
        except AuthError:
            # Author Retrieval API needs a recognised DSU network/insttoken; document search does not.
            metrics, profile, unsup, att1 = {}, {}, ["profile.reported_metrics"], 1
            note = ("Scopus profile totals not authorised on this network (needs DSU network or "
                    "institutional token) - totals calculated from the document list")
        try:
            pubs, att2, unsup2 = search_documents(f"AU-ID({sc['author_id']})", headers, retries)
        except AuthError as e:
            if not metrics:
                raise
            try:
                alt = collect_via_orcid(cfg, headers, str(e))
            except (AuthError, TransientError, KeyError, ValueError):
                alt = None
            if alt is not None:
                return alt
            # profile totals were allowed but the paper list was not: keep the totals, flag the gap
            return CollectionResult(
                "scopus", PARTIAL, metrics, profile, [],
                message=f"Profile totals only - paper list refused ({e}). Ask the DSU library for an "
                        "institutional token (ELSEVIER_INSTTOKEN) to get the paper list.",
                unsupported_fields=unsup + ["publications"], attempts=att1)
        if not metrics:
            metrics = {"total_documents": len(pubs),
                       "total_citations": sum(p.citations or 0 for p in pubs),
                       "h_index": _h_index(p.citations for p in pubs)}
            calculated = list(metrics)
        res = CollectionResult("scopus", SUCCESS, metrics, profile, pubs, message=note,
                               unsupported_fields=unsup + unsup2, attempts=att1 + att2)
        res.extra["calculated"] = calculated
        if not calculated and metrics.get("total_documents") and len(pubs) < metrics["total_documents"]:
            res.message = f"Retrieved {len(pubs)} of {metrics['total_documents']} documents"
            res.status = PARTIAL
        if sc.get("duplicate_search"):
            try:
                res.extra["dup_candidates"] = find_author_candidates(cfg, headers, pubs, profile)
            except (AuthError, TransientError) as e:
                res.extra["dup_error"] = str(e)
        return res
    except AuthError as e:
        try:
            alt = collect_via_orcid(cfg, headers, str(e))
        except (AuthError, TransientError, KeyError, ValueError) as e2:
            alt, e = None, f"{e}; ORCID fallback failed: {e2}"
        return alt or CollectionResult("scopus", REAUTH, message=str(e))
    except (TransientError, KeyError, ValueError) as e:
        return CollectionResult("scopus", FAILED, message=str(e))


# ---------------- A04: Affiliation & duplicate-author intelligence ----------------

def _split_name(n):
    parts = [p for p in re.split(r"[\s.,]+", n) if p]
    return parts


def find_author_candidates(cfg, headers, own_pubs, own_profile):
    """Search DSU-affiliated authors whose names resemble the researcher's variants.
    Returns raw candidates; scoring happens in ria.duplicates (deterministic, explainable)."""
    r_cfg, sc = cfg["researcher"], cfg["scopus"]
    retries = cfg["monitoring"]["max_retries"]
    names = [r_cfg["full_name"]] + list(r_cfg.get("name_variants", []))
    afids = sc.get("dsu_affiliation_ids") or []
    aff_clause = " OR ".join(f"AF-ID({a})" for a in afids) if afids else 'AFFIL("Dayananda Sagar")'
    seen, out = set(), []
    for n in names:
        for token in {p for p in _split_name(n) if len(p) > 2}:
            q = f"AUTHLASTNAME({token}) AND ({aff_clause})"
            try:
                r, _ = http_get(f"{BASE}/search/author", params={"query": q, "count": 25},
                                headers=headers, retries=retries)
            except TransientError:
                continue
            for e in r.json().get("search-results", {}).get("entry", []):
                aid = (e.get("dc:identifier") or "").replace("AUTHOR_ID:", "")
                if not aid or aid == sc["author_id"] or aid in seen:
                    continue
                seen.add(aid)
                pn = e.get("preferred-name", {})
                aff = e.get("affiliation-current", {})
                if isinstance(aff, list):
                    aff = aff[0] if aff else {}
                subj = e.get("subject-area", [])
                subj = subj if isinstance(subj, list) else [subj]
                out.append({
                    "author_id": aid,
                    "name": f"{pn.get('given-name', '')} {pn.get('surname', '')}".strip(),
                    "affiliation": aff.get("affiliation-name", ""),
                    "doc_count": _int(e.get("document-count")),
                    "subject_areas": [s.get("$") for s in subj if isinstance(s, dict)],
                    "url": f"https://www.scopus.com/authid/detail.uri?authorId={aid}",
                })
    # document overlap for the top candidates only (keeps API usage bounded)
    for c in out[:8]:
        try:
            docs, _, _ = search_documents(f"AU-ID({c['author_id']})", headers, retries, max_records=200)
            c["titles"] = [d.title for d in docs]
            c["dois"] = [d.doi for d in docs if d.doi]
            c["coauthors"] = sorted({a for d in docs for a in d.authors})
        except (AuthError, TransientError):
            c["titles"], c["dois"], c["coauthors"] = [], [], []
    return out

# ---------------- Off campus without institutional token: Scopus paper list from ORCID ----------------
# Scopus sends the author's documents to ORCID ("Scopus - Elsevier" source, with each document's EID) and
# keeps them updated. ORCID's public API is open, so this gives the live Scopus document list from
# anywhere. Citation counts come from Elsevier's per-document lookup (Abstract Retrieval, META view),
# which needs no subscriber access; if Elsevier refuses it too, citations are reported as unavailable.

ORCID_API = "https://pub.orcid.org/v3.0/{orcid}/works"


def _v(d, *keys):
    for k in keys:
        d = (d or {}).get(k) if isinstance(d, dict) else None
    return d


def orcid_scopus_works(orcid, retries):
    r, attempts = http_get(ORCID_API.format(orcid=orcid), headers={"Accept": "application/json"}, retries=retries)
    out = []
    for g in r.json().get("group", []):
        ws = [w for w in g.get("work-summary", []) if "scopus" in (_v(w, "source", "source-name", "value") or "").lower()]
        if not ws:
            continue
        w = ws[0]
        ids = {i.get("external-id-type"): i.get("external-id-value") for i in
               _v(w, "external-ids", "external-id") or []}
        eid = ids.get("eid")
        if not eid:
            continue
        wtype = (w.get("type") or "").lower()
        cat = ("conference" if "conference" in wtype else "book_chapter" if "chapter" in wtype else
               "book" if wtype == "book" else "journal" if "journal" in wtype or "article" in wtype else "other")
        if "preprint" in wtype:
            cat = "other"
        out.append(Publication(
            source_id=eid, title=_v(w, "title", "title", "value") or "", doi=ids.get("doi"),
            year=_int(_v(w, "publication-date", "year", "value")), venue=_v(w, "journal-title", "value"),
            doc_type=w.get("type"), category=cat, citations=None,
            url=f"https://www.scopus.com/record/display.uri?eid={eid}&origin=resultslist",
            raw={"via": "orcid", "orcid_put_code": w.get("put-code")}))
    return out, attempts


def add_citation_counts(pubs, headers):
    """Fill each document's Scopus citation count; returns (n_filled, refusal_message_or_None)."""
    filled = 0
    for p in pubs:
        try:
            r, _ = http_get(f"{BASE}/abstract/eid/{p.source_id}", params={"view": "META"},
                            headers=headers, retries=2)
        except AuthError as e:
            return filled, str(e)
        except TransientError:
            continue
        core = (r.json().get("abstracts-retrieval-response") or {}).get("coredata") or {}
        c = _int(core.get("citedby-count"))
        if c is not None:
            p.citations = c
            filled += 1
    return filled, None


def collect_via_orcid(cfg, headers, api_message):
    sc = cfg["scopus"]
    orcid = str(sc.get("orcid") or "").strip()
    if not orcid:
        return None
    pubs, att = orcid_scopus_works(orcid, cfg["monitoring"]["max_retries"])
    if not pubs:
        return None
    filled, refused = add_citation_counts(pubs, headers)
    docs = [p for p in pubs if p.category != "other"] or pubs
    metrics = {"total_documents": len(pubs)}
    unsupported = ["profile.reported_metrics"]
    if refused is None and filled:
        metrics["total_citations"] = sum(p.citations or 0 for p in pubs)
        metrics["h_index"] = _h_index(p.citations for p in docs)
        cites = f"citations for {filled} of {len(pubs)} documents from Elsevier"
    else:
        unsupported.append("publication.citations")
        cites = "citation counts not available off campus" + (f" ({refused})" if refused else "")
    res = CollectionResult(
        "scopus", SUCCESS if refused is None and filled == len(pubs) else PARTIAL, metrics, {"orcid": orcid},
        pubs, message=f"Scopus document list via ORCID (sent there by Scopus): {len(pubs)} documents; {cites}. "
                      f"Scopus search refused off campus: {api_message}",
        unsupported_fields=unsupported, attempts=att + len(pubs))
    res.extra["calculated"] = [m for m in metrics]
    return res


# ---------------- Scopus profile read in the researcher's own browser ----------------
# A daily Claude scheduled task opens the researcher's Scopus profile in their own Chrome (signed in with
# their institutional login) and saves what the page shows to data/scopus_web/latest.json:
#   {"read_date": "YYYY-MM-DD", "author_id": "...", "profile": {"citations", "documents", "h_index", ...},
#    "documents": [{"eid": "2-s2.0-...", "title": "...", "citations": n}, ...]}
# Those numbers are Scopus's own, so they are used as reported values when the reading is fresh.

WEB_FILE = "data/scopus_web/latest.json"
WEB_MAX_AGE_DAYS = 1      # today's or yesterday's reading counts as current


def load_web_reading(cfg):
    from ..config import ROOT
    p = Path(cfg["scopus"].get("web_reading_file") or (ROOT / WEB_FILE))
    if not p.exists():
        return None, None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        read = date.fromisoformat(str(d["read_date"])[:10])
    except (ValueError, KeyError, TypeError):
        return None, None
    if str(d.get("author_id") or cfg["scopus"]["author_id"]) != str(cfg["scopus"]["author_id"]):
        return None, None
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Kolkata"))).date()
    return d, (today - read).days


def apply_web_reading(res, cfg):
    d, age = load_web_reading(cfg)
    if d is None:
        return res
    when = d["read_date"][:10]
    if age is None or age > WEB_MAX_AGE_DAYS or age < 0:
        res.message = (res.message + " " if res.message else "") + \
            f"Last Scopus profile reading in your browser: {when} (laptop/Chrome not on since)."
        return res
    docs = {x["eid"]: x for x in d.get("documents", []) if x.get("eid")}
    pubs = list(res.publications) if res.status in (SUCCESS, PARTIAL) else []
    have = {p.source_id for p in pubs}
    for p in pubs:
        if p.source_id in docs and docs[p.source_id].get("citations") is not None:
            p.citations = int(docs[p.source_id]["citations"])
    for eid, x in docs.items():       # on the profile page but not (yet) in the list used today
        if eid not in have:
            pubs.append(Publication(
                source_id=eid, title=x.get("title") or "", year=_int(x.get("year")), venue=x.get("source"),
                doc_type=x.get("type"), category=CATEGORY.get(x.get("type"), "other"),
                citations=_int(x.get("citations")),
                url=f"https://www.scopus.com/record/display.uri?eid={eid}&origin=resultslist",
                raw={"via": "scopus_web"}))
    prof = d.get("profile") or {}
    metrics = dict(res.metrics) if res.status in (SUCCESS, PARTIAL) else {}
    for k_out, k_in in (("total_documents", "documents"), ("total_citations", "citations"), ("h_index", "h_index")):
        if _int(prof.get(k_in)) is not None:
            metrics[k_out] = _int(prof.get(k_in))
    out = CollectionResult(
        "scopus", SUCCESS, metrics, dict(res.profile or {}), pubs,
        message=f"Scopus profile read in your browser on {when}: {metrics.get('total_documents')} documents, "
                f"{metrics.get('total_citations')} citations, h-index {metrics.get('h_index')}.",
        unsupported_fields=[], attempts=res.attempts)
    out.extra = dict(res.extra)
    out.extra["calculated"] = [m for m in out.extra.get("calculated", []) if m not in metrics]
    return out


def collect(cfg) -> CollectionResult:
    res = _collect_api(cfg)
    try:
        return apply_web_reading(res, cfg)
    except Exception as e:  # noqa: BLE001 - a bad reading file never breaks the Scopus check
        res.message = (res.message + " " if res.message else "") + f"(browser reading ignored: {e})"
        return res

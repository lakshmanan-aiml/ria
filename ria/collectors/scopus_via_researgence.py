"""Scopus data taken from Researgence, used when Elsevier refuses the Scopus API.

Elsevier serves Scopus API data only to requests from a subscribing institution's network or with an
institutional token (insttoken). On days the API is refused, the Scopus column is filled from the Scopus
fields that Researgence keeps for each publication ("SCOPUS:<citations>"). Researgence refreshes these
on its own schedule, so citation counts can lag scopus.com; every message says "via Researgence".
Only papers Researgence lists as in Scopus are known: absence here does not mean "not in Scopus".
"""
import re

from .base import PARTIAL, SUCCESS, CollectionResult, Publication

VIA = "via Researgence"
_SCOPUS = re.compile(r"SCOPUS\s*:\s*(\d+)", re.I)


def _h_index(cites):
    c = sorted((x or 0 for x in cites), reverse=True)
    return sum(1 for i, v in enumerate(c, 1) if v >= i)


def build(rg_result, api_message=""):
    """A PARTIAL Scopus result from a successful Researgence result, or None if it has no Scopus data."""
    if rg_result is None or rg_result.status not in (SUCCESS, PARTIAL):
        return None
    pubs = []
    for p in rg_result.publications:
        if p.category == "patent":
            continue
        m = _SCOPUS.search(str(p.raw.get("db_citations") or ""))
        if not m:
            continue
        pid = p.raw.get("publication_id") or p.source_id.split(":", 1)[-1]
        pubs.append(Publication(
            source_id=f"rg:{pid}", title=p.title, authors=list(p.authors), doi=p.doi, year=p.year,
            venue=p.venue, doc_type=p.doc_type, category=p.category, citations=int(m.group(1)),
            url=p.url or (f"https://doi.org/{p.doi}" if p.doi else None), raw={"via": "researgence"}))
    if not pubs:
        return None
    metrics = {"total_documents": len(pubs), "total_citations": sum(p.citations for p in pubs),
               "h_index": _h_index(p.citations for p in pubs)}
    reason = f" (Scopus API: {api_message})" if api_message else ""
    res = CollectionResult(
        "scopus", PARTIAL, metrics, {"source": "researgence"}, pubs,
        message=(f"Scopus data {VIA}: {len(pubs)} papers Researgence lists as in Scopus; citation counts as "
                 f"last updated by Researgence and may lag scopus.com{reason}. Add ELSEVIER_INSTTOKEN for "
                 "live Scopus data."),
        unsupported_fields=["profile.reported_metrics", "publications.not_listed_by_researgence"])
    res.extra.update(calculated=list(metrics), via="researgence")
    return res

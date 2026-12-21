"""Google Scholar Monitoring Agent (A05).

Google Scholar has no official public API (SRS 11). This collector uses SerpAPI's
'google_scholar_author' engine, a paid, permitted access method. No scraping, no CAPTCHA bypass.
Docs: https://serpapi.com/google-scholar-author-api
"""
import re

from ..config import secret
from .base import (FAILED, PARTIAL, REAUTH, SUCCESS, AuthError, CollectionResult,
                   Publication, TransientError, http_get)

URL = "https://serpapi.com/search.json"


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _category(pub_str: str) -> str:
    s = (pub_str or "").lower()
    if re.search(r"conference|proceedings|symposium|workshop|\bicon|\bieee .*conf", s):
        return "conference"
    if "patent" in s:
        return "patent"
    if "chapter" in s or "springer, singapore" in s or "book" in s:
        return "book_chapter"
    return "journal" if s else "other"


def collect(cfg) -> CollectionResult:
    gs = cfg["google_scholar"]
    key = secret("SERPAPI_KEY")
    if not key:
        return CollectionResult("google_scholar", REAUTH, message="SERPAPI_KEY not configured")
    retries = cfg["monitoring"]["max_retries"]
    pubs, metrics, profile, attempts, start = [], {}, {}, 0, 0
    try:
        while True:
            params = {"engine": "google_scholar_author", "author_id": gs["author_id"],
                      "api_key": key, "num": 100, "start": start, "sort": "pubdate"}
            r, a = http_get(URL, params=params, retries=retries, timeout=60)
            attempts += a
            d = r.json()
            if d.get("error"):
                if "Invalid API key" in d["error"]:
                    raise AuthError(d["error"])
                if start == 0:
                    raise TransientError(d["error"])
                break
            if start == 0:
                au = d.get("author", {})
                profile = {"name": au.get("name"), "affiliation": au.get("affiliations")}
                for row in d.get("cited_by", {}).get("table", []):
                    for k, v in row.items():
                        since_key = next((x for x in v if x.startswith("since")), None)
                        name = {"citations": "total_citations", "h_index": "h_index",
                                "i10_index": "i10_index"}.get(k, k)
                        metrics[name] = _int(v.get("all"))
                        if since_key:
                            metrics[f"{name}_{since_key}"] = _int(v.get(since_key))
            arts = d.get("articles", [])
            for art in arts:
                cid = art.get("citation_id") or art.get("link")
                pubs.append(Publication(
                    source_id=cid, title=art.get("title", ""),
                    authors=[x.strip() for x in (art.get("authors") or "").split(",") if x.strip()],
                    doi=None, year=_int(art.get("year")), venue=art.get("publication"),
                    doc_type=None, category=_category(art.get("publication")),
                    citations=_int((art.get("cited_by") or {}).get("value")) or 0,
                    url=art.get("link"), raw={"publication": art.get("publication")},
                ))
            if len(arts) < 100 or not d.get("serpapi_pagination", {}).get("next"):
                break
            start += 100
        metrics["total_publications"] = len(pubs)
        status = SUCCESS if pubs or metrics else PARTIAL
        return CollectionResult("google_scholar", status, metrics, profile, pubs, attempts=attempts,
                                unsupported_fields=["publication.doi", "publication.doc_type"])
    except AuthError as e:
        return CollectionResult("google_scholar", REAUTH, message=str(e), attempts=attempts)
    except (TransientError, KeyError, ValueError) as e:
        return CollectionResult("google_scholar", FAILED, message=str(e), attempts=attempts)

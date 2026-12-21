"""Researgence Monitoring Agent (A06).

Mode "browser": signs in daily and reads the full profile (all publications and patents) - see
researgence_browser.py. Mode "export": reads the newest Excel/CSV export in `inbox_dir`.

Mode "export": reads the newest Excel/CSV export placed in `inbox_dir`
(downloaded by you, by an approved portal export/API, or by researgence_browser.py).
Column names are auto-detected; adjust SYNONYMS after discovery if the portal uses other headers.
A missing/failed export is reported as FAILED - never as an empty profile (SRS 12).
"""
import hashlib
import re
import time
from pathlib import Path

import pandas as pd

from .base import FAILED, PARTIAL, REAUTH, SUCCESS, AuthError, CollectionResult, Publication

SYNONYMS = {
    "title": ["title", "publication title", "paper title", "chapter title", "patent title", "title of the paper"],
    "authors": ["authors", "author", "author(s)", "author names", "inventors", "inventor(s)"],
    "doi": ["doi", "doi number"],
    "year": ["year", "publication year", "year of publication", "pub year"],
    "venue": ["journal", "journal name", "source", "conference", "conference name", "book title",
              "publication name", "source title", "venue"],
    "category": ["category", "type", "publication type", "document type", "pub type"],
    "id": ["id", "record id", "publication id", "ref id", "s.no", "sl no"],
    "url": ["url", "link", "record url"],
    "publisher": ["publisher"],
    "issn_isbn": ["issn", "isbn", "issn/isbn"],
    "patent_no": ["application number", "application no", "publication number", "patent number"],
    "status": ["status", "indexing", "indexed in", "indexing status"],
}

CATEGORY_MAP = [
    (r"patent", "patent"),
    (r"chapter", "book_chapter"),
    (r"book", "book"),
    (r"conf|proceed|symposium", "conference"),
    (r"journal|article|review", "journal"),
]


def _find_col(cols, key):
    low = {c.lower().strip(): c for c in cols}
    for s in SYNONYMS[key]:
        if s in low:
            return low[s]
    return None


def _cat(v, sheet_name=""):
    s = f"{v or ''} {sheet_name}".lower()
    for pat, cat in CATEGORY_MAP:
        if re.search(pat, s):
            return cat
    return "other"


def _read_any(path: Path):
    if path.suffix.lower() in (".xlsx", ".xls"):
        return pd.read_excel(path, sheet_name=None, dtype=str)   # all sheets (often one per category)
    return {"": pd.read_csv(path, dtype=str)}


def parse_export(path: Path):
    pubs = []
    for sheet, df in _read_any(path).items():
        df = df.dropna(how="all")
        cols = {k: _find_col(df.columns, k) for k in SYNONYMS}
        if not cols["title"]:
            continue
        for _, row in df.iterrows():
            g = lambda k: (str(row[cols[k]]).strip() if cols[k] and pd.notna(row[cols[k]]) else None)
            title = g("title")
            if not title:
                continue
            year = None
            if g("year"):
                m = re.search(r"(19|20)\d{2}", g("year"))
                year = int(m.group(0)) if m else None
            cat = _cat(g("category"), sheet)
            rid = g("id") or g("patent_no") or g("doi")
            if not rid:  # stable fallback id from content
                rid = hashlib.sha1(f"{cat}|{title.lower()}|{year}".encode()).hexdigest()[:16]
            authors = [a.strip() for a in re.split(r";|,| and ", g("authors") or "") if a.strip()]
            doi = g("doi")
            if doi:
                doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi, flags=re.I)
            pubs.append(Publication(
                source_id=f"{cat}:{rid}", title=title, authors=authors, doi=doi, year=year,
                venue=g("venue"), doc_type=g("category"), category=cat, citations=None,
                url=g("url"),
                raw={"publisher": g("publisher"), "issn_isbn": g("issn_isbn"),
                     "patent_no": g("patent_no"), "status": g("status"), "sheet": sheet},
            ))
    return pubs


def _year(v):
    m = re.search(r"(19|20)\d{2}", str(v or ""))
    return int(m.group(0)) if m else None


def _names(v):
    if not v:
        return []
    if isinstance(v, list):
        return [str(x.get("name") if isinstance(x, dict) else x).strip() for x in v if x]
    return [a.strip() for a in re.split(r";|,", str(v)) if a.strip()]


def _clean_doi(doi):
    if not doi:
        return None
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(doi).strip(), flags=re.I)
    return doi or None


def parse_api(pubs_json, patents_json):
    """Turn the profile page's publication + patent lists into Publication records."""
    out = []
    for o in pubs_json or []:
        title = (o.get("publicationTitle") or "").strip()
        if not title:
            continue
        atype = o.get("articleType") or ""
        cat = _cat(atype)
        out.append(Publication(
            source_id=f"pub:{o.get('publicationId')}", title=title,
            authors=_names(o.get("authors")) or _names(o.get("homeAuthors")),
            doi=_clean_doi(o.get("doi")), year=_year(o.get("year")), venue=o.get("sourcePublication"),
            doc_type=atype or None, category=cat, citations=None, url=o.get("link"),
            raw={"publication_id": o.get("publicationId"), "indexed": o.get("isIndexed"),
                 "db_citations": o.get("publicationDBCitation"), "in_house": o.get("isInHouse")},
        ))
    for o in patents_json or []:
        title = (o.get("patentTitle") or "").strip()
        if not title:
            continue
        app_no = (o.get("applicationNumber") or "").strip()
        office = o.get("patentOfficeName") or ""
        out.append(Publication(
            source_id=f"patent:{o.get('patentId')}", title=title, authors=_names(o.get("inventors")),
            doi=None, year=_year(o.get("publishedDate") or o.get("filingDate")),
            venue=f"Patent - {office} App. No. {app_no}".strip(), doc_type="Patent", category="patent",
            citations=None, url=None,
            raw={"stage": o.get("patentStageName"), "application_number": app_no,
                 "patent_number": o.get("patentNumber"), "office": office,
                 "filing_date": o.get("filingDate"), "published_date": o.get("publishedDate"),
                 "grant_date": o.get("grantDate")},
        ))
    return out


def _result(pubs, status, msg, profile):
    counts = {}
    for p in pubs:
        counts[p.category] = counts.get(p.category, 0) + 1
    metrics = {f"{k}_count": v for k, v in counts.items()}
    metrics["total_records"] = len(pubs)
    return CollectionResult("researgence", status, metrics, profile, pubs, message=msg,
                            unsupported_fields=["publication.citations"])


def _collect_browser(cfg):
    from .researgence_browser import fetch_profile
    try:
        pubs_json, patents_json = fetch_profile(cfg)
    except AuthError as e:
        return CollectionResult("researgence", REAUTH, message=str(e))
    except Exception as e:  # noqa: BLE001 - report, never crash the run
        return CollectionResult("researgence", FAILED, message=f"Researgence check failed: {type(e).__name__}: {e}")
    if not isinstance(pubs_json, list):
        return CollectionResult("researgence", FAILED, message="Researgence returned an unexpected publication list")
    pubs = parse_api(pubs_json, patents_json if isinstance(patents_json, list) else [])
    if not pubs:
        return CollectionResult("researgence", FAILED, message="Researgence returned no publications")
    if not isinstance(patents_json, list):
        return _result(pubs, PARTIAL, "Publications read; patent list could not be read today",
                       {"profile_id": cfg["researgence"].get("profile_id")})
    return _result(pubs, SUCCESS, f"{len(pubs_json)} publications, {len(patents_json)} patents",
                   {"profile_id": cfg["researgence"].get("profile_id")})


def collect(cfg) -> CollectionResult:
    rg = cfg["researgence"]
    if rg.get("mode") == "browser":
        return _collect_browser(cfg)
    inbox = Path(rg["inbox_dir"])
    files = sorted([p for p in inbox.glob("*") if p.suffix.lower() in (".xlsx", ".xls", ".csv")],
                   key=lambda p: p.stat().st_mtime, reverse=True) if inbox.exists() else []
    if not files:
        return CollectionResult("researgence", FAILED,
                                message=f"No Researgence export found in {inbox}")
    f = files[0]
    try:
        pubs = parse_export(f)
    except Exception as e:  # noqa: BLE001
        return CollectionResult("researgence", FAILED, message=f"Could not parse {f.name}: {e}")
    if not pubs:
        return CollectionResult("researgence", FAILED,
                                message=f"{f.name}: no rows with a recognisable title column")
    counts = {}
    for p in pubs:
        counts[p.category] = counts.get(p.category, 0) + 1
    metrics = {f"{k}_count": v for k, v in counts.items()}
    metrics["total_records"] = len(pubs)
    age_days = (time.time() - f.stat().st_mtime) / 86400
    status, msg = SUCCESS, f"Export {f.name}"
    if age_days > rg.get("max_export_age_days", 7):
        status, msg = PARTIAL, f"Export {f.name} is {age_days:.0f} days old (stale)"
    return CollectionResult("researgence", status, metrics, {"export_file": f.name}, pubs,
                            message=msg, unsupported_fields=["publication.citations"])

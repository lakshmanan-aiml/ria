"""Publication Verification Agent (A07): normalization + explainable match confidence (SRS 13).

Priority: DOI > exact title > normalized title > title similarity + author overlap > year > venue.
Only matches >= verified_threshold are merged; medium/low are kept as 'possible matches' for review.
Original metadata is never modified - normalization is used only for comparison.
"""
import re
import unicodedata

from rapidfuzz import fuzz

PLATFORMS = ("scopus", "google_scholar", "researgence")


def norm_title(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    t = re.sub(r"<[^>]+>", " ", t)               # stray HTML/MathML
    t = re.sub(r"[^a-z0-9 ]+", " ", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def norm_doi(d):
    if not d:
        return None
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d.strip(), flags=re.I).lower()
    return d or None


def surnames(authors):
    out = set()
    for a in authors or []:
        parts = [p for p in re.split(r"[\s.,]+", unicodedata.normalize("NFKD", a).lower()) if len(p) > 1]
        out.update(parts)                          # all tokens: robust to "Lakshmanan M" vs "M. Lakshmanan"
    return out


def categorise(score, cfg_m, exact=False):
    if exact:
        return "Exact Match"
    if score >= cfg_m["verified_threshold"]:
        return "High Confidence"
    if score >= cfg_m["medium_threshold"]:
        return "Medium Confidence"
    if score >= cfg_m["low_threshold"]:
        return "Low Confidence"
    return "No Match"


def score_pair(a: dict, b: dict, cfg_m) -> tuple[float, str, str]:
    """Returns (score 0-1, category, evidence text)."""
    da, db = norm_doi(a.get("doi")), norm_doi(b.get("doi"))
    ta, tb = norm_title(a["title"]), norm_title(b["title"])
    if da and db:
        if da == db:
            return 1.0, "Exact Match", f"DOI identical ({da})"
        if ta != tb:
            return 0.0, "No Match", f"Different DOIs ({da} vs {db})"
    if ta and ta == tb:
        same_year = not a.get("year") or not b.get("year") or a["year"] == b["year"]
        if same_year:
            return 0.98, "Exact Match", "Normalized titles identical" + ("" if a.get("year") != b.get("year") else ", same year")
    tsim = max(fuzz.token_sort_ratio(ta, tb), fuzz.ratio(ta, tb)) / 100
    sa, sb = surnames(a.get("authors")), surnames(b.get("authors"))
    ya, yb = a.get("year"), b.get("year")
    yscore = 0.5 if not (ya and yb) else (1.0 if ya == yb else 0.6 if abs(ya - yb) == 1 else 0.0)
    if min(len(a.get("authors") or []), len(b.get("authors") or [])) <= 1:
        # one side lists only the first author (e.g. Scopus off campus): judge on title and year
        score = 0.88 * tsim + 0.12 * yscore
        ev = f"title similarity {tsim:.2f}; year {ya} vs {yb} (full author list not available)"
    else:
        auth = len(sa & sb) / max(1, min(len(sa), len(sb)))
        score = 0.70 * tsim + 0.20 * auth + 0.10 * yscore
        ev = f"title similarity {tsim:.2f}; author overlap {auth:.2f}; year {ya} vs {yb}"
    return round(score, 3), categorise(score, cfg_m), ev


class _UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, i, j):
        self.p[self.find(i)] = self.find(j)


def cluster(records: list[dict], cfg_m):
    """records: dicts with platform, source_id, title, authors, doi, year, category.
    Returns (clusters, possible_matches, same_platform_duplicates)."""
    n = len(records)
    uf = _UF(n)
    link = {}                    # (i,j) -> (score, cat, evidence) for merged edges
    possible, dups = [], []
    for i in range(n):
        for j in range(i + 1, n):
            a, b = records[i], records[j]
            # cheap pre-filter
            if not (norm_doi(a.get("doi")) and norm_doi(a.get("doi")) == norm_doi(b.get("doi"))):
                if fuzz.token_set_ratio(norm_title(a["title"]), norm_title(b["title"])) < 55:
                    continue
            s, cat, ev = score_pair(a, b, cfg_m)
            if a["platform"] == b["platform"]:
                if s >= cfg_m["verified_threshold"]:
                    dups.append((a, b, s, ev))
                continue
            if s >= cfg_m["verified_threshold"]:
                uf.union(i, j)
                link[(i, j)] = (s, cat, ev)
            elif s >= cfg_m["medium_threshold"]:     # low-confidence pairs are usually different papers: not reported
                possible.append((a, b, s, cat, ev))
    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)
    clusters = []
    for idxs in groups.values():
        edges = [v for (i, j), v in link.items() if i in idxs and j in idxs]
        conf = min((e[0] for e in edges), default=None)
        cat = None
        if edges:
            cat = "Exact Match" if all(e[1] == "Exact Match" for e in edges) else "High Confidence"
        clusters.append({"members": [records[i] for i in idxs], "confidence": conf,
                         "match_category": cat, "evidence": " | ".join(e[2] for e in edges)})
    return clusters, possible, dups

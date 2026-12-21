"""SJR journal quartiles from the SCImago file (https://www.scimagojr.com/journalrank.php -> Download data).

Put the downloaded file (e.g. "scimagojr 2024.csv") in data/sjr/. The newest year is used.
Journals are matched by ISSN first, then by journal name (works for Google Scholar-only papers too).
"""
import csv
import io
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def norm(t):
    t = (t or "").lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _rows(f):
    if f.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        ws = load_workbook(f, read_only=True).active
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip() for h in next(it)]
        return [dict(zip(head, r)) for r in it]
    raw = f.read_bytes()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    delim = ";" if text.split("\n", 1)[0].count(";") >= text.split("\n", 1)[0].count(",") else ","
    return list(csv.DictReader(io.StringIO(text), delimiter=delim))


class SJR:
    def __init__(self, folder=None):
        self.by_issn, self.by_title, self.year, self.file = {}, {}, None, None
        d = Path(folder) if folder else ROOT / "data" / "sjr"
        files = [f for f in d.glob("*") if f.suffix.lower() in (".csv", ".xlsx")] if d.exists() else []
        if not files:
            return
        def yr(f):
            m = re.findall(r"(?:19|20)\d\d", f.name)
            return int(m[-1]) if m else 0
        f = max(files, key=lambda f: (yr(f), f.stat().st_mtime))
        self.file, self.year = f, yr(f) or None
        for r in _rows(f):
            r = {str(k).strip(): v for k, v in r.items() if k}
            q = str(r.get("SJR Best Quartile") or "").strip().upper()
            if q not in ("Q1", "Q2", "Q3", "Q4"):
                continue
            entry = (q, str(r.get("Type") or "").strip().lower(), str(r.get("Title") or ""))
            for i in re.split(r"[,\s]+", str(r.get("Issn") or "")):
                i = i.replace("-", "").upper()
                if len(i) == 8:
                    self.by_issn.setdefault(i, entry)
            t = norm(r.get("Title"))
            if t:
                self.by_title.setdefault(t, entry)
        self._titles = sorted(self.by_title, key=len, reverse=True)

    def __bool__(self):
        return bool(self.by_title)

    def lookup(self, issns=(), venue=None):
        """-> quartile or None."""
        for i in issns:
            i = (i or "").replace("-", "").upper()
            if i in self.by_issn:
                return self.by_issn[i][0]
        if not venue or not self:
            return None
        truncated = "…" in venue or "..." in venue
        core = re.split(r"…|\.\.\.", venue)[0]
        v = norm(core)
        if v in self.by_title:
            return self.by_title[v][0]
        # Google Scholar adds volume/pages/year after the name: longest journal name that starts the venue
        for t in self._titles:
            if len(t) >= 6 and (v.startswith(t + " ") or (truncated and len(v) >= 15 and t.startswith(v))):
                return self.by_title[t][0]
        return None

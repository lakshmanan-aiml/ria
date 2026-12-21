"""Common collector contract. Every collector is independent (SRS 6) and returns a CollectionResult."""
import time
from dataclasses import dataclass, field

import requests

SUCCESS, PARTIAL, FAILED, REAUTH = "success", "partial", "failed", "reauthorization_required"


@dataclass
class Publication:
    source_id: str
    title: str
    authors: list = field(default_factory=list)
    doi: str | None = None
    year: int | None = None
    venue: str | None = None
    doc_type: str | None = None
    category: str = "journal"          # journal | conference | book_chapter | book | patent | other
    citations: int | None = None       # None = platform does not expose it
    url: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class CollectionResult:
    platform: str
    status: str
    metrics: dict = field(default_factory=dict)     # platform-reported metrics only
    profile: dict = field(default_factory=dict)
    publications: list = field(default_factory=list)
    message: str = ""
    unsupported_fields: list = field(default_factory=list)
    attempts: int = 1
    extra: dict = field(default_factory=dict)       # e.g. duplicate-author candidates


class AuthError(Exception):
    """Credentials rejected/expired: never retried indefinitely (SRS 23.1)."""


class TransientError(Exception):
    pass


def http_get(url, *, params=None, headers=None, retries=3, timeout=30, session=None):
    """GET with bounded exponential backoff for network/timeout/429/5xx errors."""
    s = session or requests
    last = None
    for attempt in range(1, retries + 1):
        try:
            r = s.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code in (401, 403):
                why = ""
                try:   # the provider's own reason (e.g. Elsevier statusText); never contains our key
                    j = r.json()
                    se = j.get("service-error", {}).get("status", {}) if isinstance(j, dict) else {}
                    why = se.get("statusText") or (j.get("error") if isinstance(j, dict) else "") or ""
                except ValueError:
                    why = (r.text or "")[:160]
                raise AuthError(f"HTTP {r.status_code} from {url.split('?')[0]}" + (f": {why}" if why else ""))
            if r.status_code == 429 or r.status_code >= 500:
                raise TransientError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r, attempt
        except AuthError:
            raise
        except (requests.Timeout, requests.ConnectionError, TransientError) as e:
            last = e
            if attempt < retries:
                time.sleep(min(2 ** attempt, 30))
    raise TransientError(f"Retries exhausted: {last}")

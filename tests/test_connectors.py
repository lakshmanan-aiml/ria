"""Connector parsing against mocked API responses shaped like Elsevier / SerpAPI JSON (no network)."""
from ria.collectors import base, scholar, scopus
from ria.config import load_config


class R:
    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


def test_scopus_parsing(monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, web_reading_file="/nonexistent/latest.json")

    def fake(url, params=None, headers=None, retries=3, **kw):
        if "author_id" in url and params["view"] == "METRICS":
            return R({"author-retrieval-response": [{"coredata": {"document-count": "2", "cited-by-count": "40",
                                                                  "citation-count": "45"}, "h-index": "2"}]}), 1
        if "author_id" in url:
            raise base.AuthError("HTTP 401")          # ENHANCED view not entitled -> reported unsupported
        return R({"search-results": {"opensearch:totalResults": "2", "entry": [
            {"eid": "2-s2.0-1", "dc:title": "Paper one", "prism:doi": "10.1/one", "prism:coverDate": "2024-03-01",
             "citedby-count": "30", "subtypeDescription": "Article", "prism:publicationName": "J1",
             "author": [{"authname": "Lakshmanan M."}, {"authname": "Kumar R."}]},
            {"eid": "2-s2.0-2", "dc:title": "Paper two", "prism:coverDate": "2023-01-01", "citedby-count": "10",
             "subtypeDescription": "Conference Paper", "dc:creator": "Lakshmanan M."}]}}), 1

    monkeypatch.setattr(scopus, "http_get", fake)
    res = scopus.collect(cfg)
    assert res.status == "success"
    assert res.metrics == {"total_documents": 2, "total_citations": 45, "h_index": 2}
    assert [p.category for p in res.publications] == ["journal", "conference"]
    assert res.publications[0].citations == 30 and res.publications[1].authors == ["Lakshmanan M."]
    assert "profile.affiliation" in res.unsupported_fields


def test_scopus_bad_key_is_reauth(monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "bad")
    cfg = load_config()
    cfg["scopus"].update(web_reading_file="/nonexistent/latest.json", orcid="")

    def fake(*a, **k):
        raise base.AuthError("HTTP 401")
    monkeypatch.setattr(scopus, "http_get", fake)
    assert scopus.collect(cfg).status == "reauthorization_required"


def test_scholar_parsing(monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "k")
    cfg = load_config()

    def fake(url, params=None, **kw):
        return R({"author": {"name": "L Muthusamy", "affiliations": "DSU"},
                  "cited_by": {"table": [{"citations": {"all": 120, "since_2021": 100}},
                                         {"h_index": {"all": 6, "since_2021": 5}},
                                         {"i10_index": {"all": 4, "since_2021": 3}}]},
                  "articles": [{"title": "Paper one", "citation_id": "abc:1", "authors": "L Muthusamy, R Kumar",
                                "publication": "IEEE Access 10, 1-10, 2022", "cited_by": {"value": 33}, "year": "2022"},
                               {"title": "Conf paper", "citation_id": "abc:2", "authors": "L Muthusamy",
                                "publication": "2023 International Conference on X", "cited_by": {"value": None},
                                "year": "2023"}]}), 1
    monkeypatch.setattr(scholar, "http_get", fake)
    res = scholar.collect(cfg)
    assert res.status == "success"
    assert res.metrics["total_citations"] == 120 and res.metrics["i10_index"] == 4
    assert res.metrics["h_index_since_2021"] == 5
    assert [p.category for p in res.publications] == ["journal", "conference"]
    assert res.publications[1].citations == 0


def test_missing_key_is_reauth(monkeypatch):
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    assert scholar.collect(load_config()).status == "reauthorization_required"


def test_scopus_profile_refused_falls_back_to_calculated(monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, web_reading_file="/nonexistent/latest.json")

    def fake(url, params=None, headers=None, retries=3, **kw):
        if "author_id" in url:
            raise base.AuthError("HTTP 401")
        return R({"search-results": {"opensearch:totalResults": "3", "entry": [
            {"eid": f"e{i}", "dc:title": f"P{i}", "citedby-count": str(c), "subtypeDescription": "Article"}
            for i, c in enumerate([10, 3, 1])]}}), 1
    monkeypatch.setattr(scopus, "http_get", fake)
    res = scopus.collect(cfg)
    assert res.status == "success"
    assert res.metrics == {"total_documents": 3, "total_citations": 14, "h_index": 2}
    assert res.extra["calculated"] and "calculated" in res.message



def test_sjr_quartile_lookup(tmp_path):
    from ria.sjr import SJR
    (tmp_path / "scimagojr 2024.csv").write_text(
        'Rank;Sourceid;Title;Type;Issn;SJR;SJR Best Quartile\n'
        '1;1;"Ceramics International";journal;"02728842, 18733956";1,1;Q1\n'
        '2;2;"Proceedings of the Institution of Mechanical Engineers, Part J: Journal of Engineering Tribology";'
        'journal;"13506501, 20413076";0,6;Q2\n', encoding="utf-8")
    s = SJR(tmp_path)
    assert s.year == 2024
    assert s.lookup(["0272-8842"]) == "Q1"                                   # Scopus ISSN
    assert s.lookup([], "Ceramics International, 2026") == "Q1"               # Google Scholar venue
    assert s.lookup([], "Proceedings of the Institution of Mechanical Engineers, Part J: Journal of …, 2025") == "Q2"
    assert s.lookup([], "Unknown Journal 3 (1), 2020") is None


def test_scopus_totals_kept_when_search_refused(monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, web_reading_file="/nonexistent/latest.json")

    def fake(url, params=None, headers=None, retries=3, **kw):
        if "author_id" in url and params["view"] == "METRICS":
            return R({"author-retrieval-response": [{"coredata": {"document-count": "60", "citation-count": "300"},
                                                     "h-index": "9"}]}), 1
        raise base.AuthError("HTTP 403: Requestor configuration settings insufficient")
    monkeypatch.setattr(scopus, "http_get", fake)
    res = scopus.collect(cfg)
    assert res.status == "partial" and res.publications == []
    assert res.metrics == {"total_documents": 60, "total_citations": 300, "h_index": 9}
    assert "institutional token" in res.message


def test_scopus_off_campus_uses_standard_view_without_field_list(monkeypatch):
    """Off campus Elsevier refuses COMPLETE and any subscriber-only field; STANDARD defaults work."""
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, web_reading_file="/nonexistent/latest.json")
    seen = []

    def fake(url, params=None, headers=None, retries=3, **kw):
        if "author_id" in url:
            raise base.AuthError("HTTP 403: Requestor configuration settings insufficient")
        seen.append(dict(params))
        if params["view"] == "COMPLETE" or "field" in params:
            raise base.AuthError("HTTP 403: Requestor configuration settings insufficient")
        return R({"search-results": {"opensearch:totalResults": "2", "entry": [
            {"eid": "2-s2.0-1", "dc:title": "Paper one", "prism:coverDate": "2024-03-01", "citedby-count": "30",
             "subtypeDescription": "Article", "dc:creator": "Muthusamy L."},
            {"eid": "2-s2.0-2", "dc:title": "Paper two", "prism:coverDate": "2023-01-01", "citedby-count": "10",
             "subtypeDescription": "Conference Paper", "dc:creator": "Muthusamy L."}]}}), 1
    monkeypatch.setattr(scopus, "http_get", fake)
    res = scopus.collect(cfg)
    assert res.status == "success" and len(res.publications) == 2
    assert res.metrics == {"total_documents": 2, "total_citations": 40, "h_index": 2}   # counted from the list
    assert res.extra["calculated"] and seen[-1]["view"] == "STANDARD" and "field" not in seen[-1]


ORCID = {"group": [
    {"work-summary": [{"source": {"source-name": {"value": "Scopus - Elsevier"}}, "type": "conference-paper",
                       "title": {"title": {"value": "Energy aware routing"}}, "publication-date": {"year": {"value": "2025"}},
                       "journal-title": {"value": "Proc. ICX"}, "put-code": 1,
                       "external-ids": {"external-id": [{"external-id-type": "eid", "external-id-value": "2-s2.0-1"},
                                                        {"external-id-type": "doi", "external-id-value": "10.1/a"}]}}]},
    {"work-summary": [{"source": {"source-name": {"value": "Scopus - Elsevier"}}, "type": "journal-article",
                       "title": {"title": {"value": "Traffic capacity"}}, "publication-date": {"year": {"value": "2024"}},
                       "external-ids": {"external-id": [{"external-id-type": "eid", "external-id-value": "2-s2.0-2"}]}}]},
    {"work-summary": [{"source": {"source-name": {"value": "Crossref"}}, "type": "journal-article",   # not from Scopus
                       "title": {"title": {"value": "Elsewhere"}},
                       "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.1/z"}]}}]},
]}


def _orcid_fake(abstract_ok):
    def fake(url, params=None, headers=None, retries=3, **kw):
        if "pub.orcid.org" in url:
            return R(ORCID), 1
        if "/abstract/eid/" in url and abstract_ok:
            n = {"2-s2.0-1": "37", "2-s2.0-2": "5"}[url.rsplit("/", 1)[-1]]
            return R({"abstracts-retrieval-response": {"coredata": {"citedby-count": n}}}), 1
        raise base.AuthError("HTTP 403: Requestor configuration settings insufficient")
    return fake


def test_scopus_off_campus_list_from_orcid_with_citations(monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, orcid="0000-0003-0104-6812")
    monkeypatch.setattr(scopus, "http_get", _orcid_fake(True))
    res = scopus.collect(cfg)
    assert res.status == "success" and [p.source_id for p in res.publications] == ["2-s2.0-1", "2-s2.0-2"]
    assert [p.category for p in res.publications] == ["conference", "journal"]
    assert res.metrics == {"total_documents": 2, "total_citations": 42, "h_index": 2}
    assert "via ORCID" in res.message


def test_scopus_orcid_list_when_citations_refused(monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, orcid="0000-0003-0104-6812")
    monkeypatch.setattr(scopus, "http_get", _orcid_fake(False))
    res = scopus.collect(cfg)
    assert res.status == "partial" and len(res.publications) == 2
    assert res.metrics == {"total_documents": 2}                       # never a made-up citation total
    assert all(p.citations is None for p in res.publications)
    assert "not available" in res.message


def _web(tmp_path, days_ago, author="123"):
    import json
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    d = (datetime.now(ZoneInfo("Asia/Kolkata")).date() - timedelta(days=days_ago)).isoformat()
    f = tmp_path / "latest.json"
    f.write_text(json.dumps({"read_date": d, "author_id": author,
                             "profile": {"citations": 550, "citing_documents": 214, "documents": 125, "h_index": 16},
                             "documents": [{"eid": "2-s2.0-1", "title": "Energy aware routing", "citations": 37},
                                           {"eid": "2-s2.0-2", "title": "Traffic capacity", "citations": 5},
                                           {"eid": "2-s2.0-3", "title": "Only on the page", "citations": 2}]}))
    return str(f)


def _orcid_cfg(monkeypatch, web_file):
    monkeypatch.setenv("ELSEVIER_API_KEY", "k")
    cfg = load_config()
    cfg["scopus"].update(author_id="123", duplicate_search=False, orcid="0000-0003-0104-6812",
                         web_reading_file=web_file)
    monkeypatch.setattr(scopus, "http_get", _orcid_fake(False))
    return cfg


def test_scopus_browser_reading_fills_citations(tmp_path, monkeypatch):
    for days in (0, 1):
        res = scopus.collect(_orcid_cfg(monkeypatch, _web(tmp_path, days)))
        assert res.status == "success"
        assert res.metrics == {"total_documents": 125, "total_citations": 550, "h_index": 16}
        assert res.extra["calculated"] == []                       # Scopus's own numbers, not counted
        by = {p.source_id: p.citations for p in res.publications}
        assert by == {"2-s2.0-1": 37, "2-s2.0-2": 5, "2-s2.0-3": 2}
        assert "read in your browser" in res.message


def test_scopus_old_or_foreign_browser_reading_ignored(tmp_path, monkeypatch):
    res = scopus.collect(_orcid_cfg(monkeypatch, _web(tmp_path, 3)))
    assert res.status == "partial" and res.metrics == {"total_documents": 2}
    assert all(p.citations is None for p in res.publications) and "Last Scopus profile reading" in res.message
    res = scopus.collect(_orcid_cfg(monkeypatch, _web(tmp_path, 0, author="999")))
    assert res.metrics == {"total_documents": 2}


def test_scopus_browser_reading_alone_when_everything_else_refused(tmp_path, monkeypatch):
    cfg = _orcid_cfg(monkeypatch, _web(tmp_path, 0))
    cfg["scopus"]["orcid"] = ""
    res = scopus.collect(cfg)
    assert res.status == "success" and len(res.publications) == 3 and res.metrics["h_index"] == 16

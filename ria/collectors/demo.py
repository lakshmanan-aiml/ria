"""Synthetic data for demo/acceptance testing - no network, no credentials.
`day` = days since the demo baseline; each day introduces known changes so every
detector (new, missing->recheck->confirmed, citation +/-, failure isolation, duplicates) is exercised.
"""
import hashlib

from .base import FAILED, SUCCESS, CollectionResult, Publication

A = ["Lakshmanan M", "Kumar R", "Priya S"]
BASE = [
    # id, title, doi, year, venue, category, scopus, scholar, researgence, base_cites
    ("P1", "Deep learning based crop disease detection using leaf images", "10.1000/p1", 2023, "Computers and Electronics in Agriculture", "journal", 1, 1, 1, 14),
    ("P2", "A hybrid CNN-LSTM model for traffic flow prediction", "10.1000/p2", 2022, "IEEE Access", "journal", 1, 1, 1, 31),
    ("P3", "Federated learning for privacy-preserving healthcare analytics: a survey", "10.1000/p3", 2024, "Journal of Healthcare Engineering", "journal", 1, 1, 1, 6),
    ("P4", "Explainable AI for credit risk assessment", "10.1000/p4", 2021, "Expert Systems with Applications", "journal", 1, 1, 1, 52),
    ("P5", "Transformer models for Kannada text summarization", "10.1000/p5", 2023, "Proc. ICACCS 2023", "conference", 1, 1, 1, 3),
    ("P6", "Graph neural networks for intrusion detection in IoT networks", "10.1000/p6", 2024, "Sensors", "journal", 1, 1, 1, 9),
    ("P7", "Reinforcement learning based load balancing in edge computing", "10.1000/p7", 2022, "Cluster Computing", "journal", 1, 0, 1, 12),
    ("P8", "Lightweight YOLO variant for drone-based crowd counting", None, 2023, "Proc. ICCCNT 2023", "conference", 0, 1, 1, 2),
    ("P9", "Machine learning applications in smart agriculture", None, 2022, "Smart Agriculture Systems (Springer)", "book_chapter", 0, 0, 1, None),
    ("P10", "System and method for automated plant disease diagnosis", None, 2024, "Indian Patent Office", "patent", 0, 0, 1, None),
    ("P11", "Corrosion behaviour of welded stainless steel joints", None, 2019, "Materials Today: Proceedings", "journal", 0, 1, 0, 4),
    ("P12", "An efficient attention-based model for skin lesion segmentation", "10.1000/p12", 2024, "Biomedical Signal Processing and Control", "journal", 1, 1, 0, 5),
]


def _pub(row, platform, day):
    pid, title, doi, year, venue, cat, *_rest, cites = row
    if platform == "google_scholar" and pid == "P3":
        title = "Federated Learning for Privacy Preserving Healthcare Analytics - A Survey"
    if platform == "google_scholar" and pid == "P12":
        title = "An efficient attention model for segmentation of skin lesions in dermoscopy images"
    c = None
    if cites is not None:
        c = cites + day * (1 if pid in ("P1", "P2", "P4") else 0)
        if platform == "google_scholar":
            c = int(c * 1.4) + 1
        if pid == "P2" and day >= 2 and platform == "scopus":
            c -= 2                                   # citation decrease (source correction)
    sid = {"scopus": f"2-s2.0-{int(hashlib.md5(pid.encode()).hexdigest(), 16) % 10**10:010d}", "google_scholar": f"gs_{pid}",
           "researgence": f"{cat}:{pid}"}[platform]
    return Publication(source_id=sid, title=title, authors=A, doi=doi if platform != "google_scholar" else None,
                       year=year, venue=venue, doc_type=cat, category=cat,
                       citations=c if platform != "researgence" else None,
                       url=f"https://example.org/{platform}/{pid}")


def collect(platform, day, cfg=None):
    if platform == "google_scholar" and day == 3:
        return CollectionResult(platform, FAILED, message="Demo: simulated SerpAPI timeout (retries exhausted)", attempts=3)
    col = {"scopus": 6, "google_scholar": 7, "researgence": 8}[platform]
    rows = [r for r in BASE if r[col]]
    if day >= 1 and platform == "scopus":
        rows.append(("P13", "Quantum-inspired optimisation for job-shop scheduling", "10.1000/p13", 2026, "Applied Soft Computing", "journal", 1, 1, 0, 0))
    if day >= 2 and platform == "google_scholar":
        rows.append(("P13", "Quantum-inspired optimisation for job-shop scheduling", "10.1000/p13", 2026, "Applied Soft Computing", "journal", 1, 1, 0, 0))
    if day >= 2 and platform == "scopus":
        rows = [r for r in rows if r[0] != "P7"]     # disappears -> pending -> confirmed after rechecks
    pubs = [_pub(r, platform, day) for r in rows]
    if platform == "scopus":
        cites = sum(p.citations or 0 for p in pubs)
        res = CollectionResult(platform, SUCCESS, {"total_documents": len(pubs), "total_citations": cites,
                                                   "h_index": 5 if day < 1 else 6},
                               {"name": "Lakshmanan Muthusamy", "affiliation": "Dayananda Sagar University"}, pubs)
        res.extra["dup_candidates"] = [
            {"author_id": "57999990001", "name": "M. Lakshmanan", "affiliation": "Dayananda Sagar University",
             "doc_count": 3, "subject_areas": ["Computer Science"], "url": "https://www.scopus.com/authid/detail.uri?authorId=57999990001",
             "titles": ["Graph neural networks for intrusion detection in IoT networks", "Edge AI accelerators survey"],
             "dois": ["10.1000/p6"], "coauthors": ["Kumar R", "Priya S"]},
            {"author_id": "57999990002", "name": "Muthusamy M", "affiliation": "Dayananda Sagar University",
             "doc_count": 11, "subject_areas": ["Chemistry"], "url": "https://www.scopus.com/authid/detail.uri?authorId=57999990002",
             "titles": ["Synthesis of ZnO nanoparticles"], "dois": ["10.2000/x1"], "coauthors": ["Rao K"]},
        ]
        return res
    if platform == "google_scholar":
        m = {"total_citations": sum(p.citations or 0 for p in pubs), "h_index": 6, "i10_index": 4 + (day >= 2),
             "total_publications": len(pubs)}
        return CollectionResult(platform, SUCCESS, m, {"name": "Lakshmanan Muthusamy"}, pubs,
                                unsupported_fields=["publication.doi"])
    counts = {}
    for p in pubs:
        counts[f"{p.category}_count"] = counts.get(f"{p.category}_count", 0) + 1
    counts["total_records"] = len(pubs)
    return CollectionResult(platform, SUCCESS, counts, {"export_file": "demo"}, pubs)

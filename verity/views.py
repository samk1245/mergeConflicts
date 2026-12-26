"""Shape stored page/slice records into API responses."""
from __future__ import annotations

from .bm25 import BM25, normalized
from .pages import SECURITY_NOTICE
from .textutil import tokenize


def inspect_view(rec: dict, query: str | None = None, include_links: bool = False) -> dict:
    slices = []
    rel = [None] * len(rec["slices"])
    if query and rec["slices"]:
        q = tokenize(query)
        docs = [tokenize(s["heading"]) * 2 + tokenize(s["content"]) for s in rec["slices"]]
        rel = [round(x, 4) for x in normalized(BM25(docs).scores(q))]
    for s, r in zip(rec["slices"], rel):
        slices.append({k: s[k] for k in ("slice_id", "index", "heading", "heading_path", "preview", "content_type", "url", "dates", "char_count")}
                      | {"relevance": r, "security": {k: s["security"][k] for k in ("flagged", "risk", "sanitized")} | {"findings": []}})
    top = [s["slice_id"] for s, r in sorted(zip(slices, rel), key=lambda t: -(t[1] or 0))[:5] if r] if query else []
    return {
        "url": rec["url"], "final_url": rec["final_url"], "title": rec["title"], "status_code": rec["status_code"],
        "content_type": rec["content_type"], "fetched_at": rec["fetched_at"], "from_cache": rec.get("from_cache", False),
        "dates": rec["dates"], "render": rec["render"], "security": rec["security"], "staleness": rec["staleness"],
        "source_type": rec["source_type"], "redirect_chain": rec["redirect_chain"], "canonical": rec["canonical"] or None,
        "lang": rec["lang"] or None, "slice_count": len(slices), "slices": slices, "top_slice_ids": top, "stats": rec["stats"],
        "links": [{"url": l["url"], "text": l["text"]} for l in rec["links"]] if include_links else None,
        "content_trust": rec["content_trust"], "notice": SECURITY_NOTICE,
    }


def open_view(payload: dict, staleness: dict | None = None) -> dict:
    s, p = payload["slice"], payload["page"]
    return {
        "slice_id": s["slice_id"], "url": s["url"], "final_url": p["final_url"], "page_title": p["title"],
        "heading": s["heading"], "heading_path": s["heading_path"], "content": s["content"],
        "content_type": s["content_type"], "data": s.get("data"), "dates": s["dates"], "retrieved_at": p["fetched_at"],
        "provenance": {
            "requested_url": p["url"], "final_url": p["final_url"], "redirect_chain": p["redirect_chain"],
            "status_code": p["status_code"], "http_content_type": p["content_type"], "page_content_hash": p["content_hash"],
            "slice_index": s["index"], "extraction_method": s.get("extraction", "html_text"),
            "rendered_with_js": p["render"]["used"], "date_sources": s["dates"].get("sources", {}),
            "source_type": p["source_type"],
        },
        "security": s["security"], "staleness": staleness or p.get("staleness"),
        "content_trust": "untrusted_web_content", "notice": SECURITY_NOTICE,
    }

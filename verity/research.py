"""Multi-hop research: best-first link following with depth/page limits, loop prevention, provenance."""
from __future__ import annotations

import heapq
import itertools
import re
from urllib.parse import urlsplit

from .claims import build_evidence
from .fetcher import FetchError
from .find import FindService
from .pages import PageService
from .ranking import analyze_query
from .ssrf import UnsafeURL, normalize_url
from .textutil import registered_domain, tokenize

_BINARY = re.compile(r"\.(?:pdf|zip|gz|tar|png|jpe?g|gif|svg|webp|mp[34]|avi|mov|exe|dmg|iso|css|js|ico|woff2?|xml|rss)$", re.I)


def link_score(anchor: str, url: str, qtok: set, parent_rel: float, in_boilerplate: bool) -> float:
    path = urlsplit(url).path.replace("-", " ").replace("_", " ").replace("/", " ")
    a, p = set(tokenize(anchor)), set(tokenize(path))
    if not qtok:
        return 0.0
    s = 0.7 * len(a & qtok) / len(qtok) + 0.3 * len(p & qtok) / len(qtok) + 0.25 * parent_rel
    if in_boilerplate:
        s *= 0.5
    return s


class ResearchService:
    def __init__(self, pages: PageService, finder: FindService):
        self.pages = pages
        self.finder = finder

    async def research(self, query: str, seed_urls: list[str] | None = None, max_depth: int = 2, max_pages: int = 10,
                       same_site_only: bool = False, render: str = "never", min_link_score: float = 0.05) -> dict:
        q = analyze_query(query)
        qtok = set(q.tokens)
        seeds = list(seed_urls or [])
        discovery = None
        if not seeds:
            discovery = await self.finder.find(query, limit=5, fetch=False)
            seeds = [r["url"] for r in discovery["results"]]
        counter = itertools.count()
        heap: list = []
        queued: set = set()
        for u in seeds:
            try:
                k = normalize_url(u)
            except UnsafeURL:
                continue
            if k not in queued:
                queued.add(k)
                heapq.heappush(heap, (-1.0, next(counter), k, 0, None, ""))
        visited: set = set()
        parent_of: dict = {}
        trail, records, skipped = [], [], {"already_visited": 0, "off_site": 0, "binary": 0, "low_score": 0, "unsafe": 0}
        root_domains = {registered_domain(urlsplit(s).hostname or "") for s in queued}

        while heap and len(visited) < max_pages:
            neg, _, url, depth, parent, anchor = heapq.heappop(heap)
            if url in visited:
                skipped["already_visited"] += 1
                continue
            visited.add(url)
            try:
                await self.pages.fetcher.check(url)  # SSRF gate before the page is ever requested
            except FetchError:
                skipped["unsafe"] += 1
                continue
            try:
                rec = await self.pages.analyze(url, render=render)
            except FetchError as e:
                trail.append({"url": url, "depth": depth, "via": {"parent": parent, "anchor": anchor}, "error": {"code": e.code, "message": e.message}})
                continue
            final = rec["final_url"]
            if final != url:
                if final in visited:
                    skipped["already_visited"] += 1
                    continue
                visited.add(final)
            parent_of[final] = parent
            toks = set(tokenize(rec["title"] + " " + rec["text"][:20000]))
            rel = len(toks & qtok) / len(qtok) if qtok else 0.0
            records.append(rec)
            trail.append({"url": final, "requested_url": url, "depth": depth, "title": rec["title"], "relevance": round(rel, 3),
                          "via": {"parent": parent, "anchor": anchor}, "slices": len(rec["slices"]),
                          "security_flagged": rec["security"]["flagged"]})
            if depth >= max_depth:
                continue
            added = 0
            for l in rec["links"]:
                try:
                    k = normalize_url(l["url"])
                except UnsafeURL:
                    skipped["unsafe"] += 1
                    continue
                if k in visited or k in queued:
                    skipped["already_visited"] += 1
                    continue
                if _BINARY.search(urlsplit(k).path):
                    skipped["binary"] += 1
                    continue
                if same_site_only and registered_domain(urlsplit(k).hostname or "") not in root_domains:
                    skipped["off_site"] += 1
                    continue
                sc = link_score(l["text"], k, qtok, rel, l["in_boilerplate"])
                if sc < min_link_score:
                    skipped["low_score"] += 1
                    continue
                queued.add(k)
                heapq.heappush(heap, (-sc, next(counter), k, depth + 1, final, l["text"]))
                added += 1
                if added >= 12:
                    break

        def chain(u: str) -> list[str]:
            out = []
            while u:
                out.append(u)
                u = parent_of.get(u)
            return out[::-1]

        prov = {r["final_url"]: chain(r["final_url"]) for r in records}
        evidence = build_evidence(records, query, provenance=prov)
        return {
            "query": query,
            "seeds": seeds,
            "limits": {"max_depth": max_depth, "max_pages": max_pages, "same_site_only": same_site_only},
            "trail": trail,
            "stats": {"pages_fetched": len(records), "page_limit_reached": len(visited) >= max_pages and bool(heap), "skipped": skipped},
            **evidence,
        }

"""Pluggable candidate providers. VERITY never hard-codes sites: candidates come from a provider."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx

from .bm25 import BM25
from .config import Settings
from .store import Store
from .textutil import tokenize

log = logging.getLogger("verity.providers")


@dataclass
class Candidate:
    url: str
    title: str = ""
    snippet: str = ""
    providers: list = field(default_factory=list)
    provider_rank: int = 0


class LocalIndexProvider:
    """BM25 over every page VERITY has already fetched (grows via /inspect, /index, /research)."""

    name = "local"

    def __init__(self, store: Store):
        self.store = store

    async def search(self, query: str, limit: int) -> list[Candidate]:
        pages = self.store.all_pages()
        if not pages:
            return []
        q = tokenize(query)
        docs = [tokenize(p["title"]) * 3 + tokenize(p["text"][:20000]) for p in pages]
        scores = BM25(docs).scores(q)
        ranked = sorted(zip(scores, pages), key=lambda t: -t[0])
        return [Candidate(p["final_url"], p["title"], "", [self.name], i) for i, (s, p) in enumerate(ranked[:limit]) if s > 0]


class SearxngProvider:
    """SearXNG JSON API (self-hosted meta search). Requires VERITY_SEARXNG_URL. Not tested against a live instance."""

    name = "searxng"

    def __init__(self, settings: Settings):
        self.base = settings.searxng_url.rstrip("/")

    async def search(self, query: str, limit: int) -> list[Candidate]:
        if not self.base:
            raise RuntimeError("VERITY_SEARXNG_URL is not set")
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{self.base}/search", params={"q": query, "format": "json"})
            r.raise_for_status()
        return [Candidate(x["url"], x.get("title", ""), x.get("content", ""), [self.name], i)
                for i, x in enumerate(r.json().get("results", [])[:limit]) if x.get("url")]


class BraveProvider:
    """Brave Search API. Requires VERITY_BRAVE_API_KEY (never logged). Not tested against the live API."""

    name = "brave"

    def __init__(self, settings: Settings):
        self._key = settings.brave_api_key

    async def search(self, query: str, limit: int) -> list[Candidate]:
        if not self._key:
            raise RuntimeError("VERITY_BRAVE_API_KEY is not set")
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://api.search.brave.com/res/v1/web/search",
                            params={"q": query, "count": min(limit, 20)},
                            headers={"X-Subscription-Token": self._key, "Accept": "application/json"})
            r.raise_for_status()
        res = r.json().get("web", {}).get("results", [])
        return [Candidate(x["url"], x.get("title", ""), x.get("description", ""), [self.name], i)
                for i, x in enumerate(res[:limit]) if x.get("url")]


def build_providers(settings: Settings, store: Store) -> dict:
    return {"local": LocalIndexProvider(store), "searxng": SearxngProvider(settings), "brave": BraveProvider(settings)}

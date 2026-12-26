"""/find: candidate discovery, fetching, BM25 + signal ranking, duplicate suppression."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from .bm25 import BM25, normalized
from .config import Settings
from .fetcher import FetchError
from .injection import scan_text
from .pages import PageService
from .providers import Candidate
from .ranking import (QueryInfo, analyze_query, authority_signal, combine, freshness_signal,
                      quality_signal, spam_signal)
from .ssrf import UnsafeURL, normalize_url
from .temporal import detect_supersession
from .textutil import hamming, sentences, simhash, tokenize

log = logging.getLogger("verity.find")


@dataclass
class Item:
    cand: Candidate
    key: str
    record: dict | None = None
    error: str | None = None
    score: float = 0.0
    detail: dict = field(default_factory=dict)


def best_snippet(record: dict, q: QueryInfo, max_chars: int = 320) -> tuple[str, str | None]:
    qset = set(q.tokens)
    best, best_s, best_sid = "", 0.0, None
    for s in record["slices"]:
        for sent in (sentences(s["content"]) or [s["content"]])[:60]:
            if "VERITY removed" in sent or scan_text(sent):
                continue
            toks = set(tokenize(sent))
            if not qset:
                continue
            overlap = len(toks & qset) / len(qset)
            score = overlap + (0.05 if s["content_type"] in ("table", "list") else 0)
            if score > best_s:
                best, best_s, best_sid = sent, score, s["slice_id"]
    if not best:
        first = next((s for s in record["slices"] if not s["security"]["sanitized"]), None)
        if first:
            return first["preview"], first["slice_id"]
        return record.get("description", ""), None
    return (best[:max_chars] + ("…" if len(best) > max_chars else "")), best_sid


class FindService:
    def __init__(self, settings: Settings, pages: PageService, providers: dict):
        self.s = settings
        self.pages = pages
        self.providers = providers

    async def find(self, query: str, limit: int = 10, seed_urls: list[str] | None = None,
                   providers: list[str] | None = None, fetch: bool = True, render: str = "never") -> dict:
        t0 = time.perf_counter()
        q = analyze_query(query)
        suppressed: list[dict] = []
        cands: dict[str, Candidate] = {}
        reports: list[dict] = []

        for i, u in enumerate(seed_urls or []):
            try:
                k = normalize_url(u)
            except UnsafeURL as e:
                suppressed.append({"url": u, "reason": f"rejected: {e}"})
                continue
            cands.setdefault(k, Candidate(k, providers=["seed"], provider_rank=i))

        names = providers if providers is not None else list(self.s.search_providers)

        async def run(name: str):
            p = self.providers.get(name)
            if not p:
                return name, None, f"unknown provider '{name}'"
            try:
                return name, await asyncio.wait_for(p.search(query, max(limit * 3, 10)), 15), None
            except Exception as e:
                log.warning("provider failed", extra={"provider": name, "error": type(e).__name__})
                return name, None, f"{type(e).__name__}: {e}"

        for name, res, err in await asyncio.gather(*(run(n) for n in names)):
            reports.append({"name": name, "status": "error" if err else "ok", "candidates": len(res or []), "error": err})
            for c in res or []:
                try:
                    k = normalize_url(c.url)
                except UnsafeURL as e:
                    suppressed.append({"url": c.url, "reason": f"rejected: {e}"})
                    continue
                if k in cands:
                    cands[k].providers = sorted(set(cands[k].providers + c.providers))
                    cands[k].title = cands[k].title or c.title
                    cands[k].snippet = cands[k].snippet or c.snippet
                else:
                    c.url = k
                    cands[k] = c

        # order: seeds first, then by provider rank
        ordered = sorted(cands.items(), key=lambda kv: (0 if "seed" in kv[1].providers else 1, kv[1].provider_rank))
        items = [Item(c, k) for k, c in ordered]

        if fetch:
            sem = asyncio.Semaphore(self.s.max_concurrency)
            to_fetch = [it for it in items if "seed" in it.cand.providers] + [it for it in items if "seed" not in it.cand.providers]
            to_fetch = to_fetch[: max(self.s.fetch_top_n, sum(1 for it in items if "seed" in it.cand.providers))]

            async def get(it: Item):
                async with sem:
                    try:
                        it.record = await self.pages.analyze(it.key, render=render)
                    except FetchError as e:
                        it.error = e.code
                        suppressed.append({"url": it.key, "reason": f"fetch failed: {e.code}: {e.message}"})

            await asyncio.gather(*(get(it) for it in to_fetch))

        usable = [it for it in items if it.record is not None or (not fetch and it.error is None)]
        for it in items:
            if it not in usable and it.error is None:
                suppressed.append({"url": it.key, "reason": "not fetched (beyond fetch_top_n)"})
        self._score(usable, q)
        usable.sort(key=lambda it: -it.score)

        # duplicate suppression (exact content hash, canonical URL, or simhash near-duplicate)
        kept: list[Item] = []
        dups: dict[str, list[str]] = {}
        for it in usable:
            dup_of = None
            if it.record is not None:
                for k in kept:
                    if k.record is None:
                        continue
                    a, b = it.record, k.record
                    same_canon = a.get("canonical") and normalize_safe(a["canonical"]) == normalize_safe(b["final_url"])
                    if a["content_hash"] == b["content_hash"] or same_canon or (
                        it.detail["sim_tokens"] >= 30 and hamming(it.detail["simhash"], k.detail["simhash"]) <= 3) or \
                            containment(it.detail["shingles"], k.detail["shingles"]) >= 0.8:
                        dup_of = k
                        break
            if dup_of is not None:
                dups.setdefault(dup_of.key, []).append(it.record["final_url"])
                suppressed.append({"url": it.record["final_url"], "reason": f"duplicate of {dup_of.record['final_url']}"})
            else:
                kept.append(it)

        results = [self._result(rank, it, q, dups.get(it.key, [])) for rank, it in enumerate(kept[:limit], 1)]
        return {
            "query": query,
            "query_analysis": {"tokens": q.tokens, "years": q.years, "temporal_intent": q.temporal_intent},
            "results": results,
            "suppressed": suppressed,
            "providers": reports,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    # ------------------------------------------------------------------
    def _score(self, items: list[Item], q: QueryInfo) -> None:
        if not items:
            return
        docs = []
        for it in items:
            r = it.record
            title = r["title"] if r else it.cand.title
            body = r["text"][:30000] if r else ""
            docs.append(tokenize(title) * 3 + tokenize(it.cand.snippet) * 2 + tokenize(body))
        raw = BM25(docs).scores(q.tokens)
        norm = normalized(raw)
        sup = detect_supersession([it.record for it in items if it.record]) if len(items) > 1 else {}
        qset = set(q.tokens)
        for it, d, rs, ns in zip(items, docs, raw, norm):
            r = it.record
            coverage = len(qset & set(d)) / len(qset) if qset else 0.0
            if r is None:  # unfetched: only provider title/snippet; cannot verify anything
                it.score = round(0.5 * ns * (0.4 + 0.6 * coverage), 4)
                it.detail = {"signals": {"bm25": round(rs, 4), "bm25_normalized": round(ns, 4), "coverage": round(coverage, 3),
                                         "note": "not fetched; ranked on provider title/snippet only"},
                             "explanation": ["not fetched: ranked by provider title/snippet only"], "simhash": 0, "sim_tokens": 0, "shingles": frozenset()}
                continue
            auth, primary, auth_r = authority_signal(r["final_url"], r["source_type"], q)
            qual, qual_r = quality_signal(r)
            fresh, fresh_r = freshness_signal(r, q)
            spam, spam_r = spam_signal(r)
            inj = r["security"]["risk"]
            sup_info = sup.get(r["final_url"])
            score, parts = combine(ns, coverage, auth, qual, fresh, spam, inj, sup_info is not None, q)
            expl = [f"BM25 {rs:.2f} (normalized {ns:.2f}), query-term coverage {coverage:.0%}"] + auth_r + [f"quality: {x}" for x in qual_r] + [f"freshness: {fresh_r}"]
            if spam_r:
                expl += [f"spam penalty ({spam:.2f}): {x}" for x in spam_r]
            if inj:
                expl.append(f"prompt-injection risk {inj:.2f}: content quarantined/flagged")
            if sup_info:
                expl.append(f"superseded by {sup_info['superseded_by']} ({sup_info['basis']}); ranking reduced, not removed")
            tokens = tokenize(r["text"], do_stem=False)
            it.score = score
            it.detail = {
                "signals": {"bm25": round(rs, 4), "bm25_normalized": round(ns, 4), "coverage": round(coverage, 3),
                            "authority": round(auth, 3), "primary_source_hint": primary, "quality": round(qual, 3),
                            "freshness": round(fresh, 3), "spam": round(spam, 3), "injection_risk": inj,
                            "superseded": sup_info is not None},
                "explanation": expl, "combine": parts, "superseded": sup_info,
                "simhash": simhash(tokens), "sim_tokens": len(tokens), "shingles": shingles(tokens),
            }

    def _result(self, rank: int, it: Item, q: QueryInfo, dups: list[str]) -> dict:
        r = it.record
        if r is None:
            return {
                "rank": rank, "url": it.key, "title": it.cand.title, "snippet": it.cand.snippet, "source_type": "unknown",
                "dates": {}, "retrieval": {"providers": it.cand.providers, "fetched": False},
                "ranking": {"score": it.score, **{k: v for k, v in it.detail.items() if k in ("signals", "explanation")}},
                "security": {"flagged": False, "risk": 0.0, "findings": []}, "best_slice_id": None, "duplicates": dups,
            }
        snippet, sid = best_snippet(r, q)
        return {
            "rank": rank,
            "url": r["final_url"],
            "title": r["title"] or it.cand.title,
            "snippet": snippet or it.cand.snippet,
            "source_type": r["source_type"],
            "dates": {k: r["dates"].get(k) for k in ("published", "modified", "header_last_modified", "retrieved")} | {"sources": r["dates"].get("sources", {})},
            "retrieval": {"providers": it.cand.providers, "fetched": True, "status_code": r["status_code"], "from_cache": r.get("from_cache", False),
                          "rendered": r["render"]["used"], "fetched_at": r["fetched_at"], "redirected": r["url"] != r["final_url"]},
            "ranking": {"score": it.score, "signals": it.detail["signals"], "explanation": it.detail["explanation"],
                        "combine": it.detail["combine"], "superseded_by": (it.detail.get("superseded") or {}).get("superseded_by")},
            "staleness": r["staleness"],
            "security": {"flagged": r["security"]["flagged"], "risk": r["security"]["risk"], "findings": r["security"]["findings"][:5],
                         "sanitized": r["security"]["sanitized"]},
            "best_slice_id": sid,
            "duplicates": dups,
        }


def shingles(tokens: list[str], n: int = 5) -> frozenset:
    return frozenset(hash(" ".join(tokens[i : i + n])) for i in range(max(0, len(tokens) - n + 1)))


def containment(a: frozenset, b: frozenset, min_size: int = 20) -> float:
    """Fraction of the smaller document's shingles found in the other (catches partial copies/mirrors)."""
    small = min(len(a), len(b))
    if small < min_size:
        return 0.0
    return len(a & b) / small


def normalize_safe(u: str) -> str:
    try:
        return normalize_url(u)
    except UnsafeURL:
        return ""

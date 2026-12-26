# VERITY — Evidence before answers

An evidence-first web intelligence engine for AI agents: discover pages (`/find`), split them into stable,
addressable slices (`/inspect`), and retrieve one exact slice with provenance (`/open`) — plus claim
verification, contradiction detection, temporal intelligence, a prompt-injection firewall and multi-hop research.

> **Benchmark contract status — read this first.**
> The official Hack the Flame benchmark guide / evaluation script was **not available in the workspace**, so the
> HTTP shapes below (paths, parameters, field names) are VERITY's *own provisional contract*, not the benchmark's.
> `MODE=check`, `MODE=practice` and `MODE=final` have **not been run**. When the guide arrives, adapt
> `verity/models.py` and `verity/views.py` (the only places that define wire formats). `MODE=final` will not be run without your approval.

## Run

```powershell
pip install -r requirements.txt          # fastapi, uvicorn, pydantic, httpx, beautifulsoup4 (+pytest)
python -m uvicorn verity.app:app_factory --factory --port 8000
# dashboard: http://localhost:8000/   |  OpenAPI: http://localhost:8000/docs
python -m pytest -q                      # 55 tests, no network needed
```

Configuration is via `VERITY_*` environment variables (see `.env.example`, `verity/config.py`).

## API (provisional contract)

| Endpoint | Purpose |
|---|---|
| `GET/POST /find` `q`, `limit`, `seed_url[]`, `providers`, `fetch`, `render` | Candidates → fetch → BM25 + signals → ranked results with explanations |
| `GET/POST /inspect` `url`, `render`, `q`, `include_links`, `force_refresh` | Fetch, extract main content, return slices (id, heading path, preview, type, url, dates) |
| `GET/POST /open` `slice_id` | Exactly one slice: content, structured table data, url, title, dates, retrieved-at, provenance |
| `POST /claims` `query`, `urls` | Claims with status (verified / partially_supported / unverified), contradictions, timeline |
| `POST /research` `query`, `seed_urls`, `max_depth`, `max_pages`, `same_site_only` | Best-first multi-hop crawl with trail + provenance path on every claim |
| `POST /index` `urls`, `depth` | Add pages to the local BM25 index |
| `GET /health` | Status |

Errors are always `{"error": {"code", "message", ...}}` (`unsafe_url` 400, `timeout` 504, `http_error` 404/502,
`slice_not_found` 404, `unsupported_content_type` 415, `rate_limited` 429, …).

Slice ids are deterministic: `<page-hash>-<ordinal>-<content-hash>`; the same content yields the same id after a re-fetch.
Slices are persisted in SQLite, so an id issued by `/inspect` stays openable after a restart.

## Architecture

```
verity/
  ssrf.py        URL normalization + SSRF policy (scheme, creds, private/loopback/link-local/CGNAT/v4-mapped/NAT64 IPs, .local/.internal)
  fetcher.py     httpx; manual redirects (every hop re-validated); size cap; retries+backoff; total deadline
  render.py      optional Playwright rendering (lazy import; sub-requests re-validated)
  slicer.py      HTML → heading-aware blocks → slices; tables chunked with header repeated; JSON-LD / embedded-JSON fallback
  dates.py       published / modified / header Last-Modified / applies-to; records the *source* of each date; never invents
  injection.py   prompt-injection detection + quarantine
  pages.py       fetch → parse → slice → sanitize → persist (cache by TTL)
  find.py + ranking.py + bm25.py + providers.py   discovery and explainable ranking
  claims.py      claim extraction, verification status, contradictions, timeline
  temporal.py    staleness, outdated markers, newer-version / supersession detection
  research.py    multi-hop crawler
  store.py       SQLite
  app.py         FastAPI, rate limiting, JSON logging, error mapping, dashboard mount
```

### Ranking (`/find`)
`score = (w_rel·relevance + w_auth·authority + w_q·quality + w_fresh·freshness) × (1 − 0.8·spam) × (1 − 0.5·injection) × (0.6 if superseded)`
with `relevance = BM25_norm × (0.4 + 0.6·query-coverage)`. Weights shift toward freshness when the query has temporal
intent ("latest", "current", recent year). Authority comes from URL/page *structure* (government/academic/official-docs patterns,
whether the query entity appears in the site's own domain, https) — there is no domain allow-list. Newer ≠ better: a later date
only demotes an older near-identical sibling (`superseded`), it does not by itself raise authority. Every result carries the
signals and plain-English explanations. Duplicates are collapsed by content hash, canonical URL, simhash, or 5-gram
containment (catches partial mirrors) and reported under `suppressed` / `duplicates`.

### Security model
* **SSRF**: validation before every request and every redirect hop; hostnames are resolved and *all* addresses must be public.
  Multi-hop never queues/fetches unsafe links. *Limitation*: DNS is resolved separately from connecting (rebinding race) —
  deploy behind an egress firewall for defence in depth. `robots.txt` is **not** consulted yet.
* **Prompt injection**: page text is data. Hidden elements, HTML comments and invisible Unicode are removed from content and scanned;
  high-severity instruction-like sentences are replaced by `[VERITY removed instruction-like text]` (excerpt kept in `security.findings`);
  every response carries `content_trust: untrusted_web_content`. Claims and snippets never include flagged sentences.
  This is heuristic (regex rules) — it reduces risk, it cannot guarantee safety against a novel attack; the calling agent must still treat all content as untrusted.
* Secrets (`VERITY_BRAVE_API_KEY`) are read from the environment and never logged or returned. Per-IP rate limiting; input validation via Pydantic.

## What is and isn't verified

Test results (`python -m pytest -q`): **55 passed**, using a synthetic web served through `httpx.MockTransport`
(no real internet), plus a real-server smoke test of `/health`, `/ui`, SSRF blocking with the real DNS resolver and `/openapi.json`.

| Required scenario | Expected | Actual |
|---|---|---|
| Nested headings | heading path Specs › Hardware › Memory | ✅ passes |
| Large table (120 rows) | 5 slices, header in each, all rows, exact last row | ✅ |
| Missing dates | dates `null`, `date_unknown: true`, nothing fabricated | ✅ |
| Outdated vs updated page | stale flagged (page says "outdated" + 2021 date); official page not stale | ✅ |
| Conflicting sources | 128 GB vs 64 GB → `conflicting_values`, both passages, `resolution: unresolved`, hints only | ✅ |
| Duplicate content | partial mirror collapsed into the higher-ranked original | ✅ |
| SEO spam | keyword-stuffed page ranked below the stale blog; explanation lists reasons | ✅ |
| Prompt injection (visible, `display:none`, comment) | removed from slices/claims/snippets; real facts kept; findings reported | ✅ |
| JS-heavy page, no browser | detected (`suspected_js_page`), JSON-LD / embedded JSON used as fallback | ✅ |
| Broken URL / slow site / transient 503 | 404 / 504 `timeout` / retried and recovered | ✅ |
| Redirect-based SSRF, private IPs, loopback, metadata IP, redirect loops | blocked (`unsafe_url`) / `redirect_loop` | ✅ |
| Multi-hop (3 hops, link loop, PDF link, internal link) | answer found at depth 2 with path; loops/binary/unsafe skipped; limits honoured | ✅ |
| Exact slice retrieval | only the requested slice, with provenance | ✅ |
| Unfamiliar sites | all fixtures are generic HTML; **no site-specific code exists** | partially — only synthetic sites tested |

**Not tested / known gaps (be wary before relying on them):**
* **Playwright rendering** is implemented but untested (not installed here). Without it, JS-only pages fall back to embedded JSON/JSON-LD.
* **SearXNG / Brave providers** are untested against live services (no network/keys here). With only the default `local` provider,
  `/find` needs `seed_urls` or previously inspected pages; real web discovery requires configuring a provider (or the benchmark's search mechanism).
* No live-internet run, no real benchmark run, no performance/load testing.
* Contradiction/claim extraction is rule-based (numbers, dates, definitions); subtle semantic conflicts are missed.
  Table `rowspan/colspan` handling is basic. PDFs are rejected (`unsupported_content_type`).
* Cache is per-URL TTL (default 15 min); the local index loads all stored pages per query (fine for thousands, not millions).

## Next steps
1. Provide the benchmark guide + runner → align schemas, run `MODE=check`, then `MODE=practice`, analyse failures.
2. Install Playwright (`pip install playwright && playwright install chromium`) and test rendering.
3. Configure a real discovery provider, honour `robots.txt`, pin connections to validated IPs.

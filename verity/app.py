"""FastAPI application factory."""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .auth import SESSION_COOKIE, AuthError, AuthStore, LoginRequest, SignupRequest
from .claims import build_evidence
from .config import Settings
from .fetcher import FetchError, Fetcher
from .find import FindService
from .models import (ClaimsRequest, FindRequest, FindResponse, IndexRequest, InspectRequest, InspectResponse,
                     OpenRequest, OpenResponse, RenderMode, ResearchRequest)
from .pages import PageService
from .providers import build_providers
from .research import ResearchService
from .store import Store
from .views import inspect_view, open_view

log = logging.getLogger("verity.api")
STATIC = Path(__file__).parent / "static"

HTTP_FOR = {"unsafe_url": 400, "dns_error": 502, "timeout": 504, "http_error": 502, "network_error": 502,
            "unsupported_content_type": 415, "redirect_loop": 508, "too_many_redirects": 508}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        for k, v in record.__dict__.items():
            if k not in logging.LogRecord("", 0, "", 0, "", (), None).__dict__ and k not in ("message", "asctime"):
                d[k] = v
        return json.dumps(d, default=str)


def setup_logging(level: str) -> None:
    root = logging.getLogger("verity")
    if not any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        h = logging.StreamHandler()
        h.setFormatter(JsonFormatter())
        root.addHandler(h)
    root.setLevel(level)
    root.propagate = False


def error_response(code: str, message: str, status: int, **extra) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


def create_app(settings: Settings | None = None, *, transport=None, resolver=None) -> FastAPI:
    settings = settings or Settings.from_env()
    setup_logging(settings.log_level)
    store = Store(settings.db_path)
    auth = AuthStore(store._db, store._lock, session_ttl_days=settings.session_ttl_days)
    fetcher = Fetcher(settings, transport=transport, resolver=resolver)
    pages = PageService(settings, fetcher, store)
    finder = FindService(settings, pages, build_providers(settings, store))
    researcher = ResearchService(pages, finder)

    app = FastAPI(title="VERITY", version=__version__, description="Evidence before answers.")
    app.state.settings, app.state.store, app.state.pages, app.state.auth = settings, store, pages, auth

    @app.on_event("shutdown")
    async def _close() -> None:  # pragma: no cover
        await fetcher.aclose()
        store.close()

    hits: dict[str, deque] = defaultdict(deque)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        path = request.url.path
        if settings.rate_limit_per_minute > 0 and path not in ("/health",) and not path.startswith("/ui"):
            ip = request.client.host if request.client else "unknown"
            q = hits[ip]
            now = time.monotonic()
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= settings.rate_limit_per_minute:
                r = error_response("rate_limited", "Too many requests", 429)
                r.headers["Retry-After"] = "30"
                return r
            q.append(now)
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        log.info("request", extra={"request_id": rid, "method": request.method, "path": path, "status": response.status_code,
                                   "ms": round((time.perf_counter() - t0) * 1000, 1)})
        return response

    @app.exception_handler(FetchError)
    async def fetch_error(_: Request, e: FetchError):
        extra = {"url": e.url}
        if e.upstream_status:
            extra["upstream_status"] = e.upstream_status
        status = 404 if (e.code == "http_error" and e.upstream_status in (404, 410)) else HTTP_FOR.get(e.code, 502)
        return error_response(e.code, e.message, status, **extra)

    @app.exception_handler(AuthError)
    async def auth_error(_: Request, e: AuthError):
        return error_response(e.code, e.message, e.status)

    def _current_user(request: Request) -> dict | None:
        return auth.get_session_user(request.cookies.get(SESSION_COOKIE))

    def _set_session_cookie(resp: JSONResponse, token: str, *, persistent: bool) -> None:
        kwargs = {
            "key": SESSION_COOKIE,
            "value": token,
            "httponly": True,
            "samesite": "lax",
            "secure": settings.cookie_secure,
            "path": "/",
        }
        if persistent:
            kwargs["max_age"] = auth.session_ttl_seconds
        resp.set_cookie(**kwargs)

    @app.post("/auth/signup")
    async def auth_signup(body: SignupRequest):
        user, token = auth.signup(body.name, body.email, body.password)
        resp = JSONResponse({"authenticated": True, "user": user}, status_code=201)
        _set_session_cookie(resp, token, persistent=True)
        return resp

    @app.post("/auth/login")
    async def auth_login(body: LoginRequest):
        user, token = auth.login(body.email, body.password, remember_me=body.remember_me)
        resp = JSONResponse({"authenticated": True, "user": user})
        _set_session_cookie(resp, token, persistent=body.remember_me)
        return resp

    @app.post("/auth/logout")
    async def auth_logout(request: Request):
        auth.logout(request.cookies.get(SESSION_COOKIE))
        resp = JSONResponse({"authenticated": False, "user": None})
        resp.delete_cookie(key=SESSION_COOKIE, path="/")
        return resp

    @app.get("/auth/me")
    async def auth_me(request: Request):
        user = _current_user(request)
        return {"authenticated": user is not None, "user": user}

    @app.get("/health")
    async def health():
        return {"status": "ok", "version": __version__, "providers": list(settings.search_providers),
                "js_rendering": pages.renderer.is_available(), "private_network_allowed": settings.allow_private_network}

    @app.get("/stats")
    async def stats():
        recs = store.all_pages()
        by_type: dict[str, int] = defaultdict(int)
        summaries = []
        total_slices = 0
        total_tables = 0
        flagged_pages = 0
        dated_pages = 0
        stale_pages = 0
        for rec in recs:
            st = rec.get("source_type", "web")
            by_type[st] += 1
            sc = len(rec.get("slices", []))
            tc = rec.get("stats", {}).get("tables", 0)
            total_slices += sc
            total_tables += tc
            flagged = bool(rec.get("security", {}).get("flagged"))
            if flagged:
                flagged_pages += 1
            dates = rec.get("dates") or {}
            has_date = bool(dates.get("published") or dates.get("modified") or dates.get("header_last_modified"))
            if has_date:
                dated_pages += 1
            is_stale = bool((rec.get("staleness") or {}).get("is_stale"))
            if is_stale:
                stale_pages += 1
            first_preview = (rec["slices"][0]["preview"] if rec.get("slices") else rec.get("description", ""))[:180]
            summaries.append({
                "url": rec.get("final_url") or rec.get("url"),
                "title": rec.get("title") or rec.get("final_url"),
                "preview": first_preview,
                "source_type": st,
                "slice_count": sc,
                "table_count": tc,
                "published": dates.get("published"),
                "modified": dates.get("modified"),
                "header_last_modified": dates.get("header_last_modified"),
                "fetched_at": rec.get("fetched_at"),
                "is_stale": is_stale,
                "flagged": flagged,
                "risk": rec.get("security", {}).get("risk", 0.0),
                "finding_count": len(rec.get("security", {}).get("findings", [])),
                "sanitized": bool(rec.get("security", {}).get("sanitized")),
                "hidden_chars_removed": rec.get("security", {}).get("hidden_content_removed_chars", 0),
                "rendered_js": bool((rec.get("render") or {}).get("used")),
                "suspected_js": bool((rec.get("render") or {}).get("suspected_js_page")),
            })
        summaries.sort(key=lambda x: x.get("fetched_at") or "", reverse=True)
        return {
            "pages_indexed": len(recs),
            "slices_stored": total_slices,
            "tables_extracted": total_tables,
            "flagged_pages": flagged_pages,
            "dated_pages": dated_pages,
            "stale_pages": stale_pages,
            "source_types": dict(sorted(by_type.items(), key=lambda kv: -kv[1])),
            "pages": summaries,
        }

    # ------------------------------------------------------------------ /find
    async def do_find(r: FindRequest):
        return await finder.find(r.query, r.limit, r.seed_urls, r.providers, r.fetch, r.render)

    @app.get("/find", response_model=FindResponse)
    async def find_get(q: str | None = Query(None, max_length=500), query: str | None = Query(None, max_length=500),
                       limit: int = Query(10, ge=1, le=50), seed_url: list[str] = Query(default=[]),
                       provider: list[str] | None = Query(default=None), fetch: bool = True, render: RenderMode = "never"):
        text = q or query
        if not text:
            raise HTTPException(422, "query parameter 'q' is required")
        return await do_find(FindRequest(query=text, limit=limit, seed_urls=seed_url, providers=provider, fetch=fetch, render=render))

    @app.post("/find", response_model=FindResponse)
    async def find_post(body: FindRequest):
        return await do_find(body)

    # ------------------------------------------------------------------ /inspect
    async def do_inspect(r: InspectRequest):
        rec = await pages.analyze(r.url, render=r.render, force=r.force_refresh)
        return inspect_view(rec, r.query, r.include_links)

    @app.get("/inspect", response_model=InspectResponse)
    async def inspect_get(url: str = Query(..., max_length=2048), render: RenderMode = "auto", q: str | None = Query(None, max_length=500),
                          include_links: bool = False, force_refresh: bool = False):
        return await do_inspect(InspectRequest(url=url, render=render, query=q, include_links=include_links, force_refresh=force_refresh))

    @app.post("/inspect", response_model=InspectResponse)
    async def inspect_post(body: InspectRequest):
        return await do_inspect(body)

    # ------------------------------------------------------------------ /open
    def do_open(slice_id: str):
        payload = store.get_slice(slice_id)
        if not payload:
            return error_response("slice_not_found", "Unknown slice_id. Call /inspect on the page first; ids are issued by /inspect.", 404, slice_id=slice_id)
        return open_view(payload)

    @app.get("/open", response_model=OpenResponse, responses={404: {"description": "slice_not_found"}})
    async def open_get(slice_id: str = Query(..., min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")):
        return do_open(slice_id)

    @app.post("/open", response_model=OpenResponse, responses={404: {"description": "slice_not_found"}})
    async def open_post(body: OpenRequest):
        return do_open(body.slice_id)

    # ------------------------------------------------------------------ evidence extras
    @app.post("/claims")
    async def claims(body: ClaimsRequest):
        urls = list(body.urls)
        if not urls:
            found = await finder.find(body.query, limit=body.max_pages, render=body.render)
            urls = [r["url"] for r in found["results"]]
        import asyncio

        async def get(u):
            try:
                return await pages.analyze(u, render=body.render)
            except FetchError:
                return None

        recs = [r for r in await asyncio.gather(*(get(u) for u in urls[: body.max_pages])) if r]
        return {"query": body.query, **build_evidence(recs, body.query)}

    @app.post("/research")
    async def research(body: ResearchRequest):
        return await researcher.research(body.query, body.seed_urls, body.max_depth, body.max_pages, body.same_site_only, body.render)

    @app.post("/index")
    async def index(body: IndexRequest):
        res = await researcher.research("", body.urls, body.depth, body.max_pages, False, "never", min_link_score=-1.0)
        return {"indexed": [t["url"] for t in res["trail"] if "error" not in t], "errors": [t for t in res["trail"] if "error" in t]}

    # ------------------------------------------------------------------ UI & Auth Pages
    if STATIC.exists():
        def _page(filename: str) -> FileResponse:
            return FileResponse(STATIC / filename, headers={"Cache-Control": "no-store"})

        @app.get("/", include_in_schema=False)
        async def root(request: Request):
            target = "/dashboard" if _current_user(request) else "/login"
            return RedirectResponse(target, status_code=302)

        @app.get("/login", include_in_schema=False)
        async def login_page(request: Request):
            if _current_user(request):
                return RedirectResponse("/dashboard", status_code=302)
            return _page("login.html")

        @app.get("/signup", include_in_schema=False)
        async def signup_page(request: Request):
            if _current_user(request):
                return RedirectResponse("/dashboard", status_code=302)
            return _page("signup.html")

        @app.get("/dashboard", include_in_schema=False)
        async def dashboard_page(request: Request):
            if not _current_user(request):
                return RedirectResponse("/login", status_code=302)
            return _page("index.html")

        # Prevent bypassing auth guards via direct /ui/ or HTML file paths
        @app.get("/ui", include_in_schema=False)
        @app.get("/ui/", include_in_schema=False)
        @app.get("/ui/index.html", include_in_schema=False)
        async def ui_redirect(request: Request):
            target = "/dashboard" if _current_user(request) else "/login"
            return RedirectResponse(target, status_code=302)

        @app.get("/ui/login.html", include_in_schema=False)
        async def ui_login_redirect(request: Request):
            target = "/dashboard" if _current_user(request) else "/login"
            return RedirectResponse(target, status_code=302)

        @app.get("/ui/signup.html", include_in_schema=False)
        async def ui_signup_redirect(request: Request):
            target = "/dashboard" if _current_user(request) else "/signup"
            return RedirectResponse(target, status_code=302)

        # Serve static assets (CSS, JS, media) with html=False so index.html isn't exposed unguarded
        app.mount("/ui", StaticFiles(directory=STATIC, html=False), name="ui")

    return app


def app_factory() -> FastAPI:  # uvicorn --factory verity.app:app_factory
    return create_app()

"""Environment-based configuration. All variables are prefixed with VERITY_."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _num(name: str, default, cast):
    v = os.getenv(name)
    if v is None or v == "":
        return default
    try:
        return cast(v)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    db_path: str = "verity.db"
    user_agent: str = "VERITY/0.1 (evidence-first research agent)"
    # network
    connect_timeout: float = 5.0
    read_timeout: float = 10.0
    total_timeout: float = 20.0
    max_bytes: int = 5_000_000
    max_redirects: int = 5
    retries: int = 2
    retry_backoff: float = 0.3
    cache_ttl_seconds: int = 900
    allow_private_network: bool = False  # NEVER enable in production
    # rendering
    render_min_chars: int = 400
    render_timeout: float = 20.0
    # search
    search_providers: tuple = ("local",)
    searxng_url: str = ""
    brave_api_key: str = ""  # secret: never logged or returned
    fetch_top_n: int = 8
    max_concurrency: int = 6
    # api
    rate_limit_per_minute: int = 120
    log_level: str = "INFO"
    # auth
    cookie_secure: bool = False  # set True when serving over HTTPS
    session_ttl_days: int = 7
    # slicing
    max_slice_chars: int = 1500
    table_rows_per_slice: int = 25
    # temporal
    stale_after_days: int = 730

    @classmethod
    def from_env(cls) -> "Settings":
        e = "VERITY_"
        providers = tuple(
            p.strip().lower()
            for p in os.getenv(e + "SEARCH_PROVIDERS", "local").split(",")
            if p.strip()
        )
        return cls(
            db_path=os.getenv(e + "DB_PATH", cls.db_path),
            user_agent=os.getenv(e + "USER_AGENT", cls.user_agent),
            connect_timeout=_num(e + "CONNECT_TIMEOUT", cls.connect_timeout, float),
            read_timeout=_num(e + "READ_TIMEOUT", cls.read_timeout, float),
            total_timeout=_num(e + "TOTAL_TIMEOUT", cls.total_timeout, float),
            max_bytes=_num(e + "MAX_BYTES", cls.max_bytes, int),
            max_redirects=_num(e + "MAX_REDIRECTS", cls.max_redirects, int),
            retries=_num(e + "RETRIES", cls.retries, int),
            cache_ttl_seconds=_num(e + "CACHE_TTL", cls.cache_ttl_seconds, int),
            allow_private_network=_bool(e + "ALLOW_PRIVATE_NETWORK", False),
            render_min_chars=_num(e + "RENDER_MIN_CHARS", cls.render_min_chars, int),
            search_providers=providers or ("local",),
            searxng_url=os.getenv(e + "SEARXNG_URL", ""),
            brave_api_key=os.getenv(e + "BRAVE_API_KEY", ""),
            fetch_top_n=_num(e + "FETCH_TOP_N", cls.fetch_top_n, int),
            max_concurrency=_num(e + "MAX_CONCURRENCY", cls.max_concurrency, int),
            rate_limit_per_minute=_num(e + "RATE_LIMIT_PER_MINUTE", cls.rate_limit_per_minute, int),
            log_level=os.getenv(e + "LOG_LEVEL", "INFO").upper(),
            cookie_secure=_bool(e + "COOKIE_SECURE", False),
            session_ttl_days=_num(e + "SESSION_TTL_DAYS", cls.session_ttl_days, int),
            max_slice_chars=_num(e + "MAX_SLICE_CHARS", cls.max_slice_chars, int),
            table_rows_per_slice=_num(e + "TABLE_ROWS_PER_SLICE", cls.table_rows_per_slice, int),
            stale_after_days=_num(e + "STALE_AFTER_DAYS", cls.stale_after_days, int),
        )

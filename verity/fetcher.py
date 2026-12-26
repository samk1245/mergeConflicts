"""HTTP fetching with manual, validated redirects, size caps, retries and timeouts."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
from bs4 import UnicodeDammit

from .config import Settings
from .ssrf import Resolver, UnsafeURL, validate_url

log = logging.getLogger("verity.fetch")

TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain", "application/json")
REDIRECTS = {301, 302, 303, 307, 308}


class FetchError(Exception):
    def __init__(self, code: str, message: str, url: str = "", upstream_status: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.url = url
        self.upstream_status = upstream_status


@dataclass
class FetchResult:
    url: str
    final_url: str
    status_code: int
    content_type: str
    text: str
    headers: dict
    redirect_chain: list = field(default_factory=list)
    fetched_at: str = ""
    truncated: bool = False
    elapsed_ms: float = 0.0


class Fetcher:
    def __init__(self, settings: Settings, *, transport=None, resolver: Resolver | None = None):
        self.s = settings
        self._resolver = resolver
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(settings.read_timeout, connect=settings.connect_timeout),
            headers={
                "User-Agent": settings.user_agent,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,application/json;q=0.5,*/*;q=0.3",
                "Accept-Language": "en;q=0.9,*;q=0.5",
            },
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def check(self, url: str) -> str:
        try:
            return await validate_url(url, self.s, self._resolver)
        except UnsafeURL as e:
            raise FetchError(e.code, str(e), url) from None

    async def fetch(self, url: str) -> FetchResult:
        t0 = time.perf_counter()
        try:
            res = await asyncio.wait_for(self._fetch(url), self.s.total_timeout)
        except asyncio.TimeoutError:
            raise FetchError("timeout", f"Fetch exceeded {self.s.total_timeout}s", url) from None
        res.elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return res

    async def _fetch(self, url: str) -> FetchResult:
        current = await self.check(url)
        chain = [current]
        for _ in range(self.s.max_redirects + 1):
            status, headers, body, truncated = await self._get_with_retries(current)
            if status in REDIRECTS and headers.get("location"):
                nxt = await self.check(urljoin(current, headers["location"]))  # SSRF check on every hop
                if nxt in chain:
                    raise FetchError("redirect_loop", "Redirect loop detected", url)
                chain.append(nxt)
                current = nxt
                continue
            break
        else:
            raise FetchError("too_many_redirects", f"More than {self.s.max_redirects} redirects", url)

        if status >= 400:
            raise FetchError("http_error", f"Upstream returned HTTP {status}", current, upstream_status=status)
        ctype = headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype and not any(ctype == t for t in TEXT_TYPES):
            raise FetchError("unsupported_content_type", f"Content-Type '{ctype}' is not supported", current)
        text = self._decode(body, headers.get("content-type", ""))
        return FetchResult(
            url=chain[0],
            final_url=current,
            status_code=status,
            content_type=ctype or "text/html",
            text=text,
            headers=headers,
            redirect_chain=chain,
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            truncated=truncated,
        )

    async def _get_with_retries(self, url: str):
        last: Exception | None = None
        for attempt in range(self.s.retries + 1):
            try:
                status, headers, body, truncated = await self._get_once(url)
                if status in (429, 502, 503, 504) and attempt < self.s.retries:
                    await asyncio.sleep(self._delay(headers, attempt))
                    continue
                return status, headers, body, truncated
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = e
                if attempt < self.s.retries:
                    await asyncio.sleep(self.s.retry_backoff * (2**attempt))
        if isinstance(last, httpx.TimeoutException):
            raise FetchError("timeout", "Upstream timed out", url)
        raise FetchError("network_error", f"Network error: {type(last).__name__}", url)

    def _delay(self, headers: dict, attempt: int) -> float:
        ra = headers.get("retry-after", "")
        if ra.isdigit():
            return min(float(ra), 2.0)
        return self.s.retry_backoff * (2**attempt)

    async def _get_once(self, url: str):
        async with self._client.stream("GET", url) as r:
            chunks, size, truncated = [], 0, False
            async for chunk in r.aiter_bytes():
                size += len(chunk)
                if size > self.s.max_bytes:
                    chunks.append(chunk[: len(chunk) - (size - self.s.max_bytes)])
                    truncated = True
                    break
                chunks.append(chunk)
            headers = {k.lower(): v for k, v in r.headers.items()}
            return r.status_code, headers, b"".join(chunks), truncated

    @staticmethod
    def _decode(body: bytes, content_type: str) -> str:
        charset = None
        if "charset=" in content_type.lower():
            charset = content_type.lower().split("charset=")[1].split(";")[0].strip(" \"'")
        if charset:
            try:
                return body.decode(charset, errors="replace")
            except LookupError:
                pass
        return UnicodeDammit(body, is_html=True).unicode_markup or body.decode("utf-8", errors="replace")

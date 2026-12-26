"""Optional JavaScript rendering via Playwright (lazy import; absent by default)."""
from __future__ import annotations

import logging

from .config import Settings

log = logging.getLogger("verity.render")


class Renderer:
    """Renders a page in headless Chromium. Every sub-request is re-validated against the SSRF policy."""

    def __init__(self, settings: Settings, check_url):
        self.s = settings
        self._check = check_url
        self.available: bool | None = None

    def is_available(self) -> bool:
        if self.available is None:
            try:
                import playwright.async_api  # noqa: F401

                self.available = True
            except ImportError:
                self.available = False
        return self.available

    async def render(self, url: str) -> tuple[str | None, str]:
        if not self.is_available():
            return None, "playwright_not_installed"
        from playwright.async_api import async_playwright

        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    ctx = await browser.new_context(user_agent=self.s.user_agent, accept_downloads=False)
                    page = await ctx.new_page()

                    async def guard(route):
                        try:
                            await self._check(route.request.url)
                        except Exception:
                            await route.abort()
                            return
                        await route.continue_()

                    await page.route("**/*", guard)
                    await page.goto(url, wait_until="networkidle", timeout=int(self.s.render_timeout * 1000))
                    return await page.content(), "ok"
                finally:
                    await browser.close()
        except Exception as e:  # pragma: no cover - needs a browser
            log.warning("render failed", extra={"url": url, "error": type(e).__name__})
            return None, f"render_failed:{type(e).__name__}"

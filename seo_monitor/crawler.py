"""Polite HTTP access: one request at a time, at most one per second."""
import gzip
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable

import httpx

from .config import Settings
from .parser import clean, normalize_url, parse_page

TEMPORARY = {429, 500, 502, 503, 504}
MAX_REDIRECTS = 5


class Crawler:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings
        self.sleep = sleep
        self.requests = 0
        self._last = float("-inf")
        self.client = httpx.Client(headers={"User-Agent": settings.user_agent},
                                   timeout=settings.timeout, transport=transport)

    def get(self, url: str) -> httpx.Response | None:
        """GET without following redirects. None means no response after 3 attempts."""
        response = None
        for attempt in range(3):
            if attempt:
                self.sleep(2**attempt)
            wait = self.settings.request_delay - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            self.client.cookies.clear()  # every request is a first visit, as for a search bot
            try:
                response = self.client.get(url, follow_redirects=False)
            except (httpx.HTTPError, httpx.InvalidURL):
                response = None
                continue
            if response.status_code not in TEMPORARY:
                break
        return response

    def page(self, url: str) -> dict:
        first = self.get(url)
        if first is None:
            return {"status": 0}
        snap = {"status": first.status_code, "redirect_to": "", "final_url": "", "final_status": 0}
        if first.status_code == 200:
            canonical = first.links.get("canonical", {}).get("url", "")
            snap |= parse_page(url, first.text, first.headers.get_list("x-robots-tag"), canonical)
        current, response = url, first
        for _ in range(MAX_REDIRECTS):
            if response is None or not response.is_redirect:
                break
            current = normalize_url(response.headers["location"], current)
            snap["redirect_to"] = snap["redirect_to"] or current
            response = self.get(current)
            snap |= {"final_url": current, "final_status": response.status_code if response else 0}
        return snap

    def robots(self) -> dict:
        response = self.get(f"{self.settings.site_url}/robots.txt")
        if response is None:
            return {"status": 0}
        snap: dict = {"status": response.status_code}
        if response.status_code == 200:
            lines = (clean(line.split("#", 1)[0]) for line in response.text.splitlines())
            snap["rules"] = [line for line in lines if line]
        return snap

    def sitemap(self) -> tuple[dict, set[str]]:
        """Sitemap health and all page URLs. If any file fails, health is not "ok"."""
        pages: set[str] = set()
        errors: list[str] = []
        queue, seen = [self.settings.sitemap_url], set()
        while queue:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            response = self.get(url)
            for _ in range(MAX_REDIRECTS):
                if response is None or not response.is_redirect:
                    break
                response = self.get(normalize_url(response.headers["location"], url))
            if response is None or response.status_code != 200:
                errors.append(f"{url}: {f'HTTP {response.status_code}' if response else 'no response'}")
                continue
            body = response.content
            try:
                root = ET.fromstring(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)
            except (ET.ParseError, OSError, EOFError):
                errors.append(f"{url}: invalid XML")
                continue
            kind = root.tag.rsplit("}", 1)[-1]
            if kind not in ("urlset", "sitemapindex"):
                errors.append(f"{url}: not a sitemap (<{kind}>)")
                continue
            # Direct children only: image and video extensions have their own <loc>.
            locs = [normalize_url(c.text, url) for item in root for c in item
                    if c.tag.rsplit("}", 1)[-1] == "loc" and c.text and c.text.strip()]
            if kind == "sitemapindex":
                queue += locs
            else:
                pages.update(locs)
        if not pages and not errors:
            errors.append("no URLs in the sitemap")
        return {"sitemap": "; ".join(errors) or "ok"}, pages

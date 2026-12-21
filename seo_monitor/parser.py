"""Turn HTML and headers into the normalised SEO values that we compare."""
import json
import re
import unicodedata
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

# Directives that contain a colon themselves, so "name:" is not a crawler name.
VALUED_DIRECTIVES = {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"}


def clean(text: str | None) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def normalize_url(url: str, base: str = "") -> str:
    """Absolute URL, lower-case scheme and host, no default port, no fragment."""
    p = urlsplit(urljoin(base, url.strip()))
    netloc = p.netloc.lower()
    default_port = {"http": ":80", "https": ":443"}.get(p.scheme.lower(), "")
    if default_port and netloc.endswith(default_port):
        netloc = netloc[: -len(default_port)]
    return urlunsplit((p.scheme.lower(), netloc, p.path or "/", p.query, ""))


def google_directives(header: str) -> set[str]:
    """Directives of one X-Robots-Tag header that apply to Googlebot.

    A crawler name applies to every directive after it, so
    "bingbot: noindex, nofollow" says nothing about Google.
    """
    applies, found = True, set()
    for part in header.lower().split(","):
        part = part.strip()
        match = re.match(r"^([\w*-]+)\s*:\s*(.*)$", part)
        if match and match[1] not in VALUED_DIRECTIVES:
            applies, part = match[1] in ("googlebot", "*"), match[2]
        if applies and part:
            found.add(part)
    return found


def _schema_types(soup: BeautifulSoup) -> list[str]:
    types: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            value = node.get("@type")
            types.update(str(t) for t in (value if isinstance(value, list) else [value]) if t)
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    for script in soup.find_all("script", type=re.compile(r"^application/ld\+json", re.I)):
        try:
            walk(json.loads(script.get_text()))
        except ValueError:
            types.add("INVALID JSON-LD")
    return sorted(types)


def parse_page(url: str, html: str, x_robots: list[str], header_canonical: str = "") -> dict:
    soup = BeautifulSoup(html, "lxml")
    head = soup.head or soup

    metas = [
        clean(m.get("content"))
        for m in soup.find_all("meta", attrs={"name": re.compile(r"^(robots|googlebot)$", re.I)})
        if clean(m.get("content"))
    ]
    directives: set[str] = set()
    for meta in metas:
        directives.update(d for d in re.split(r"[\s,]+", meta.lower()) if d)
    for header in x_robots:
        directives |= google_directives(header)

    links = head.find_all("link", href=True)
    canonicals = {normalize_url(l["href"], url) for l in links if "canonical" in [r.lower() for r in l.get("rel", [])]}
    if header_canonical:
        canonicals.add(normalize_url(header_canonical, url))
    hreflang = {
        f"{l['hreflang'].strip().lower()} → {normalize_url(l['href'], url)}"
        for l in links
        if l.get("hreflang") and "alternate" in [r.lower() for r in l.get("rel", [])]
    }
    title = head.find("title")
    description = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    result = {
        "index": "noindex" if directives & {"noindex", "none"} else "index",
        "follow": "nofollow" if directives & {"nofollow", "none"} else "follow",
        "robots_source": "; ".join(
            [f"meta: {m}" for m in metas] + [f"X-Robots-Tag: {clean(h)}" for h in x_robots]
        ) or "no directives, default applies",
        "canonical": " | ".join(sorted(canonicals)),
        "title": clean(title.get_text()) if title else "",
        "h1": " | ".join(t for t in (clean(h.get_text(" ")) for h in soup.find_all("h1")) if t),
        "description": clean(description.get("content")) if description else "",
        "hreflang": sorted(hreflang),
        "schema": _schema_types(soup),
    }
    for tag in soup(["script", "style", "noscript", "svg", "head"]):
        tag.decompose()
    result["words"] = len(soup.get_text(" ").split())
    return result

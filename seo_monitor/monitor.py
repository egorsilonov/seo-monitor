"""One check: read the site, compare, confirm, store, send."""
import logging
import socket
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .config import Settings
from .crawler import Crawler
from .diff import Change, confirm, describe_page, diff
from .notifier import build_message, send
from .storage import Storage

log = logging.getLogger("seo_monitor")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def internet_works() -> bool:
    """Tell "the site is down" from "this machine is offline"."""
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=5).close()
            return True
        except OSError:
            continue
    return False


class Monitor:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep, online: Callable[[], bool] = internet_works,
                 mailer: Callable = send) -> None:
        self.settings, self.sleep, self.online, self.mailer = settings, sleep, online, mailer
        self.transport = transport
        self.dir = Path(settings.data_dir)
        self.storage = Storage(self.dir / f"{settings.host.replace(':', '_')}.db")
        self.robots_url = f"{settings.site_url}/robots.txt"

    def run(self) -> list[dict]:
        """Run one check and return the new alerts."""
        crawler = Crawler(self.settings, self.transport, self.sleep)
        with crawler.client:
            alerts = self._check(crawler)
        self.deliver()
        return alerts

    def _check(self, crawler: Crawler) -> list[dict]:
        started = time.monotonic()
        special = {self.robots_url, self.settings.sitemap_url}
        old = self.storage.load()
        baseline = not old
        robots = crawler.robots()
        if not robots["status"] and not self.online():
            log.warning("This machine is offline, check skipped")
            return []
        health, listed = crawler.sitemap()
        sitemap_ok = health["sitemap"] == "ok"
        if baseline and not sitemap_ok:
            log.error("No baseline yet, the sitemap cannot be read: %s", health["sitemap"])
            return []

        def read(url: str) -> dict:
            # If the sitemap is broken, membership is unknown, not "removed".
            return {**crawler.page(url), "in_sitemap": (url in listed) if sitemap_ok else None}

        def needs_check(url: str) -> bool:
            gone = old[url].get("in_sitemap") is False and old[url]["status"] in (404, 410)
            return url in listed or not gone

        known = {u for u in old if u not in special and needs_check(u)}
        new: dict[str, dict] = {self.robots_url: robots, self.settings.sitemap_url: health}
        seen_at: dict[str, str] = {}
        for url in sorted(listed | known):
            new[url] = read(url)
            seen_at[url] = utc_now()

        # First pass: what differs, and what is failing right now.
        suspects: dict[str, list[Change]] = {}
        for url, snap in new.items():
            changes = diff(old[url], snap) if url in old else []
            if changes or (url not in old and not baseline) or (baseline and snap.get("status", 200) != 200):
                suspects[url] = changes

        states = {u: {**old.get(u, {}), **{k: v for k, v in s.items() if v is not None}}
                  for u, s in new.items() if u not in suspects}
        for url in states:
            before = old.get(url, {})
            for key in ("robots_source", "description", "schema"):
                if key in before and before[key] != states[url][key]:
                    log.info("Changed but not alerted: %s | %s | %r -> %r", url, key, before[key], states[url][key])

        # Second pass: read every suspect again before believing it.
        alerts: list[dict] = []
        if suspects:
            log.info("Reading %d URL(s) again to confirm changes", len(suspects))
            self.sleep(self.settings.confirm_delay)
            health, listed = crawler.sitemap()
            sitemap_ok = health["sitemap"] == "ok"
            for url, first in suspects.items():
                if url == self.robots_url:
                    again = crawler.robots()
                elif url == self.settings.sitemap_url:
                    again = health
                else:
                    again = read(url)
                if url in old:
                    confirmed, states[url], dropped = confirm(old[url], first, again)
                    if dropped:
                        log.info("Not confirmed, no alert: %s: %s", url, ", ".join(dropped))
                else:
                    if again.get("in_sitemap") is not True and not baseline:
                        log.info("Not confirmed, no alert: new URL %s", url)
                        continue
                    states[url] = {k: v for k, v in again.items() if v is not None}
                    bad = again["status"] != 200 or again["index"] == "noindex"
                    confirmed = [] if baseline else [Change(
                        "in sitemap", "no (new URL)", f"yes; {describe_page(again)}", "HIGH" if bad else "MEDIUM")]
                alerts += [{"url": url, "field": c.field, "old": c.old, "new": c.new, "severity": c.severity,
                            "detected_at": seen_at.get(url) or utc_now()} for c in confirmed]

        if any(s.get("status") == 0 for s in states.values()) and not self.online():
            log.warning("This machine went offline during the check, results discarded")
            return []
        self.storage.save(states, alerts, utc_now())

        summary = f"{len(new) - 2} pages, {crawler.requests} requests, {time.monotonic() - started:.0f}s"
        if baseline:
            log.info("Baseline stored: %s. Later checks alert on changes from it.", summary)
            for url in sorted(set(states) - special):
                log.info("Baseline %s: %s", url, describe_page(states[url]))
        else:
            log.info("Check done: %s, %d change(s)", summary, len(alerts))
        for a in alerts:
            log.warning("ALERT [%s] %s | %s | %r -> %r", a["severity"], a["url"], a["field"], a["old"], a["new"])
        return alerts

    def deliver(self) -> None:
        """Send everything still in the outbox. A failure leaves it there for the next run."""
        pending = self.storage.unsent()
        if not pending:
            return
        message = build_message(self.settings, pending)
        folder = self.dir / "alerts"
        folder.mkdir(parents=True, exist_ok=True)
        copy = folder / f"alert-{pending[0]['id']:05d}-{pending[-1]['id']:05d}.txt"
        body = message.get_body(("plain",)).get_content()
        copy.write_text(f"Subject: {message['Subject']}\n\n{body}", encoding="utf-8")
        if self.settings.mail_enabled:
            try:
                self.mailer(self.settings, message)
            except Exception as error:  # any mail problem must not lose the alert
                log.error("Email not sent, will retry at the next check: %s", error)
                return
            log.info("Email sent to %d recipient(s), copy in %s", len(self.settings.recipients), copy)
        else:
            log.info("Email is not configured (dry run), alert written to %s", copy)
        self.storage.mark_sent(pending, utc_now())

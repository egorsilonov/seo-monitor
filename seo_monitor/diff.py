"""Decide which differences between two snapshots matter for SEO."""
import difflib
from dataclasses import dataclass

HIGH, MEDIUM = "HIGH", "MEDIUM"

# State keys that belong to each reported field.
FIELD_KEYS = {
    "HTTP status": ("status", "redirect_to", "final_url", "final_status"),
    "index directive": ("index", "robots_source"),
    "follow directive": ("follow", "robots_source"),
    "canonical": ("canonical",),
    "in sitemap": ("in_sitemap",),
    "title": ("title",),
    "H1": ("h1",),
    "meta description": ("description",),
    "hreflang": ("hreflang",),
    "structured data types": ("schema",),
    "amount of text": ("words",),
    "robots.txt rules": ("rules",),
    "sitemap file": ("sitemap",),
}


@dataclass(frozen=True)
class Change:
    field: str
    old: str
    new: str
    severity: str


def describe_status(s: dict) -> str:
    if not s["status"]:
        return "no response"
    text = str(s["status"])
    if s.get("redirect_to"):
        text += f" → {s['redirect_to']}"
        if s["final_url"] != s["redirect_to"]:
            text += f" → … → {s['final_url']}"
        text += f" (final status: {s['final_status'] or 'no response'})"
    return text


def describe_page(s: dict) -> str:
    parts = [f"HTTP {describe_status(s)}"]
    if s["status"] == 200:
        parts += [f"{s['index']}, {s['follow']}", f"canonical: {s['canonical'] or '(none)'}",
                  f"title: {s['title'] or '(none)'}", f"H1: {s['h1'] or '(none)'}"]
    return "; ".join(parts)


def _rules(old: list[str], new: list[str]) -> tuple[str, str]:
    lines = list(difflib.ndiff(old, new))
    removed = "\n".join(l[2:] for l in lines if l.startswith("- "))
    added = "\n".join(l[2:] for l in lines if l.startswith("+ "))
    return removed or "(lines not present)", added or "(lines removed)"


def diff(old: dict, new: dict) -> list[Change]:
    """Compare only what was observed both times.

    A page that does not answer 200 has no title, canonical and so on in `new`,
    so an outage is one status change, not ten "became empty" changes.
    """
    changes: list[Change] = []

    def both(key: str) -> bool:
        return old.get(key) is not None and new.get(key) is not None

    def add(field: str, before: str, after: str, high: bool) -> None:
        changes.append(Change(field, before or "(none)", after or "(none)", HIGH if high else MEDIUM))

    if both("status") and describe_status(old) != describe_status(new):
        add("HTTP status", describe_status(old), describe_status(new), new["status"] != 200)

    if both("in_sitemap") and old["in_sitemap"] != new["in_sitemap"]:
        add("in sitemap", "yes" if old["in_sitemap"] else "no", "yes" if new["in_sitemap"] else "no",
            not new["in_sitemap"])

    for key, field, bad in (("index", "index directive", "noindex"), ("follow", "follow directive", "nofollow")):
        if both(key) and old[key] != new[key]:
            add(field, f"{old[key]} ({old['robots_source']})", f"{new[key]} ({new['robots_source']})",
                new[key] == bad)
        elif new.get(key) == bad and "status" in old and old.get(key) is None:
            add(field, "(page never answered 200 before)", f"{bad} ({new['robots_source']})", True)

    for key, field, high in (("canonical", "canonical", True), ("title", "title", False), ("h1", "H1", False)):
        if both(key) and old[key] != new[key]:
            add(field, old[key], new[key], high or not new[key])

    if both("description") and bool(old["description"]) != bool(new["description"]):
        add("meta description", old["description"], new["description"], False)

    if both("hreflang") and old["hreflang"] != new["hreflang"]:
        before, after = set(old["hreflang"]), set(new["hreflang"])
        add("hreflang", "\n".join(sorted(before - after)), "\n".join(sorted(after - before)), False)

    if both("schema"):
        before, after = set(old["schema"]), set(new["schema"])
        if before - after - {"INVALID JSON-LD"} or "INVALID JSON-LD" in after - before:
            add("structured data types", ", ".join(old["schema"]), ", ".join(new["schema"]), False)

    if both("words") and old["words"] >= 50 and new["words"] < old["words"] / 2:
        add("amount of text", f"{old['words']} words", f"{new['words']} words", True)

    if both("rules") and old["rules"] != new["rules"]:
        add("robots.txt rules", *_rules(old["rules"], new["rules"]), True)

    if both("sitemap") and old["sitemap"] != new["sitemap"]:
        add("sitemap file", old["sitemap"], new["sitemap"], new["sitemap"] != "ok")
    return changes


def confirm(old: dict, first: list[Change], again: dict) -> tuple[list[Change], dict, list[str]]:
    """Keep the changes that a second read shows too.

    Returns the confirmed changes, the state to store, and the unconfirmed fields.
    Unconfirmed fields keep their old value, so the next run compares them again.
    """
    second = diff(old, again)

    def same(a: Change, b: Change) -> bool:
        return a.field == b.field and (a.new == b.new or a.field == "amount of text")

    confirmed = [b for b in second if any(same(a, b) for a in first)]
    good = {c.field for c in confirmed}
    dropped = sorted({c.field for c in first + second} - good)
    # Fields missing from `again` keep the last value that was really seen.
    state = {**old, **{k: v for k, v in again.items() if v is not None}}
    keep = {k for field in good for k in FIELD_KEYS[field]}
    for field in dropped:
        for key in FIELD_KEYS[field]:
            if key in keep:
                continue
            if key in old:
                state[key] = old[key]
            else:
                state.pop(key, None)
    return confirmed, state, dropped

"""Each test plays a few checks against a fake site and looks at the alerts."""
import httpx
import pytest

from seo_monitor.config import Settings
from seo_monitor.monitor import Monitor
from seo_monitor.parser import google_directives, parse_page

B = "https://x.test"


def page(title="T", robots="index, follow", h1="H", canonical="/a", body="", head="", headers=None):
    return (200, headers or {}, f'<html><head><title>{title}</title><meta name="robots" content="{robots}">'
            f'<link rel="canonical" href="{canonical}">{head}</head><body><h1>{h1}</h1>{body}</body></html>')


def sitemap(*paths):
    return (200, {}, "<urlset>" + "".join(f"<url><loc>{B}{p}</loc></url>" for p in paths) + "</urlset>")


class Site:
    def __init__(self, tmp_path):
        self.base = {"/robots.txt": (200, {}, "User-agent: *\nAllow: /"), "/sitemap.xml": sitemap("/a"), "/a": page()}
        self.is_online, self.mail_fails, self.mails, self.hits, self.flaky = True, False, [], {}, {}
        settings = Settings(B, f"{B}/sitemap.xml", recipients=("t@x.test",), smtp_host="mail", data_dir=str(tmp_path))
        self.monitor = Monitor(settings, httpx.MockTransport(self.handle), lambda s: None,
                               lambda: self.is_online, self.mail)

    def mail(self, _, message):
        if self.mail_fails:
            raise OSError("SMTP down")
        self.mails.append(message.get_body(("plain",)).get_content())

    def handle(self, request):
        path = request.url.path
        self.hits[path] = self.hits.get(path, 0) + 1
        reply = self.flaky[path].pop(0) if self.flaky.get(path) else self.now.get(path, (404, {}, ""))
        if reply == "timeout":
            raise httpx.ConnectTimeout("timeout")
        return httpx.Response(reply[0], headers=reply[1], text=reply[2])

    def check(self, **changes):
        """Run a check; keyword `a=` replaces the page /a, `robots_txt=` robots.txt, and so on."""
        names = {"robots_txt": "/robots.txt", "sitemap_xml": "/sitemap.xml"}
        self.now = {**self.base, **{names.get(k, f"/{k}"): v for k, v in changes.items()}}
        return {a["field"]: a for a in self.monitor.run()}


@pytest.fixture
def site(tmp_path):
    s = Site(tmp_path)
    assert s.check() == {}
    return s


def test_no_change_no_alert(site):
    assert site.check() == {} and site.mails == []


@pytest.mark.parametrize("new, field", [
    (page(title="New"), "title"), (page(h1="New"), "H1"), (page(canonical="/b"), "canonical"),
    (page(robots="noindex, follow"), "index directive"), (page(robots="index, nofollow"), "follow directive"),
    (page(headers={"x-robots-tag": "noindex"}), "index directive"), ((404, {}, ""), "HTTP status"),
    ((500, {}, ""), "HTTP status"),
])
def test_each_required_change_alerts_once(site, new, field):
    assert list(site.check(a=new)) == [field]
    assert site.check(a=new) == {}
    assert len(site.mails) == 1 and f"{B}/a" in site.mails[0] and "detected:" in site.mails[0]


@pytest.mark.parametrize("new", [
    page(title="  T\n "), page(robots="FOLLOW,INDEX"), page(robots="max-snippet:-1"), page(robots=""),
    page(canonical="https://X.test:443/a#top"), page(body="<p>12 people are searching</p>"),
    (200, {}, page()[2].replace("<h1>", "<h1 class='x'>")),
])
def test_cosmetic_changes_are_ignored(site, new):
    assert site.check(a=new) == {}


def test_quiet_change_is_logged_with_both_values(site, caplog):
    caplog.set_level("INFO", logger="seo_monitor")
    assert site.check(a=page(robots="index,follow")) == {}
    assert f"{B}/a | robots_source | 'meta: index, follow' -> 'meta: index,follow'" in caplog.text


def test_email_failure_does_not_lose_the_alert(site):
    site.mail_fails = True
    site.check(a=page(robots="noindex"))
    assert site.mails == []
    site.mail_fails = False
    assert site.check(a=page(robots="noindex")) == {}
    assert len(site.mails) == 1 and "noindex" in site.mails[0]


def test_title_change_hidden_by_an_outage_is_found(site):
    assert list(site.check(a=(500, {}, ""))) == ["HTTP status"]
    assert set(site.check(a=page(title="New"))) == {"HTTP status", "title"}


def test_short_failure_is_not_an_alert(site):
    site.flaky = {"/a": ["timeout"] * 3, "/robots.txt": [(503, {}, "")] * 3}
    assert site.check() == {}
    assert site.check() == {}


def test_lasting_outage_is_one_alert_and_one_recovery(site):
    assert site.check(a="timeout")["HTTP status"]["new"] == "no response"
    assert site.check(a="timeout") == {}
    assert list(site.check()) == ["HTTP status"]


def test_offline_machine_is_not_a_site_outage(site):
    site.is_online = False
    down = dict(a="timeout", robots_txt="timeout", sitemap_xml="timeout")
    assert site.check(**down) == {}
    site.is_online = True
    assert site.check() == {}


def test_redirect_target_and_its_death(site):
    moved = (301, {"location": "/b"}, "")
    alert = site.check(a=moved, b=page())["HTTP status"]
    assert alert["new"] == f"301 → {B}/b (final status: 200)"
    assert "final status: 404" in site.check(a=moved)["HTTP status"]["new"]


def test_noindex_page_that_redirects_is_not_reported_as_index(site):
    site.check(a=page(robots="noindex"))
    assert list(site.check(a=(301, {"location": "/b"}, ""), b=page())) == ["HTTP status"]


def test_broken_sitemap_does_not_hide_page_changes(site):
    broken = (500, {}, "")
    assert set(site.check(sitemap_xml=broken, a=page(robots="noindex"))) == {"sitemap file", "index directive"}
    assert site.check(sitemap_xml=broken, a=page(robots="noindex")) == {}
    assert list(site.check(a=page(robots="noindex"))) == ["sitemap file"]


def test_new_url_shows_its_directives(site):
    alert = site.check(sitemap_xml=sitemap("/a", "/n"), n=page(robots="noindex"))["in sitemap"]
    assert alert["url"] == f"{B}/n" and "noindex" in alert["new"] and alert["severity"] == "HIGH"


def test_url_removed_from_sitemap_is_still_watched(site):
    site.base["/b"] = page()
    site.check(sitemap_xml=sitemap("/a", "/b"))
    assert list(site.check(sitemap_xml=sitemap("/b"))) == ["in sitemap"]
    assert list(site.check(sitemap_xml=sitemap("/b"), a=(404, {}, ""))) == ["HTTP status"]


def test_robots_txt(site):
    assert site.check(robots_txt=(200, {}, "# note\nUser-agent: *\n\nAllow: /")) == {}
    alert = site.check(robots_txt=(200, {}, "User-agent: *\nDisallow: /"))["robots.txt rules"]
    assert (alert["old"], alert["new"]) == ("Allow: /", "Disallow: /")


def test_extra_checks(site):
    rich = page(head='<meta name="description" content="d"><script type="application/ld+json">{"@type":"FAQPage"}</script>',
                body="word " * 200)
    site.check(a=rich)
    assert set(site.check(a=page())) == {"meta description", "structured data types", "amount of text"}


def test_crawler_names_in_x_robots_tag():
    assert google_directives("bingbot: noindex, nofollow") == set()
    assert google_directives("bingbot: noindex, googlebot: nofollow") == {"nofollow"}
    assert google_directives("max-snippet: 20, noindex") == {"max-snippet: 20", "noindex"}


def test_none_means_noindex_nofollow():
    result = parse_page(B, page(robots="none")[2], [])
    assert (result["index"], result["follow"]) == ("noindex", "nofollow")

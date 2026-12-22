# SEO monitor

Checks every page in a site's sitemap on a schedule and emails an alert when something that matters for SEO changes.
Python, SQLite, plain SMTP. One process, no other services.

## Run it

Needs Python 3.11+ on macOS or Linux.

```bash
git clone <this repository> && cd seo-monitor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # set the site, the recipients and the mail server

python -m seo_monitor --test-email   # check the mail settings
python -m seo_monitor --once         # one check, for cron
python -m seo_monitor                # keep running, one check every 15 minutes
```

The first check stores a baseline and sends nothing. Later checks alert on changes from it.

Without mail settings the monitor still works: it writes each alert to `data/alerts/` instead of sending it.
Every sent email is also copied there. The full log is in `data/monitor.log`.

Tests: `pip install -r requirements-dev.txt && python -m pytest`. They use a fake site, so they need no network.

## Settings (`.env`)

| Setting | Meaning | Default |
|---|---|---|
| `SITE_URL` | Site to monitor. Each host has its own state, so another copy starts with its own baseline | required |
| `SITEMAP_URL` | Sitemap or sitemap index | `{SITE_URL}/sitemap.xml` |
| `ALERT_RECIPIENTS` | Who gets the alerts, comma-separated | empty: dry run |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Mail server that sends them | empty: dry run |
| `CHECK_INTERVAL_MINUTES` | Time between check starts | 15 |
| `CONFIRM_DELAY_SECONDS` | Wait before a change is read again | 30 |
| `REQUEST_DELAY_SECONDS` | Time between requests, never below 1 | 1.05 |
| `REQUEST_TIMEOUT_SECONDS`, `USER_AGENT`, `DATA_DIR` | | see `.env.example` |

For Gmail use `smtp.gmail.com`, port 587 and an app password.

## Run it on GitHub Actions

`.github/workflows/monitor.yml` runs one check **every 3 hours** (at minute 17, UTC). A check takes about a minute, so
this costs little of the free Actions minutes. To check more often, change the `cron` line, for example to
`17 * * * *` for every hour. GitHub may start scheduled runs some minutes late.
The database, the log and a copy of every alert are committed to the `monitor-state` branch after each check, so the
history is readable on GitHub. **Actions → SEO monitor → Run workflow** starts a check by hand.

To receive the alerts, only one setting is needed: **Settings → Secrets and variables → Actions → Variables →
`ALERT_RECIPIENTS`**, one address or several separated by commas.

The sending account is set once by the repository owner. The repository uses [Brevo](https://www.brevo.com)
(free up to 300 emails a day) over plain SMTP:

| Where | Name | Value |
|---|---|---|
| Variables | `SMTP_HOST` | `smtp-relay.brevo.com` |
| Variables | `SMTP_FROM` | the sender address verified in Brevo |
| Secrets | `SMTP_USER` | the SMTP login from Brevo → SMTP & API → SMTP |
| Secrets | `SMTP_PASSWORD` | an SMTP key from the same page |

Any other SMTP server works the same way (`SMTP_PORT` defaults to 587). **Actions → SEO monitor → Run workflow** with
**test_email** ticked sends a sample alert, to check the settings without waiting for a change on the site.
`SITE_URL` can be changed as a variable too.

## What it checks

For every URL in the sitemap and every URL that used to be there, every 3 hours on GitHub Actions and every
15 minutes when run locally (`CHECK_INTERVAL_MINUTES`):

| Check | Severity |
|---|---|
| HTTP status; for a redirect, its target and the final status | HIGH, or MEDIUM when the page is back to 200 |
| `index` / `noindex`, from the robots and googlebot meta tags and `X-Robots-Tag` | HIGH for `noindex` |
| `follow` / `nofollow`, same sources | HIGH for `nofollow` |
| Canonical URL, from the HTML or the `Link` header | HIGH |
| Whether the URL is in the sitemap | HIGH when removed; for a new URL, HIGH if it is not 200 or is `noindex` |
| Title and H1 | MEDIUM, HIGH when empty |

Added, because each of these can cost traffic while all the checks above stay green:

| Check | Why |
|---|---|
| `robots.txt` rules | One `Disallow: /` closes the whole site. The monitor reads the file but does not obey it, as the task asks |
| Sitemap files are readable | Otherwise a broken sitemap would hide new and removed pages |
| Final status of a redirect | A 301 can stay in place while its target becomes a 404 |
| Amount of text falls by more than half | A broken template can still answer 200 with the right title |
| Structured data type removed or JSON invalid | The page loses rich results |
| Meta description added or removed | Usually a template error |
| `hreflang` | Relevant for a multi-country travel site. The demo site has none today |

## How it decides that something changed

1. **It compares meaning, not HTML.** Spaces, URL form, letter case of directives and the order of attributes are
   normalised. `index, follow` and no robots tag at all mean the same, so moving between them is not a change.
2. **It reads every change twice.** A URL that differs is read again after 30 seconds. Only what both reads show becomes
   an alert. An unconfirmed difference is logged and compared again at the next check.
3. **It retries failures.** A timeout, 429 or 5xx gets three attempts in each read, so an outage alert means six failures.
4. **It compares with the last value it really saw.** An error page has no useful title or canonical, so an outage is one
   alert, not ten. If the title changed during the outage, that is still found when the page is back.
5. **A broken sitemap does not mean "all pages removed".** Known pages are still checked, and one alert reports the sitemap.
6. **Each change is reported once.** One check sends at most one email, grouped by URL. The new value becomes the
   reference, so a rollback is a new alert.
7. **Alerts are not lost.** The new state and its alerts are saved in one transaction. If the mail server fails, the
   alerts stay in the queue and go out with the next check.

## What it ignores on purpose

- Prices, "travellers are searching", card order, nonces, build numbers and timestamps: they change on every request.
- Wording changes in the meta description. They are logged, not emailed.
- New structured data types. Only losing one, or invalid JSON, is an alert.
- Snippet directives such as `max-snippet`, and directives for other bots such as `bingbot`.
- `lastmod` in the sitemap, and comments and blank lines in `robots.txt`.
- URLs that are out of the sitemap and answer 404 or 410. They are checked again if they return to the sitemap.

## Politeness

One request at a time, at least 1.05 seconds between request starts, including retries, redirects and sitemaps.
The User-Agent is `TripAsia-SEO-Monitor/1.0`. A normal check of the demo site is about 17 requests.

## Known limits

- A change that appears and is rolled back between two checks is not seen. With checks every 3 hours that window is
  wide; it is a choice of cost over coverage, and the interval is one line to change.
- No JavaScript: it sees the HTML that the server sends. The demo site renders its tags on the server.
- Problems that exist at the first check are the baseline. They are listed in the log, not emailed.
- It checks sitemap URLs only. It does not discover pages through links.
- If the monitor itself stops, nobody is told. In production I would add an external heartbeat check.
- If the mail server accepts an email and the process dies before noting it, that email is sent twice.
- At one request per second, 15 minutes is enough for about 800 pages. A larger site needs a longer interval.

## Code

`crawler.py` reads the site, `parser.py` extracts the values, `diff.py` decides what matters, `storage.py` keeps the
state and the queue, `notifier.py` builds and sends the email, `monitor.py` runs one check.

## Real run

`sample-run/` holds the log and the alerts of a real run against the demo site, from 2026-12-21 12:37 UTC to
2026-12-22 03:19 UTC: first on a laptop every 15 minutes, then on GitHub Actions every 3 hours. It found 9 changes and
no false alarms.

- `alert-00001-00001.txt` to `alert-00008-00008.txt`: email was not configured yet, so these are the text copies (dry run).
- `alert-00001-00009.txt`: the email that was actually sent through Brevo on 2026-12-22 03:19 UTC. Once mail was set
  up, the 8 earlier alerts were put back in the outbox, so this one email carries them together with a new H1 change.
  Each change keeps the time it was first detected.
- `monitor.log`: every check. The "offline, check skipped" lines are from the night the laptop had no network.

The `monitor-state` branch keeps the live state and continues the log after each scheduled check.

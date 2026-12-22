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

## Settings

Locally they are read from `.env`. On GitHub Actions only the settings listed in that section are read.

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

All settings are in **Settings → Secrets and variables → Actions**. Who receives the alerts is the variable
`ALERT_RECIPIENTS`: one address or several separated by commas.

The sender is set once by the repository owner. This repository uses a Gmail account with an
[app password](https://myaccount.google.com/apppasswords), which needs 2-Step Verification:

| Where | Name | Value |
|---|---|---|
| Variables | `SMTP_HOST` | `smtp.gmail.com` |
| Variables | `SMTP_FROM` | the Gmail address |
| Secrets | `SMTP_USER` | the same Gmail address |
| Secrets | `SMTP_PASSWORD` | the app password, not the account password |

Any other SMTP server works the same way (variable `SMTP_PORT`, default 587). Without `SMTP_HOST` the run is a dry run:
alerts are only written to the `monitor-state` branch. **Actions → SEO monitor → Run workflow** with **test_email**
ticked sends a sample alert, to check the settings without waiting for a change on the site.

Variables read on Actions: `SITE_URL` (default: the demo site), `SITEMAP_URL`, `ALERT_RECIPIENTS`, `SMTP_HOST`,
`SMTP_PORT`, `SMTP_FROM`; secrets: `SMTP_USER`, `SMTP_PASSWORD`. The other settings keep their defaults.

**To point it at another site**, set the variable `SITE_URL` (and `SITEMAP_URL` if the sitemap is not at
`/sitemap.xml`). Each host has its own database, so the first check of the new site only stores its baseline and sends
nothing. The old site's database stays in `monitor-state`; switching back continues from it.

**To run it in your own repository**: fork or copy this repository, open the Actions tab and enable workflows (a fork
has them off), set the variables and secrets above, and start **Run workflow** once. The first run creates the
`monitor-state` branch and stores the baseline.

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

| Check | Why | Severity |
|---|---|---|
| `robots.txt` rules | One `Disallow: /` closes the whole site. The monitor reads the file but does not obey it, as the task asks | HIGH |
| Sitemap files are readable | Otherwise a broken sitemap would hide new and removed pages | HIGH when broken |
| Final status of a redirect | A 301 can stay in place while its target becomes a 404 | HIGH |
| Amount of text falls by more than half (from at least 50 words) | A broken template can still answer 200 with the right title | HIGH |
| Structured data type removed or JSON invalid | The page loses rich results | MEDIUM |
| Meta description added or removed | Usually a template error | MEDIUM |
| `hreflang` | Relevant for a multi-country travel site. The demo site has none today | MEDIUM |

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
- A directive moving between the meta tag and `X-Robots-Tag` while its value stays the same. Logged, not emailed.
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
- If the monitor itself stops, nobody is told, except that GitHub notifies by email when a run fails. In
  production I would add an external heartbeat check.
- GitHub may start scheduled runs late or skip them under load, and it turns schedules off in a public repository after
  60 days without repository activity.
- "Email sent" in the log means that the mail server accepted the message, not that it reached the inbox. Bounces and
  blocks by the provider are not seen, so check the inbox after changing the sender (**test_email**).
- Alerts can land in spam: the real one did in Yandex Mail. Mark the first one as "not spam" and add the sender to the
  contacts. In production I would send from a company domain with SPF, DKIM and DMARC.
- If the mail server accepts an email and the process dies before noting it, that email is sent twice.
- At one request per second, 15 minutes is enough for about 800 pages. A larger site needs a longer interval locally,
  and a longer `timeout-minutes` in the workflow.

## Code

`__main__.py` is the command line and the schedule, `config.py` reads the settings, `crawler.py` reads the site, `parser.py` extracts the values, `diff.py` decides what matters, `storage.py` keeps the
state and the queue, `notifier.py` builds and sends the email, `monitor.py` runs one check.

## Real run

`sample-run/` holds the log and the alerts of a real run against the demo site, from 2026-12-21 12:37 UTC to
2026-12-22 10:14 UTC: first on a laptop every 15 minutes, then on GitHub Actions, partly on the schedule and partly
started by hand. It found 11 changes; I saw no false alarms among them.

- `alert-00001-00011.txt`: **the email that arrived**, sent through Gmail on 2026-12-22 10:14 UTC, with all 11 changes.
  Yandex Mail put it in the spam folder, see Known limits.
  The first 10 had not been delivered before, so they were waiting in the outbox. Each keeps the time it was first detected.
- `alert-00001-00001.txt` to `alert-00008-00008.txt`: text copies from the time when email was not configured (dry run).
- `alert-00001-00009.txt` and `alert-00010-00010.txt`: emails that did not arrive. Brevo, the first mail provider,
  accepted one, never delivered it and then disabled the new account; it refused the other. The sender was therefore
  changed to Gmail, and the 9 alerts that the log calls sent were put back in the outbox by hand.
- `monitor.log`: every check. The "offline, check skipped" lines are from the night the laptop had no network.

The `monitor-state` branch keeps the live state and continues the log after each check.

## How I worked with AI

Claude Code wrote the code, the tests and this README, and ran the checks. I had it built as a separate GitHub project,
so that you can run your own copy. I checked the inbox myself: the log said "Email sent", but the alerts sent through
Brevo had not arrived. I had the sender changed to Gmail and confirmed that the next alert came.

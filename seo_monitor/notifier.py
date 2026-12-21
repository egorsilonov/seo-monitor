import html
import smtplib
import ssl
from email.message import EmailMessage
from itertools import groupby

from .config import Settings


def _grouped(alerts: list[dict]) -> list[tuple[str, list[dict]]]:
    """Alerts by URL, pages with a HIGH change first."""
    high = {a["url"] for a in alerts if a["severity"] == "HIGH"}
    ordered = sorted(alerts, key=lambda a: (a["url"] not in high, a["url"], a["severity"] != "HIGH", a["id"]))
    return [(url, list(items)) for url, items in groupby(ordered, key=lambda a: a["url"])]


def build_message(settings: Settings, alerts: list[dict]) -> EmailMessage:
    groups = _grouped(alerts)
    level = "HIGH" if any(a["severity"] == "HIGH" for a in alerts) else "MEDIUM"
    text, rows = [f"{len(alerts)} SEO change(s) on {settings.site_url}", ""], []
    for url, items in groups:
        text += [url]
        rows.append(f'<tr><td colspan="5" style="background:#eee"><b>{html.escape(url)}</b></td></tr>')
        for a in items:
            text += [f"  [{a['severity']}] {a['field']}", f"    old: {a['old'].replace(chr(10), chr(10) + ' ' * 9)}",
                     f"    new: {a['new'].replace(chr(10), chr(10) + ' ' * 9)}", f"    detected: {a['detected_at']}"]
            cells = "".join(f"<td>{html.escape(a[k]).replace(chr(10), '<br>')}</td>"
                            for k in ("severity", "field", "old", "new", "detected_at"))
            rows.append(f"<tr>{cells}</tr>")
        text += [""]

    message = EmailMessage()
    message["Subject"] = f"[SEO monitor] {level}: {len(alerts)} change(s) on {len(groups)} URL(s), {settings.host}"
    message["From"] = settings.smtp_from or "seo-monitor@localhost"
    message["To"] = ", ".join(settings.recipients) or "undisclosed-recipients:;"
    message.set_content("\n".join(text))
    message.add_alternative(
        f"<p>{html.escape(text[0])}</p>"
        '<table border="1" cellpadding="6" style="border-collapse:collapse;font:13px sans-serif">'
        "<tr><th>Severity</th><th>What changed</th><th>Old value</th><th>New value</th><th>Detected (UTC)</th></tr>"
        f"{''.join(rows)}</table>", subtype="html")
    return message


def send(settings: Settings, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with server:
        if settings.smtp_port != 465:
            server.ehlo()
            if server.has_extn("starttls"):
                server.starttls(context=context)
            elif settings.smtp_password:
                raise smtplib.SMTPException("server offers no TLS, refusing to send the password")
        if settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)

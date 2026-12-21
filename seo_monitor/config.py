import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    site_url: str
    sitemap_url: str
    recipients: tuple[str, ...] = ()
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    interval_minutes: float = 15
    confirm_delay: float = 30
    request_delay: float = 1.05
    timeout: float = 15
    user_agent: str = "TripAsia-SEO-Monitor/1.0"
    data_dir: str = "data"

    @property
    def host(self) -> str:
        return urlsplit(self.site_url).netloc

    @property
    def mail_enabled(self) -> bool:
        return bool(self.smtp_host and self.recipients)


def load_settings() -> Settings:
    load_dotenv()

    def env(name: str, default: str = "") -> str:
        return os.getenv(name, "").strip() or default

    site = env("SITE_URL").rstrip("/")
    if not site.startswith(("http://", "https://")):
        raise SystemExit("SITE_URL is not set. Copy .env.example to .env first.")
    user = env("SMTP_USER")
    return Settings(
        site_url=site,
        sitemap_url=env("SITEMAP_URL", f"{site}/sitemap.xml"),
        recipients=tuple(r.strip() for r in env("ALERT_RECIPIENTS").split(",") if r.strip()),
        smtp_host=env("SMTP_HOST"),
        smtp_port=int(env("SMTP_PORT", "587")),
        smtp_user=user,
        smtp_password=env("SMTP_PASSWORD"),
        smtp_from=env("SMTP_FROM", user),
        interval_minutes=max(1.0, float(env("CHECK_INTERVAL_MINUTES", "15"))),
        confirm_delay=max(0.0, float(env("CONFIRM_DELAY_SECONDS", "30"))),
        request_delay=max(1.0, float(env("REQUEST_DELAY_SECONDS", "1.05"))),
        timeout=float(env("REQUEST_TIMEOUT_SECONDS", "15")),
        user_agent=env("USER_AGENT", "TripAsia-SEO-Monitor/1.0"),
        data_dir=env("DATA_DIR", "data"),
    )

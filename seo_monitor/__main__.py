import argparse
import fcntl
import logging
import time
from pathlib import Path

from .config import load_settings
from .monitor import Monitor, utc_now
from .notifier import build_message, send


def main() -> None:
    parser = argparse.ArgumentParser(prog="seo_monitor", description="SEO change monitor")
    parser.add_argument("--once", action="store_true", help="run one check and exit")
    parser.add_argument("--test-email", action="store_true", help="send a sample alert and exit")
    args = parser.parse_args()
    settings = load_settings()

    if args.test_email:
        if not settings.mail_enabled:
            raise SystemExit("Set SMTP_HOST and ALERT_RECIPIENTS in .env first.")
        send(settings, build_message(settings, [{
            "id": 1, "url": settings.site_url, "field": "test message", "old": "old value", "new": "new value",
            "severity": "MEDIUM", "detected_at": utc_now()}]))
        print("Test email sent.")
        return

    data = Path(settings.data_dir)
    data.mkdir(parents=True, exist_ok=True)
    lock = open(data / "monitor.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("Another monitor is already running with this DATA_DIR.")

    logging.Formatter.converter = time.gmtime
    logging.basicConfig(level=logging.INFO, format="%(asctime)s UTC %(levelname)s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(data / "monitor.log", encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)

    monitor = Monitor(settings)
    if args.once:
        monitor.run()
        return
    while True:
        started = time.time()
        try:
            monitor.run()
        except Exception:
            logging.exception("Check failed, next one runs as planned")
        # Wall clock in short steps, so a laptop that slept catches up at once.
        while time.time() < started + settings.interval_minutes * 60:
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

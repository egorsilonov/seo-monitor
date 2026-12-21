"""SQLite: last known state, plus an outbox of alerts that still have to be sent."""
import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (url TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY, url TEXT NOT NULL, field TEXT NOT NULL, old TEXT NOT NULL, new TEXT NOT NULL,
    severity TEXT NOT NULL, detected_at TEXT NOT NULL, sent_at TEXT
);
"""


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def load(self) -> dict[str, dict]:
        return {r["url"]: json.loads(r["data"]) for r in self.db.execute("SELECT url, data FROM state")}

    def save(self, states: dict[str, dict], alerts: list[dict], now: str) -> None:
        """One transaction: a change is never stored as "known" without its alert."""
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO state VALUES (?, ?, ?)",
                [(url, json.dumps(data, ensure_ascii=False), now) for url, data in states.items()])
            self.db.executemany(
                "INSERT INTO alerts (url, field, old, new, severity, detected_at) "
                "VALUES (:url, :field, :old, :new, :severity, :detected_at)", alerts)

    def unsent(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM alerts WHERE sent_at IS NULL ORDER BY id")]

    def mark_sent(self, alerts: list[dict], now: str) -> None:
        with self.db:
            self.db.executemany("UPDATE alerts SET sent_at = ? WHERE id = ?", [(now, a["id"]) for a in alerts])

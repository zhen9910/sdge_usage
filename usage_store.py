"""SQLite cache of SDGE 15-minute readings, bill-end dates and fetch attempts.

Timestamps are stored as ISO strings in local (meter) time, so string order
equals time order.
"""

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    meter TEXT NOT NULL,
    ts    TEXT NOT NULL,
    kwh   REAL NOT NULL,
    PRIMARY KEY (meter, ts)
);
CREATE TABLE IF NOT EXISTS bill_ends (end_date TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS fetch_attempts (day TEXT PRIMARY KEY, attempted_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


class UsageStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> "closing[sqlite3.Connection]":
        return closing(sqlite3.connect(self.path))

    def _query(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._connect() as conn:
            return conn.execute(sql, params).fetchall()

    def _write(self, sql: str, rows: list[tuple]) -> None:
        with self._connect() as conn, conn:
            conn.executemany(sql, rows)

    # ── readings ─────────────────────────────────────────────────────────────

    def add_readings(self, meter: str, readings: list[tuple[datetime, float]]) -> None:
        # On the DST fall-back day the 1 AM hour appears twice with the same
        # local timestamps; sum them so the day total stays correct.
        merged: dict[str, float] = {}
        for ts, kwh in readings:
            key = ts.isoformat()
            merged[key] = merged.get(key, 0.0) + kwh
        self._write(
            "INSERT OR REPLACE INTO readings (meter, ts, kwh) VALUES (?, ?, ?)",
            [(meter, ts, kwh) for ts, kwh in merged.items()],
        )

    def readings(self, start: date, end: date) -> list[tuple[datetime, float]]:
        rows = self._query(
            "SELECT ts, kwh FROM readings WHERE ts >= ? AND ts < ? ORDER BY ts",
            (start.isoformat(), (end + timedelta(days=1)).isoformat()),
        )
        return [(datetime.fromisoformat(ts), kwh) for ts, kwh in rows]

    def missing_days(self, start: date, end: date) -> list[date]:
        """Days in [start, end] without a 23:xx reading (i.e. not complete)."""
        if start > end:
            return []
        rows = self._query(
            "SELECT DISTINCT substr(ts, 1, 10) FROM readings "
            "WHERE ts >= ? AND ts < ? AND substr(ts, 12, 2) = '23'",
            (start.isoformat(), (end + timedelta(days=1)).isoformat()),
        )
        complete = {date.fromisoformat(r[0]) for r in rows}
        return [d for d in _days(start, end) if d not in complete]

    def meter(self) -> str | None:
        rows = self._query("SELECT meter FROM readings LIMIT 1")
        return rows[0][0] if rows else None

    def coverage(self) -> tuple[date | None, date | None, int]:
        first, last, count = self._query("SELECT MIN(ts), MAX(ts), COUNT(*) FROM readings")[0]
        if not count:
            return None, None, 0
        return date.fromisoformat(first[:10]), date.fromisoformat(last[:10]), count

    # ── fetch attempts ───────────────────────────────────────────────────────

    def record_attempts(self, days: list[date], at: datetime) -> None:
        self._write(
            "INSERT OR REPLACE INTO fetch_attempts (day, attempted_at) VALUES (?, ?)",
            [(d.isoformat(), at.isoformat()) for d in days],
        )

    def recently_attempted(self, day: date, now: datetime, hours: int = 6) -> bool:
        rows = self._query("SELECT attempted_at FROM fetch_attempts WHERE day = ?", (day.isoformat(),))
        return bool(rows) and now - datetime.fromisoformat(rows[0][0]) < timedelta(hours=hours)

    # ── bill-period end dates ────────────────────────────────────────────────

    def set_bill_ends(self, dates: list[date], checked_at: datetime | None = None) -> None:
        with self._connect() as conn, conn:
            conn.execute("DELETE FROM bill_ends")
            conn.executemany("INSERT OR IGNORE INTO bill_ends VALUES (?)", [(d.isoformat(),) for d in dates])
            if checked_at:
                conn.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('bill_ends_checked_at', ?)", (checked_at.isoformat(),)
                )

    def bill_ends_checked_at(self) -> datetime | None:
        rows = self._query("SELECT value FROM meta WHERE key = 'bill_ends_checked_at'")
        return datetime.fromisoformat(rows[0][0]) if rows else None

    def bill_ends(self) -> list[date]:
        return [date.fromisoformat(r[0]) for r in self._query("SELECT end_date FROM bill_ends ORDER BY end_date")]

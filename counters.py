"""Access lanes and usage counters for Annie standalone.

Caps are checked before any Groq call, so over cap means zero API spend.
Counters store counts only, never message content or first names.
Postgres is used when DATABASE_URL is set, memory otherwise. Memory
counters reset on restart and suit demo and local testing only.
"""
import json
import os
import threading

# lane: monthly cap (None = no monthly cap), daily cap per first name
LANES = {
    "demo": {"monthly": None, "daily_name": 20},
    "family": {"monthly": 300, "daily_name": 40},
    "teacher": {"monthly": 1000, "daily_name": 60},
    "school": {"monthly": 5000, "daily_name": 120},
    "district": {"monthly": None, "daily_name": 120},
    "messenger": {"monthly": None, "daily_name": 60},
}


def parse_access_codes(raw=None):
    """Parse ANNIE_ACCESS_CODES.

    JSON form: {"CODE1": {"lane": "family"}, "CODE2": {"lane": "district", "monthly": 20000}}
    Simple form: CODE1:family,CODE2:teacher,CODE3:district:20000
    Returns {code: {"lane": str, "monthly": int or None}}.
    """
    raw = (raw if raw is not None
           else os.environ.get("ANNIE_ACCESS_CODES", "")).strip()
    codes = {}
    if not raw:
        return codes
    if raw.startswith("{"):
        for code, spec in json.loads(raw).items():
            if isinstance(spec, str):
                spec = {"lane": spec}
            codes[code.strip()] = {
                "lane": spec.get("lane", "family"),
                "monthly": spec.get("monthly"),
            }
        return codes
    for part in raw.split(","):
        bits = [b.strip() for b in part.split(":") if b.strip()]
        if len(bits) >= 2:
            codes[bits[0]] = {
                "lane": bits[1],
                "monthly": int(bits[2]) if len(bits) > 2 else None,
            }
    return codes


class MemoryCounterStore:
    def __init__(self):
        self.counts = {}
        self.lock = threading.Lock()

    def get(self, key, period):
        with self.lock:
            return self.counts.get((key, period), 0)

    def increment(self, key, period):
        with self.lock:
            self.counts[(key, period)] = self.counts.get((key, period), 0) + 1
            return self.counts[(key, period)]


class PostgresCounterStore:
    """Small Render Postgres. Table created on first use.

    Columns: counter_key, period, count. No content, no names.
    """

    def __init__(self, database_url):
        import psycopg  # optional dependency, imported only when used
        self.psycopg = psycopg
        self.url = database_url
        with self._conn() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS annie_counters ("
                "counter_key TEXT NOT NULL, period TEXT NOT NULL, "
                "count INTEGER NOT NULL DEFAULT 0, "
                "PRIMARY KEY (counter_key, period))")
            conn.commit()

    def _conn(self):
        return self.psycopg.connect(self.url)

    def get(self, key, period):
        with self._conn() as conn:
            row = conn.execute(
                "SELECT count FROM annie_counters "
                "WHERE counter_key=%s AND period=%s", (key, period)).fetchone()
            return row[0] if row else 0

    def increment(self, key, period):
        with self._conn() as conn:
            row = conn.execute(
                "INSERT INTO annie_counters (counter_key, period, count) "
                "VALUES (%s, %s, 1) "
                "ON CONFLICT (counter_key, period) "
                "DO UPDATE SET count = annie_counters.count + 1 "
                "RETURNING count", (key, period)).fetchone()
            conn.commit()
            return row[0]


def default_store():
    url = os.environ.get("DATABASE_URL", "")
    if url:
        try:
            return PostgresCounterStore(url)
        except Exception:
            pass  # fall back to memory rather than going dark
    return MemoryCounterStore()

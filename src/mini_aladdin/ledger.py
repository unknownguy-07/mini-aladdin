"""Append-only, hash-chained, idempotent event ledger — the single source of truth.

Fool-proof rules implemented here:
- One writer. Only append() mutates the log.
- Idempotency: appending the same event_id is a no-op (no double-count).
- Hash chain: hash = sha256(prev_hash || payload) — tamper-evident.
- Bitemporal: valid_time (trade date) + recorded_time (booked time).
- Corrections are new events, never edits.
"""
from __future__ import annotations
import hashlib, json, sqlite3
from decimal import Decimal
from .domain import Event


def _hash(prev_hash: str, payload: dict) -> str:
    return hashlib.sha256(f"{prev_hash}|{json.dumps(payload, sort_keys=True)}".encode()).hexdigest()


class Ledger:
    def __init__(self, path: str = "mini_aladdin.db"):
        self.conn = sqlite3.connect(path)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, event_id TEXT UNIQUE, "
            "schema_version INTEGER, valid_time TEXT, recorded_time TEXT, type TEXT, "
            "portfolio_id TEXT, payload TEXT, prev_hash TEXT, hash TEXT)"
        )
        self.conn.execute("CREATE TABLE IF NOT EXISTS outbox(event_id TEXT PRIMARY KEY, payload TEXT)")
        self.conn.execute("CREATE TABLE IF NOT EXISTS quarantine(reason TEXT, payload TEXT)")
        self.conn.commit()
        self._seen = {r[0] for r in self.conn.execute("SELECT event_id FROM events").fetchall()}
        self._last_hash = self.conn.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        self._last_hash = self._last_hash[0] if self._last_hash else ""

    def append(self, event_id: str, type_: str, portfolio_id: str, payload: dict,
               valid_time: str, recorded_time: str, schema_version: int = 1) -> Event | None:
        """Append one event in a single transaction (event + outbox together)."""
        if event_id in self._seen:  # idempotent — re-append is a no-op
            return None
        h = _hash(self._last_hash, payload)
        seq = self.conn.execute("SELECT MAX(seq) FROM events").fetchone()[0] or 0
        seq += 1
        self.conn.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",
            (seq, event_id, schema_version, valid_time, recorded_time, type_, portfolio_id,
             json.dumps(payload, sort_keys=True), self._last_hash, h),
        )
        self.conn.execute("INSERT INTO outbox VALUES(?,?)", (event_id, json.dumps(payload, sort_keys=True)))
        self.conn.commit()
        self._seen.add(event_id)
        self._last_hash = h
        return Event(seq, event_id, schema_version, valid_time, recorded_time, type_, portfolio_id, payload, self._last_hash, h)

    def quarantine(self, reason: str, payload: dict) -> None:
        self.conn.execute("INSERT INTO quarantine VALUES(?,?)", (reason, json.dumps(payload, sort_keys=True)))
        self.conn.commit()

    def events(self) -> list[Event]:
        rows = self.conn.execute(
            "SELECT seq,event_id,schema_version,valid_time,recorded_time,type,portfolio_id,payload,prev_hash,hash "
            "FROM events ORDER BY seq").fetchall()
        return [Event(r[0], r[1], r[2], r[3], r[4], r[5], r[6], json.loads(r[7]), r[8], r[9]) for r in rows]

    def verify_chain(self) -> bool:
        """Recompute the hash chain — tamper-evident audit."""
        prev = ""
        for e in self.events():
            if e.prev_hash != prev:
                return False
            if _hash(prev, e.payload) != e.hash:
                return False
            prev = e.hash
        return True

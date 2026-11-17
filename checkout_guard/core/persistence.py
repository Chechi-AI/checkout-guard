"""SQLite persistence: state-machine checkpoints and the spend ledger."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS checkpoints (
    session_id TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    state      TEXT NOT NULL,
    ts         TEXT NOT NULL,
    snapshot   TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);
CREATE TABLE IF NOT EXISTS payments (
    mandate_id   TEXT PRIMARY KEY,           -- one payment per mandate, enforced by the DB
    user_id      TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    payment_id   TEXT NOT NULL,
    idem_key     TEXT NOT NULL,
    ts           TEXT NOT NULL,
    authorization TEXT NOT NULL DEFAULT 'mandate'  -- 'mandate' (autonomous) or 'exact_quote' (user exception)
);
"""


class Store:
    def __init__(self, path: str = ":memory:"):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(payments)")}
        if "authorization" not in cols:  # ledger file created before payments recorded their authorization
            with self._db:
                self._db.execute("ALTER TABLE payments ADD COLUMN authorization TEXT NOT NULL DEFAULT 'mandate'")
        self._lock = threading.Lock()

    # ---------------------------------------------------------- checkpoints
    def checkpoint(self, session_id: str, state: str, snapshot: dict[str, Any]) -> int:
        with self._lock, self._db:
            cur = self._db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM checkpoints WHERE session_id=?",
                                   (session_id,))
            seq = cur.fetchone()[0]
            self._db.execute("INSERT INTO checkpoints VALUES (?,?,?,?,?)",
                             (session_id, seq, state, _now().isoformat(), json.dumps(snapshot, default=str)))
            return seq

    def latest_checkpoint(self, session_id: str) -> tuple[str, dict[str, Any]] | None:
        row = self._db.execute("SELECT state, snapshot FROM checkpoints WHERE session_id=? ORDER BY seq DESC LIMIT 1",
                               (session_id,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def first_checkpoint(self, session_id: str) -> dict[str, Any]:
        row = self._db.execute("SELECT snapshot FROM checkpoints WHERE session_id=? ORDER BY seq LIMIT 1",
                               (session_id,)).fetchone()
        if row is None:
            raise KeyError(session_id)
        return json.loads(row[0])

    def history(self, session_id: str) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT state FROM checkpoints WHERE session_id=? ORDER BY seq",
                                               (session_id,))]

    # ---------------------------------------------------------- ledger
    def payment_for_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT payment_id, amount_cents, idem_key, authorization FROM payments "
                               "WHERE mandate_id=?", (mandate_id,)).fetchone()
        return ({"payment_id": row[0], "amount_cents": row[1], "idem_key": row[2], "authorization": row[3]}
                if row else None)

    def record_payment(self, mandate_id: str, user_id: str, amount_cents: int, payment_id: str, idem_key: str,
                       authorization: str = "mandate") -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO payments VALUES (?,?,?,?,?,?,?)",
                             (mandate_id, user_id, amount_cents, payment_id, idem_key, _now().isoformat(),
                              authorization))

    def spend_last_24h(self, user_id: str) -> tuple[int, int]:
        since = (_now() - timedelta(hours=24)).isoformat()
        row = self._db.execute("SELECT COALESCE(SUM(amount_cents),0), COUNT(*) FROM payments "
                               "WHERE user_id=? AND ts>=?", (user_id, since)).fetchone()
        return int(row[0]), int(row[1])


def _now() -> datetime:
    return datetime.now(timezone.utc)

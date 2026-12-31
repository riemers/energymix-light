"""SQLite-opslag in /data (blijft staan bij updates van de add-on)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .detector import Run, Step
from .mapping import Signature

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, phases TEXT, watts REAL, t_on REAL, t_off REAL, lost INTEGER);
CREATE TABLE IF NOT EXISTS steps (t REAL, phases TEXT, delta REAL);
CREATE TABLE IF NOT EXISTS sigs (id INTEGER PRIMARY KEY, name TEXT, phases TEXT, watts REAL, ignored INTEGER);
CREATE TABLE IF NOT EXISTS minutes (m INTEGER, phase INTEGER, w REAL, PRIMARY KEY (m, phase));
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE INDEX IF NOT EXISTS steps_t ON steps (t);
"""


def _p(phases: tuple[int, ...]) -> str:
    return ",".join(map(str, phases))


def _u(s: str) -> tuple[int, ...]:
    return tuple(int(x) for x in s.split(","))


class Store:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    # --- instellingen en toestand
    def get(self, key: str, default=None):
        r = self.db.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, key: str, value) -> None:
        self.db.execute("INSERT INTO kv VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                        (key, json.dumps(value)))

    # --- metingen
    def save_run(self, r: Run) -> None:
        if r.id is None:
            r.id = self.db.execute("INSERT INTO runs (phases, watts, t_on, t_off, lost) VALUES (?,?,?,?,?)",
                                   (_p(r.phases), r.watts, r.t_on, r.t_off, int(r.lost))).lastrowid
        else:
            self.db.execute("UPDATE runs SET watts = ?, t_on = ?, t_off = ?, lost = ? WHERE id = ?",
                            (r.watts, r.t_on, r.t_off, int(r.lost), r.id))

    def runs(self, since: float = 0.0, only_open: bool = False) -> list[Run]:
        where = "t_off IS NULL" if only_open else "(t_off IS NULL OR t_off >= ?)"
        rows = self.db.execute(f"SELECT id, phases, watts, t_on, t_off, lost FROM runs WHERE {where}",
                               () if only_open else (since,))
        return [Run(_u(p), w, on, off, bool(lost), i) for i, p, w, on, off, lost in rows]

    def add_step(self, s: Step) -> None:
        self.db.execute("INSERT INTO steps VALUES (?,?,?)", (s.t, _p(s.phases), s.delta))

    def steps(self, limit: int) -> list[Step]:
        rows = self.db.execute("SELECT t, phases, delta FROM steps ORDER BY t DESC LIMIT ?", (limit,))
        return [Step(t, _u(p), d) for t, p, d in rows]

    def add_minute(self, m: int, phase: int, w: float) -> None:
        self.db.execute("INSERT OR REPLACE INTO minutes VALUES (?,?,?)", (m, phase, w))

    def minutes(self, since_m: int) -> list[tuple[int, int, float]]:
        return self.db.execute("SELECT m, phase, w FROM minutes WHERE m >= ? ORDER BY m", (since_m,)).fetchall()

    # --- namen
    def sigs(self) -> list[Signature]:
        return [Signature(i, n, _u(p), w, bool(ig)) for i, n, p, w, ig in
                self.db.execute("SELECT id, name, phases, watts, ignored FROM sigs ORDER BY id")]

    def add_sig(self, name: str, phases: tuple[int, ...], watts: float, ignored: bool = False) -> None:
        self.db.execute("INSERT INTO sigs (name, phases, watts, ignored) VALUES (?,?,?,?)",
                        (name, _p(phases), watts, int(ignored)))
        self.commit()

    def rename(self, old: str, new: str) -> None:
        self.db.execute("UPDATE sigs SET name = ? WHERE name = ? AND ignored = 0", (new, old))
        self.commit()

    def delete_sigs(self, ids: list[int]) -> None:
        self.db.executemany("DELETE FROM sigs WHERE id = ?", [(i,) for i in ids])
        self.commit()

    def reset_measurements(self) -> None:
        """Alles opnieuw afleiden (andere sensoren of nieuwe herkenning). Namen blijven staan."""
        for t in ("runs", "steps", "minutes"):
            self.db.execute(f"DELETE FROM {t}")
        self.db.execute("DELETE FROM kv WHERE k = 'state'")
        self.commit()

    def rewind(self, t: float) -> None:
        self.db.execute("DELETE FROM steps WHERE t > ?", (t,))
        self.db.execute("DELETE FROM runs WHERE COALESCE(t_on, t_off) > ?", (t,))
        self.db.execute("UPDATE runs SET t_off = NULL, lost = 0 WHERE t_off > ?", (t,))
        self.commit()

    def purge(self, now: float) -> None:
        self.db.execute("DELETE FROM runs WHERE t_off < ?", (now - 120 * 86400,))
        self.db.execute("DELETE FROM steps WHERE t < ?", (now - 14 * 86400,))
        self.db.execute("DELETE FROM minutes WHERE m < ?", (int(now // 60) - 8 * 1440,))
        self.commit()

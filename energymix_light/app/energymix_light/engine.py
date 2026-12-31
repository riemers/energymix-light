"""Verbindt Home Assistant, de herkenning en de opslag."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import sources
from .detector import PhaseDetector, Pipeline, Run, Step, Tracker
from .ha import HomeAssistant
from .mapping import DAY, build, match_signature
from .sources import Source, number
from .store import Store
from .teach import Teach

log = logging.getLogger(__name__)

ALGO = 1  # ophogen als de herkenning verandert: dan wordt de geschiedenis opnieuw bekeken
HISTORY_DAYS = 10  # zover bewaart HA standaard de ruwe metingen
DEFAULT_MIN_W = 700
CHUNK_S = 6 * 3600


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Engine:
    def __init__(self, store: Store, session=None):
        self.store = store
        self.ha = HomeAssistant(session, self.on_change) if session else None
        self.tz = ZoneInfo("Europe/Amsterdam")
        self.src: dict[int, Source] = {}
        self.auto = True
        self.pipe = Pipeline()
        self.raw: dict[str, float | None] = {}
        self.buffer: list[tuple[str, float, float | None]] | None = []  # tijdens inlezen: live even opsparen
        self.learning = False
        self.progress = 0.0
        self.teach: Teach | None = None
        self.now_w: dict[int, float | None] = {}
        self._minute: dict[int, list[float]] = {}
        self._cache: tuple[float, dict] | None = None
        self._restart = asyncio.Event()
        self._last_save = 0.0
        if self.store.get("algo") != ALGO:
            self.store.reset_measurements()
            self.store.set("algo", ALGO)
            self.store.commit()

    # ------------------------------------------------------------ bronnen
    def choose_sources(self) -> None:
        states = self.ha.states
        manual = self.store.get("sources")
        self.auto = not manual
        if manual:
            found = {int(p): s for p, e in manual.items() if e and (s := sources.make(e, states))}
        else:
            found = sources.detect(states)
        used = {str(p): s.entity for p, s in found.items()}
        if found and used != self.store.get("used"):
            log.info("Fases: %s", used)
            self.store.reset_measurements()
            self.store.set("used", used)
            self.store.commit()
        self.src = found

    def _load_state(self) -> float | None:
        """Vorige stand terugzetten. Geeft het tijdstip van de laatst verwerkte meting."""
        self.pipe = Pipeline()
        self.raw, self._minute = {}, {}
        st = self.store.get("state")
        if not st:
            return None
        self.store.rewind(st["t"])  # wat na dit punt al was opgeslagen, wordt zo opnieuw bekeken
        self.pipe.tracker = Tracker([r for r in self.store.runs(only_open=True) if r.t_on is not None])
        self.pipe.tracker.floor = {int(p): v for p, v in st["floor"].items()}
        for p, (level, last_t) in st["det"].items():
            self.pipe.det[int(p)] = PhaseDetector(int(p), level, last_t)
        return st["t"]

    def save_state(self) -> None:
        """Alleen op een rustig moment: halverwege een stap zou die na een herstart zoek zijn."""
        busy = self.pipe.comb.buf or self.pipe.tracker.partial or any(d.moving for d in self.pipe.det.values())
        ts = [] if busy else [d.last_t for p, d in self.pipe.det.items() if d.last_t and p in self.src]
        if ts:
            self.store.set("state", {"t": max(ts), "floor": self.pipe.tracker.floor,
                                     "det": {p: [d.level, d.last_t] for p, d in self.pipe.det.items()}})
        self.store.commit()

    # ------------------------------------------------------------- meten
    def on_change(self, eid: str, new: dict | None) -> None:
        if not any(eid in (s.entity, s.back) for s in self.src.values()):
            return
        t = time.time()
        if new and new.get("last_updated"):
            t = datetime.fromisoformat(new["last_updated"]).timestamp()
        if self.buffer is not None:
            self.buffer.append((eid, t, number(new)))
        else:
            self.sample(eid, t, number(new))

    def sample(self, eid: str, t: float, v: float | None) -> None:
        self.raw[eid] = v
        for p, s in self.src.items():
            if eid not in (s.entity, s.back):
                continue
            use = self.raw.get(s.entity)
            back = (self.raw.get(s.back) or 0.0) if s.back else 0.0
            if use is None:
                self.pipe.lost(p)
                self.now_w[p] = None
                continue
            w = (use - back) * s.factor
            self.now_w[p] = w
            self._add_minute(p, t, w)
            self._handle(*self.pipe.feed(p, t, w))

    def tick(self, t: float) -> None:
        if self.buffer is None:
            self._handle(*self.pipe.advance(t))

    def _handle(self, steps: list[Step], runs: list[Run]) -> None:
        for s in steps:
            self.store.add_step(s)
            if self.teach and self.buffer is None:
                self.teach.add(s)
        for r in runs:
            self.store.save_run(r)
        if steps or runs:
            self._cache = None

    def _add_minute(self, p: int, t: float, w: float) -> None:
        m = int(t // 60)
        b = self._minute.get(p)
        if b and b[0] != m:
            self.store.add_minute(int(b[0]), p, b[1] / b[2])
            for gap in range(int(b[0]) + 1, min(m, int(b[0]) + 10)):  # ongewijzigde waarde: niets gemeld
                self.store.add_minute(gap, p, b[3])
            b = None
        if not b:
            b = self._minute[p] = [m, 0.0, 0, w]
        b[1] += w
        b[2] += 1
        b[3] = w

    # -------------------------------------------------------- geschiedenis
    async def on_connect(self) -> None:
        cfg = await self.ha.call({"type": "get_config"})
        try:
            self.tz = ZoneInfo(cfg.get("time_zone") or "Europe/Amsterdam")
        except (KeyError, ValueError):
            pass
        while True:
            self._restart.clear()
            self.buffer = []
            self.choose_sources()
            if self.src:
                await self.catch_up()
            # Geen sensoren: elke minuut opnieuw kijken (dongle kan later opstarten)
            try:
                await asyncio.wait_for(self._restart.wait(), None if self.src else 60)
            except asyncio.TimeoutError:
                pass

    async def catch_up(self) -> None:
        self.learning, self.progress = True, 0.0
        try:
            last = self._load_state()
            now = time.time()
            start = max(last or 0.0, now - HISTORY_DAYS * DAY)
            ids = [e for s in self.src.values() for e in (s.entity, s.back) if e]
            t0, n = start, 0
            while t0 < now:
                t1 = min(now, t0 + CHUNK_S)
                res = await self.ha.call({
                    "type": "history/history_during_period", "start_time": iso(t0), "end_time": iso(t1),
                    "entity_ids": ids, "minimal_response": True, "no_attributes": True,
                    "significant_changes_only": False}, timeout=120)
                pts = []
                for eid, rows in (res or {}).items():
                    for r in rows:
                        t = r.get("lu") or r.get("lc")
                        if t is not None:
                            pts.append((max(t, t0), eid, number({"state": r.get("s")})))
                pts.sort(key=lambda x: x[0])
                for i, (t, eid, v) in enumerate(pts):
                    self.sample(eid, t, v)
                    if i % 500 == 499:
                        await asyncio.sleep(0)  # dashboard blijft reageren
                n += len(pts)
                t0 = t1
                self.progress = (t0 - start) / max(1.0, now - start)
                self.save_state()
            for eid, t, v in self.buffer or []:
                if t > now:
                    self.sample(eid, t, v)
            self.save_state()
            log.info("Geschiedenis bekeken: %d metingen over %.1f uur", n, (now - start) / 3600)
        except RuntimeError as e:
            log.warning("Geschiedenis niet beschikbaar (%s), verder met live metingen", e)
        finally:
            self.learning = False
        self.buffer = None
        for s in self.src.values():  # beginstand als er geen geschiedenis was
            for eid in (s.entity, s.back):
                if eid and eid not in self.raw and (v := number(self.ha.states.get(eid))) is not None:
                    self.sample(eid, time.time(), v)

    # ------------------------------------------------------------ bediening
    def set_sources(self, chosen: dict[str, str] | None) -> None:
        self.store.set("sources", chosen or None)
        self.store.commit()
        self._cache = None
        self._restart.set()

    @property
    def min_w(self) -> int:
        return self.store.get("min_w", DEFAULT_MIN_W)

    def changed(self) -> None:
        self._cache = None

    def map(self, now: float) -> dict:
        if self._cache and now - self._cache[0] < 20:
            return self._cache[1]
        first = self.store.db.execute("SELECT MIN(m) FROM minutes").fetchone()[0]
        since = first * 60.0 if first else now
        sigs = self.store.sigs()
        data = build(self.store.runs(now - 60 * DAY), sigs, self.min_w, now, since, self.tz)
        data["since"] = since
        recent = []
        for s in self.store.steps(60):
            if abs(s.delta) * len(s.phases) < self.min_w:
                continue
            sig = match_signature(s.phases, abs(s.delta), sigs)
            recent.append({"t": s.t, "phases": list(s.phases), "watts": round(s.delta),
                           "name": sig.name if sig and not sig.ignored else None, "ignored": bool(sig and sig.ignored)})
        data["recent"] = recent[:12]
        data["base"] = self.baseline(now)
        self._cache = (now, data)
        return data

    def baseline(self, now: float) -> dict[int, dict]:
        """Laagste stand per fase in het afgelopen etmaal: wat er (bijna) altijd aan staat."""
        by: dict[int, list[float]] = {}
        for _, p, w in self.store.minutes(int(now // 60) - 1440):
            by.setdefault(p, []).append(w)
        return {p: {"w": round(sorted(v)[int(0.02 * len(v))]), "hours": round(len(v) / 60, 1)}
                for p, v in by.items() if len(v) >= 60}

    def state(self) -> dict:
        now = time.time()
        d = self.map(now)
        phases = []
        for p in sorted(self.src):
            on = [{"name": x.get("name"), "watts": x["watts"], "phases": x["phases"]}
                  for x in (*d["devices"], *d["unknown"]) if x["on"] and p in x["phases"]]
            w = self.now_w.get(p)
            phases.append({"phase": p, "w": None if w is None else round(w), "moving": self.pipe.det[p].moving,
                           "on": on, "base": d["base"].get(p)})
        return {
            "now": now, "tz": str(self.tz), "connected": bool(self.ha and self.ha.connected), "learning": self.learning,
            "progress": round(self.progress, 2), "since": d["since"], "min_w": self.min_w, "phases": phases,
            "devices": d["devices"], "unknown": d["unknown"], "ignored": d["ignored"], "recent": d["recent"],
            "teach": self.teach.status(now) if self.teach else None,
            "sources": {"auto": self.auto, "used": {p: s.entity for p, s in self.src.items()},
                        "amps": any(s.factor == 230.0 for s in self.src.values())},
        }

    async def run(self) -> None:
        async def ticker():
            while True:
                await asyncio.sleep(2)
                now = time.time()
                try:
                    self.tick(now)
                    if now - self._last_save > 60 and not self.learning:
                        self._last_save = now
                        self.save_state()
                        self.store.purge(now)
                except Exception:  # noqa: BLE001
                    log.exception("Fout in de achtergrondlus")

        t = asyncio.create_task(ticker())
        try:
            await self.ha.run(self.on_connect)
        finally:
            t.cancel()
            if not self.learning:
                self.save_state()

"""Grote verbruikers vinden in het vermogen per fase.

Gemaakt voor slimme-meterdata die ongeveer elke 10 seconden binnenkomt. De stappen:

1. PhaseDetector: per fase een sprong naar een nieuw, rustig niveau.
2. Combiner: gelijktijdige, even grote sprongen op meerdere fases zijn één apparaat.
3. Tracker: koppelt aan en uit tot een periode ("run"). Een apparaat dat al aan stond en
   uitgaat telt ook: dan is alleen het begin onbekend. Dat is belangrijk in een huis waar
   kachels vrijwel altijd aan staan.

Alles hier is puur (geen klok, geen database), zodat geschiedenis en live hetzelfde pad volgen.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from itertools import combinations
from math import log10
from statistics import mean, median

STORE_MIN_W = 300.0  # kleinere stappen bewaren we niet; de UI filtert daarboven op "groot"
SETTLE_S = 10.5  # zo lang rustig = nieuw niveau (minimaal 2 metingen)
MAX_TRANSITION_S = 90.0  # langer onrustig: geen nette stap
MAX_GAP_S = 600.0  # langer geen meting: niveau en open apparaten zijn onbekend
SAME_TIME_S = 12.0  # sprongen op meerdere fases binnen zoveel s horen bij elkaar
SAME_SIZE = 0.2
PARTIAL_S = 45.0  # zo lang kan een uit-stap nog bij een volgende uit-stap horen


def tol_level(level: float) -> float:
    """Schommeling die nog als zelfde niveau telt."""
    return max(60.0, 0.03 * abs(level))


def tol_match(watts: float) -> float:
    """Verschil tussen twee metingen van hetzelfde apparaat (netspanning, opwarmen, ruis)."""
    return max(60.0, 0.09 * abs(watts))


@dataclass
class Step:
    t: float
    phases: tuple[int, ...]
    delta: float  # per fase, met teken


@dataclass
class Run:
    phases: tuple[int, ...]
    watts: float  # per fase
    t_on: float | None  # None: stond al aan voordat we keken
    t_off: float | None = None  # None: staat nog aan
    lost: bool = False  # uitgaan gemist; einde is een schatting
    id: int | None = None


class PhaseDetector:
    def __init__(self, phase: int, level: float | None = None, last_t: float | None = None):
        self.phase = phase
        self.level = level
        self.last_t = last_t
        self.trans: list[tuple[float, float]] = []
        self.warm: list[tuple[float, float]] = []

    @property
    def moving(self) -> bool:
        return bool(self.trans)

    @staticmethod
    def _tail(pts: list[tuple[float, float]]) -> list[float]:
        now = pts[-1][0]
        tail = [w for t, w in pts if now - t <= SETTLE_S]
        # Bij snelle meters moet het venster ook echt vol zijn, anders "rust" hij na 2 seconden
        if len(tail) >= 2 and now - pts[0][0] >= SETTLE_S * 0.7:
            return tail
        return [w for _, w in pts[-2:]] if now - pts[0][0] >= SETTLE_S * 0.7 else []

    @classmethod
    def _settled(cls, pts: list[tuple[float, float]]) -> float | None:
        tail = cls._tail(pts)
        if len(tail) < 2:
            return None
        m = mean(tail)
        return m if max(tail) - min(tail) <= tol_level(m) else None

    def feed(self, t: float, w: float) -> Step | None:
        if self.last_t is not None and t - self.last_t > MAX_GAP_S:
            self.level, self.trans, self.warm = None, [], []
        self.last_t = t
        if self.level is None:
            self.warm = (self.warm + [(t, w)])[-60:]
            self.level = self._settled(self.warm)
            if self.level is not None:
                self.warm = []
            return None
        if not self.trans and abs(w - self.level) <= tol_level(self.level):
            self.level += 0.1 * (w - self.level)
            return None
        self.trans.append((t, w))
        new = self._settled(self.trans)
        if new is not None:
            t0, before = self.trans[0][0], self.level
            self.level, self.trans = new, []
            delta = new - before
            return Step(t0, (self.phase,), delta) if abs(delta) >= STORE_MIN_W else None
        if t - self.trans[0][0] > MAX_TRANSITION_S:
            self.level = median(x for _, x in self.trans[-5:])
            self.trans = []
        return None


class Combiner:
    """Houdt stappen even vast om gelijktijdige stappen op andere fases erbij te pakken."""

    def __init__(self, hold_s: float = 14.0):
        self.hold_s = hold_s
        self.buf: list[tuple[float, Step]] = []  # (moment van ontdekken, stap)

    def add(self, now: float, step: Step) -> None:
        self.buf.append((now, step))

    def flush(self, now: float, force: bool = False) -> list[Step]:
        out = []
        while self.buf and (force or now - self.buf[0][0] >= self.hold_s):
            _, s = self.buf.pop(0)
            group = [s]
            for item in list(self.buf):
                o = item[1]
                used = {p for g in group for p in g.phases}
                if (o.phases[0] not in used and (o.delta > 0) == (s.delta > 0) and abs(o.t - s.t) <= SAME_TIME_S
                        and abs(o.delta - s.delta) <= SAME_SIZE * max(abs(o.delta), abs(s.delta))):
                    group.append(o)
                    self.buf.remove(item)
            out.append(Step(min(g.t for g in group), tuple(sorted(p for g in group for p in g.phases)),
                            mean(g.delta for g in group)))
        return out


def _cost(runs: tuple[Run, ...], off: float, t: float, age_weight: float) -> float:
    """Hoe goed verklaren deze apparaten de uit-stap? Iets dat al uren aan staat gaat minder snel
    precies nu uit dan iets dat net aanging, dus ouder is iets duurder."""
    age_min = max(1.0, (t - min(r.t_on or t for r in runs)) / 60)
    return abs(sum(r.watts for r in runs) - off) / tol_match(off) + age_weight * log10(age_min)


class Tracker:
    def __init__(self, open_runs: list[Run] | None = None):
        self.open: list[Run] = list(open_runs or [])
        # Wat er op een fase overblijft als je de herkende apparaten eraf haalt: het vaste verbruik
        self.floor: dict[int, float] = {}
        self.partial: list[Step] = []  # uit-stappen waar (nog) geen apparaat bij past

    def step(self, s: Step) -> list[Run]:
        """Verwerkt een stap en geeft de nieuwe of gewijzigde runs terug."""
        if s.delta > 0:
            r = Run(s.phases, s.delta, s.t)
            self.open.append(r)
            return [r]
        done = self._match(s)
        if done is not None:
            return done
        # Meters middelen over ~10 s, dus één keer uit kan als twee stappen omlaag binnenkomen
        for part in [x for x in self.partial if x.phases == s.phases and s.t - x.t <= PARTIAL_S]:
            done = self._match(Step(part.t, s.phases, part.delta + s.delta))
            if done is not None:
                self.partial.remove(part)
                return done
        self.partial.append(s)
        return []

    def _match(self, s: Step) -> list[Run] | None:
        off = -s.delta
        same = [o for o in self.open if o.phases == s.phases]
        fits = [o for o in same if abs(o.watts - off) <= tol_match(max(o.watts, off))]
        if not fits and len(same) == 1 and abs(same[0].watts - off) <= 0.2 * max(same[0].watts, off):
            fits = same  # er staat maar één ding aan, dan mag het iets ruimer (kachel die warm wordt trekt minder)
        if fits:
            best = min(fits, key=lambda o: _cost((o,), off, s.t, 0.3))
            self.open.remove(best)
            best.t_off, best.watts = s.t, (best.watts + off) / 2
            return [best]
        # Twee of drie apparaten die (vrijwel) tegelijk uitgaan; meetfouten tellen dan op
        sets = [c for n in (2, 3) for c in combinations(same, n)
                if abs(sum(o.watts for o in c) - off) <= tol_match(off) * 1.4]
        if sets:
            done = list(min(sets, key=lambda c: _cost(c, off, s.t, 0.5)))
            for r in done:
                self.open.remove(r)
                r.t_off = s.t
            return done
        return None

    def expire(self, now: float, force: bool = False) -> list[Run]:
        """Losse uit-stappen waar niets bij paste: dat apparaat stond al aan voordat we keken."""
        old = [s for s in self.partial if force or now - s.t > PARTIAL_S]
        self.partial = [s for s in self.partial if s not in old]
        return [Run(s.phases, -s.delta, None, s.t) for s in old]

    def check(self, phase: int, level: float, t: float) -> list[Run]:
        """Zakt een fase onder het vaste verbruik plus wat er "aan" staat, dan is een uit-moment gemist."""
        gone = []
        while True:
            on = [o for o in self.open if phase in o.phases]
            floor = self.floor[phase] = min(self.floor.get(phase, level), level)
            rest = level - sum(o.watts for o in on)
            if not on:
                self.floor[phase] += 0.002 * (level - floor)  # vast verbruik mag langzaam mee omhoog
                return gone
            short = floor - rest
            r = min(on, key=lambda o: (round(abs(o.watts - short) / 200), -(o.t_on or 0)))
            if short < STORE_MIN_W or short < 0.6 * r.watts:
                self.floor[phase] = max(0.0, min(floor, rest))
                return gone
            self.open.remove(r)
            r.t_off, r.lost = t, True
            gone.append(r)

    def drop_phase(self, phase: int, t: float) -> list[Run]:
        self.floor.pop(phase, None)
        gone = [o for o in self.open if phase in o.phases]
        for r in gone:
            self.open.remove(r)
            r.t_off, r.lost = t, True
        return gone


@dataclass
class _Last:
    t: float
    w: float


@dataclass
class Pipeline:
    """Metingen erin, stappen en runs eruit. Zelfde pad voor geschiedenis en live."""

    det: dict[int, PhaseDetector] = field(default_factory=lambda: {p: PhaseDetector(p) for p in (1, 2, 3)})
    tracker: Tracker = field(default_factory=Tracker)
    comb: Combiner = field(default_factory=Combiner)
    last: dict[int, _Last] = field(default_factory=dict)
    gaps: deque = field(default_factory=lambda: deque(maxlen=60))
    seen: dict[int, float] = field(default_factory=dict)

    @property
    def interval(self) -> float:
        return min(30.0, max(1.0, median(self.gaps))) if len(self.gaps) >= 5 else 10.0

    def feed(self, phase: int, t: float, w: float) -> tuple[list[Step], list[Run]]:
        prev = self.seen.get(phase)
        if prev is not None and t < prev:
            return [], []
        if prev is not None and 0.2 < t - prev < 60:
            self.gaps.append(t - prev)
        self.seen[phase] = t
        steps, runs = self.advance(t)
        last = self.last.get(phase)
        if last and t <= last.t:  # aangevulde meting was er net iets eerder
            t = last.t + 0.01
        s2, r2 = self._put(phase, t, w)
        return steps + s2, runs + r2

    def _put(self, phase: int, t: float, w: float) -> tuple[list[Step], list[Run]]:
        d = self.det[phase]
        runs: list[Run] = []
        if d.last_t is not None and t - d.last_t > MAX_GAP_S:
            runs += self.tracker.drop_phase(phase, d.last_t)
        self.last[phase] = _Last(t, w)
        step = d.feed(t, w)
        if step:
            self.comb.add(t, step)
        steps, r = self._flush(t)
        return steps, runs + r

    def _flush(self, t: float, force: bool = False) -> tuple[list[Step], list[Run]]:
        steps = self.comb.flush(t, force)
        runs: list[Run] = []
        for s in steps:
            runs += self.tracker.step(s)
        runs += self.tracker.expire(t, force)
        busy = {p for s in [*(b[1] for b in self.comb.buf), *self.tracker.partial] for p in s.phases}
        for p, d in self.det.items():
            if d.level is not None and not d.moving and p not in busy:
                runs += self.tracker.check(p, d.level, t)
        return steps, runs

    def advance(self, t: float) -> tuple[list[Step], list[Run]]:
        """Home Assistant meldt alleen veranderingen; een gelijke waarde vullen we zelf aan."""
        iv = self.interval
        steps: list[Step] = []
        runs: list[Run] = []
        while True:
            due = [(x.t + iv, p) for p, x in self.last.items() if t - x.t > 1.7 * iv]
            if not due:
                return steps, runs
            at, p = min(due)
            s, r = self._put(p, at, self.last[p].w)
            steps += s
            runs += r

    def lost(self, phase: int) -> None:
        """Sensor onbekend/onbeschikbaar: niet meer aanvullen."""
        self.last.pop(phase, None)

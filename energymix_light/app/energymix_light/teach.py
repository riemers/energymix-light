"""Inleren: de gebruiker zet één apparaat een paar keer aan en uit, wij zoeken wat meebeweegt."""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

from .detector import SAME_SIZE, Step

NEED = 4  # aan, uit, aan, uit
TIMEOUT_S = 30 * 60


@dataclass
class Teach:
    name: str
    t0: float
    steps: list[Step] = field(default_factory=list)

    def add(self, s: Step) -> None:
        if s.t >= self.t0 - 5:
            self.steps.append(s)

    def best(self) -> dict | None:
        """Groepje stappen met zelfde fase en vermogen dat het vaakst netjes afwisselt."""
        top = None
        for ref in self.steps:
            w = abs(ref.delta)
            grp = [s for s in self.steps if s.phases == ref.phases and abs(abs(s.delta) - w) <= SAME_SIZE * 0.75 * w]
            seq: list[Step] = []
            for s in sorted(grp, key=lambda s: s.t):
                if not seq or (s.delta > 0) != (seq[-1].delta > 0):
                    seq.append(s)
            m = median(abs(s.delta) for s in seq)
            key = (len(seq), m)
            if top is None or key > top[0]:
                top = (key, {"phases": list(ref.phases), "watts": round(m), "flips": len(seq),
                             "on": seq[-1].delta > 0, "last": seq[-1].t})
        return top[1] if top else None

    def status(self, now: float) -> dict:
        b = self.best()
        flips = b["flips"] if b else 0
        return {"name": self.name, "t0": self.t0, "need": NEED, "best": b, "can_save": flips >= 2,
                "sure": flips >= NEED, "waiting_s": round(now - (b["last"] if b else self.t0)),
                "expired": now - self.t0 > TIMEOUT_S and flips < 2}

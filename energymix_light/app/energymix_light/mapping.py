"""Van losse aan/uit-periodes naar een lijst apparaten, met een gok wat het is."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from zoneinfo import ZoneInfo

from .detector import Run, tol_match

DAY = 86400.0


@dataclass
class Signature:
    """Door de gebruiker benoemd (of genegeerd) patroon. Eén apparaat mag er meer hebben (stand 1, stand 2)."""

    id: int
    name: str
    phases: tuple[int, ...]
    watts: float
    ignored: bool = False


@dataclass
class Rule:
    name: str
    icon: str
    w: tuple[float, float]  # totaal vermogen
    dur_min: tuple[float, float]
    per_day: tuple[float, float] = (0.0, 1e9)
    n_phases: tuple[int, ...] = (1,)


# Typische waarden; deels overgenomen uit de Apparaten-tab van Energymix
RULES = [
    Rule("Elektrische kachel", "🔥", (600, 3500), (25, 1440), (0.0, 30)),
    Rule("Kachel of boiler met thermostaat", "🌡️", (600, 3500), (1, 25), (8, 300)),
    Rule("Elektrische boiler", "🚿", (1200, 3000), (30, 240), (0.5, 5)),
    Rule("Waterkoker", "☕", (1700, 3200), (0.7, 7), (0, 15)),
    Rule("Magnetron", "🍲", (900, 1700), (0.5, 15), (0, 10)),
    Rule("Wasmachine of vaatwasser", "👕", (1700, 2500), (5, 40), (0, 4)),
    Rule("Oven", "🍞", (1800, 3600), (10, 90), (0, 3)),
    Rule("Droger", "🌀", (1800, 2800), (20, 120), (0, 3)),
    Rule("Kookplaat", "🍳", (1000, 3700), (0.3, 30), (3, 100)),
    Rule("Föhn", "💨", (1000, 2200), (1, 12), (0, 4)),
    Rule("Airco of warmtepomp", "❄️", (500, 2500), (12, 150), (2, 40)),
    Rule("Kookplaat (meer fases)", "🍳", (2000, 11000), (0.5, 60), (0, 60), (2, 3)),
    Rule("Laadpaal", "🚗", (4000, 22000), (60, 900), (0, 3), (2, 3)),
    Rule("Warmtepomp (3 fase)", "❄️", (1500, 9000), (15, 600), (0, 30), (3,)),
    Rule("Krachtstroom-kachel", "🔥", (3000, 15000), (10, 1440), (0, 40), (2, 3)),
]

ICONS = (("kachel", "🔥"), ("verwarm", "🔥"), ("straler", "🔥"), ("heater", "🔥"), ("boiler", "🚿"), ("douche", "🚿"),
         ("waterkoker", "☕"), ("koffie", "☕"), ("magnetron", "🍲"), ("vaat", "🍽️"), ("was", "👕"), ("droger", "🌀"),
         ("oven", "🍞"), ("kook", "🍳"), ("inductie", "🍳"), ("airco", "❄️"), ("warmtepomp", "❄️"), ("auto", "🚗"),
         ("laad", "🚗"), ("sauna", "🧖"), ("pomp", "💧"), ("föhn", "💨"), ("vloer", "🌡️"))


def icon_for(name: str) -> str:
    low = name.lower()
    return next((i for k, i in ICONS if k in low), "🔌")


def _fit(v: float, lo: float, hi: float, width: float) -> float:
    if v <= 0:
        return 0.0
    if lo <= v <= hi:
        return 1.0
    d = math.log(lo / v) if v < lo else math.log(v / hi)
    return math.exp(-((d / width) ** 2))


def guess(total_w: float, dur_s: float | None, per_day: float, n_phases: int) -> list[dict]:
    if not dur_s:
        return []
    out = []
    for r in RULES:
        if n_phases not in r.n_phases:
            continue
        f = (_fit(total_w, *r.w, 0.25) * _fit(dur_s / 60, *r.dur_min, 0.5)
             * _fit(max(per_day, 0.01), max(r.per_day[0], 0.01), r.per_day[1], 0.8))
        if f >= 0.4:
            # Smal bereik zegt meer dan een breed bereik
            width = math.log(r.w[1] / r.w[0]) + math.log(r.dur_min[1] / r.dur_min[0])
            out.append((f - 0.03 * width, r))
    out.sort(key=lambda x: -x[0])
    return [{"name": r.name, "icon": r.icon} for _, r in out[:3]]


def match_signature(phases: tuple[int, ...], watts: float, sigs: list[Signature]) -> Signature | None:
    fits = [s for s in sigs if s.phases == phases and abs(s.watts - watts) <= tol_match(s.watts)]
    return min(fits, key=lambda s: abs(s.watts - watts)) if fits else None


def cluster(runs: list[Run]) -> list[list[Run]]:
    """Groepeer op fase en vermogen: steeds de waarde met de meeste buren eerst."""
    out = []
    by: dict[tuple[int, ...], list[Run]] = {}
    for r in runs:
        by.setdefault(r.phases, []).append(r)
    for rest in by.values():
        rest = sorted(rest, key=lambda r: r.watts)
        while rest:
            def near(c: Run) -> list[Run]:
                return [r for r in rest if abs(r.watts - c.watts) <= tol_match(c.watts)]
            best = max((near(c) for c in rest), key=len)
            m = median(r.watts for r in best)
            grp = [r for r in rest if abs(r.watts - m) <= tol_match(m)] or best
            out.append(grp)
            ids = {id(r) for r in grp}
            rest = [r for r in rest if id(r) not in ids]
    return out


def _parts(starts: list[float], tz: ZoneInfo) -> str:
    """Wanneer gaat hij meestal aan?"""
    if len(starts) < 4:
        return ""
    names = [(0, 6, "'s nachts"), (6, 12, "'s ochtends"), (12, 18, "'s middags"), (18, 24, "'s avonds")]
    hours = [datetime.fromtimestamp(t, tz).hour for t in starts]
    for lo, hi, n in names:
        if sum(lo <= h < hi for h in hours) >= 0.7 * len(hours):
            return f"meestal {n}"
    return ""


def summarize(runs: list[Run], now: float, since: float, tz: ZoneInfo, stat_days: float = 7.0) -> dict:
    """Samenvatting van alle runs van één apparaat. `since`: vanaf wanneer er gemeten is."""
    start = max(since, now - stat_days * DAY)
    days = max((now - start) / DAY, 1 / 24)
    w = median(r.watts for r in runs)
    phases = runs[0].phases
    kwh = 0.0
    recent = 0
    for r in runs:
        if r.lost:
            continue
        end = now if r.t_off is None else r.t_off
        # Begin onbekend: hij stond al aan toen het meten begon, of het aanzetten is gemist. Niet meetellen.
        if r.t_on is not None and end > start:
            kwh += r.watts * len(r.phases) * (end - max(r.t_on, start)) / 3.6e6
        if (r.t_on or r.t_off or 0) >= start:
            recent += 1
    durs = [r.t_off - r.t_on for r in runs if r.t_on is not None and r.t_off is not None and not r.lost]
    on = [r for r in runs if r.t_off is None]
    times = [t for r in runs for t in (r.t_on, r.t_off) if t is not None]
    per_day = recent / days if days >= 0.5 else recent
    dur = median(durs) if durs else (now - min(r.t_on for r in on) if on else None)
    return {
        "phases": list(phases), "watts": round(w), "total_w": round(w * len(phases)), "count": len(runs),
        "on": bool(on), "on_since": min((r.t_on for r in on), default=None),
        "last": max(times), "dur_s": dur, "dur_min_s": min(durs, default=None), "dur_max_s": max(durs, default=None),
        "per_day": round(per_day, 1), "kwh_day": round(kwh / max(days, 1.0), 2),
        "when": _parts([r.t_on for r in runs if r.t_on], tz),
    }


def build(runs: list[Run], sigs: list[Signature], min_w: float, now: float, since: float, tz: ZoneInfo) -> dict:
    """De kaart: benoemde apparaten, onbekende patronen en genegeerde."""
    named: dict[str, list[Run]] = {}
    rest = []
    for r in runs:
        s = match_signature(r.phases, r.watts, sigs)
        if s is None:
            if r.watts * len(r.phases) >= min_w:
                rest.append(r)
        elif not s.ignored:
            named.setdefault(s.name, []).append(r)
    devices = []
    for name in dict.fromkeys(s.name for s in sigs if not s.ignored):
        mine = [s for s in sigs if s.name == name and not s.ignored]
        parts = [g for g in cluster(named.get(name, []))]
        base = {"name": name, "icon": icon_for(name), "sig_ids": [s.id for s in mine],
                "levels": [{"phases": list(s.phases), "watts": round(s.watts)} for s in mine]}
        if parts:
            subs = [summarize(g, now, since, tz) for g in parts]
            top = max(subs, key=lambda x: (x["count"], x["watts"]))
            on = [x for x in subs if x["on"]]
            base |= top | {"count": sum(x["count"] for x in subs), "kwh_day": round(sum(x["kwh_day"] for x in subs), 2),
                           "per_day": round(sum(x["per_day"] for x in subs), 1), "last": max(x["last"] for x in subs),
                           "on": bool(on), "on_since": min((x["on_since"] for x in on), default=None)}
        else:
            s = mine[0]
            base |= {"phases": list(s.phases), "watts": round(s.watts), "total_w": round(s.watts * len(s.phases)),
                     "count": 0, "on": False, "on_since": None, "last": None, "dur_s": None, "dur_min_s": None,
                     "dur_max_s": None, "per_day": 0, "kwh_day": 0, "when": ""}
        devices.append(base)
    unknown = []
    for g in cluster(rest):
        if len(g) == 1 and (g[0].t_on is None or g[0].lost):
            continue  # één losse uit-stap of half gemiste periode: te weinig om te tonen
        x = summarize(g, now, since, tz)
        x["guesses"] = guess(x["total_w"], x["dur_s"], x["per_day"], len(x["phases"]))
        unknown.append(x)
    order = lambda x: (-x["on"], -x["kwh_day"], -x["count"])  # noqa: E731
    devices.sort(key=order)
    unknown.sort(key=lambda x: (x["count"] < 2, *order(x)))
    ignored = [{"id": s.id, "phases": list(s.phases), "watts": round(s.watts)} for s in sigs if s.ignored]
    return {"devices": devices, "unknown": unknown, "ignored": ignored}

"""Zelf de drie fase-sensoren vinden in Home Assistant."""

from __future__ import annotations

import re
from dataclasses import dataclass

TOKEN = re.compile(r"(?<![a-z0-9])(l|fase|phase|fase_l|phase_l)_?([123])(?![0-9])")
GOOD = ("delivered", "consum", "import", "verbruik", "afname", "active_power", "actief_vermogen", "grid", "net_",
        "power_l", "power_phase", "vermogen_fase")
BAD = ("returned", "export", "produc", "teruglever", "opbrengst", "inject", "reactive", "apparent", "solar", "zonne",
       "pv", "inverter", "omvormer", "battery", "accu", "batterij", "charger", "zappi", "wallbox", "laadpaal", "max",
       "peak", "piek", "average", "gemiddeld", "voltage", "spanning")
BACK = (("delivered", "returned"), ("consumption", "production"), ("consumed", "produced"), ("import", "export"),
        ("verbruik", "teruglevering"), ("verbruik", "productie"), ("afname", "teruglevering"))
FACTOR = {"W": 1.0, "kW": 1000.0, "MW": 1e6, "A": 230.0}


@dataclass(frozen=True)
class Source:
    entity: str
    back: str | None  # teruglevering op dezelfde fase (gaat eraf)
    factor: float


def factor(state: dict) -> float | None:
    a = state.get("attributes") or {}
    dc, unit = a.get("device_class"), a.get("unit_of_measurement")
    if unit == "A" and dc in ("current", None):
        return FACTOR["A"]
    return FACTOR.get(unit) if unit in ("W", "kW", "MW") and dc in ("power", None) else None


def number(state: dict | None) -> float | None:
    try:
        v = float((state or {}).get("state"))
    except (TypeError, ValueError):
        return None
    return v if abs(v) < 1e7 else None


def back_for(entity: str, states: dict[str, dict]) -> str | None:
    for a, b in BACK:
        if a in entity:
            other = entity.replace(a, b)
            if other in states and factor(states[other]) not in (None, FACTOR["A"]):
                return other
    return None


def make(entity: str, states: dict[str, dict]) -> Source | None:
    f = factor(states.get(entity) or {})
    if f is None:
        return None
    return Source(entity, back_for(entity, states) if f != FACTOR["A"] else None, f)


def candidates(states: dict[str, dict]) -> list[str]:
    """Alles wat je met de hand als fase zou kunnen kiezen."""
    return sorted(e for e, s in states.items() if e.startswith("sensor.") and factor(s) is not None)


def detect(states: dict[str, dict]) -> dict[int, Source]:
    """Beste groepje van drie sensoren die alleen in het fasenummer verschillen."""
    groups: dict[str, dict[int, str]] = {}
    for e in candidates(states):
        ms = list(TOKEN.finditer(e))
        if ms:
            m = ms[-1]
            groups.setdefault(e[:m.start(2)] + "#" + e[m.end(2):], {})[int(m.group(2))] = e
    best, best_score = {}, 0.0
    for key, g in groups.items():
        if set(g) != {1, 2, 3}:
            continue
        unit = factor(states[g[1]])
        score = 10.0 if unit == FACTOR["A"] else 50.0  # vermogen is veel nauwkeuriger dan hele ampères
        score += 10 * any(x in key for x in GOOD) - 60 * any(x in key for x in BAD)
        score += sum(5 for e in g.values() if number(states[e]) is not None)
        if score > best_score:
            best, best_score = g, score
    return {p: src for p, e in sorted(best.items()) if (src := make(e, states))}

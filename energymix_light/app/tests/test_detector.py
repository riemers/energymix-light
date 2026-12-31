import pytest
from conftest import House

from energymix_light.detector import Pipeline


def replay(house, t1, t0=0, every=10):
    p, runs, steps = Pipeline(), [], []
    for ph, t, w in house.samples(t0, t1, every):
        s, r = p.feed(ph, t, w)
        steps += s
        runs += [x for x in r if not any(x is y for y in runs)]
    return p, runs, steps


@pytest.mark.parametrize("every", [1, 10, 30])
def test_kachel_aan_en_uit(every):
    h = House()
    h.add((2,), 1950, 600, 4200)
    _, runs, _ = replay(h, 5000, every=every)
    assert len(runs) == 1
    r = runs[0]
    assert r.phases == (2,) and abs(r.watts - 1950) < 40
    assert abs(r.t_on - 600) < 40 and abs(r.t_off - 4200) < 40 and not r.lost


def test_kleine_dingen_vallen_weg():
    h = House()
    h.add((1,), 150, 600, 1200)
    h.add((1,), 250, 1500, 2400)
    assert replay(h, 3000)[1] == []


def test_stond_al_aan_en_gaat_even_uit():
    h = House()
    h.add((1,), 1700, -1, 1000)
    h.add((1,), 1700, 1100, 9999)
    p, runs, _ = replay(h, 3000)
    assert [(r.t_on is None, r.t_off is None) for r in runs] == [(True, False), (False, True)]
    assert len(p.tracker.open) == 1


def test_overlappende_apparaten():
    h = House()
    h.add((3,), 1200, 300, 5000)
    h.add((3,), 2100, 900, 1080)
    _, runs, _ = replay(h, 6000)
    got = sorted((round(r.watts, -2), round(r.t_off - r.t_on, -2)) for r in runs)
    assert got == [(1200, 4700), (2100, 200)]


def test_krachtstroom_is_een_apparaat():
    h = House()
    h.add((1, 2, 3), 3000, 600, 3000)
    _, runs, steps = replay(h, 4000)
    assert [r.phases for r in runs] == [(1, 2, 3)] and len(steps) == 2


def test_twee_tegelijk_uit():
    h = House()
    h.add((1,), 1000, 300, 3000)
    h.add((1,), 2000, 600, 3000)
    _, runs, _ = replay(h, 4000)
    assert all(r.t_off and not r.lost for r in runs) and len(runs) == 2


def test_gelijke_waarde_wordt_aangevuld():
    """HA meldt alleen veranderingen: na een sprong kan de volgende melding lang uitblijven."""
    p = Pipeline()
    for t in range(0, 200, 10):
        p.feed(1, t, 500 + t % 20)
    p.feed(1, 200, 2500)
    steps, _ = p.advance(260)
    assert len(steps) == 1 and abs(steps[0].delta - 2000) < 30


def test_korte_storing_en_lange_storing():
    h = House()
    h.add((1,), 2000, 300, 99999)
    p, _, _ = replay(h, 1000)
    p.lost(1)
    p.feed(1, 1200, 2400)
    p.feed(1, 1210, 2400)
    assert len(p.tracker.open) == 1  # 3 minuten weg: nog steeds aan
    p.lost(1)
    _, runs = p.feed(1, 9000, 400)
    assert p.tracker.open == [] and runs[0].lost

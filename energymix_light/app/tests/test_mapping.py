from zoneinfo import ZoneInfo

from energymix_light.detector import Run, Step
from energymix_light.mapping import Signature, build, guess
from energymix_light.sources import detect
from energymix_light.teach import Teach

TZ = ZoneInfo("Europe/Amsterdam")


def test_groeperen_naam_en_grens():
    runs = [Run((1,), 1500 + d, i * 5000, i * 5000 + 3600) for i, d in enumerate((-40, 0, 30, 20))]
    runs += [Run((1,), 2200, 30000, 30180), Run((2,), 1500, 100, 4000), Run((1,), 450, 100, 200)]
    d = build(runs, [Signature(1, "Kachel", (1,), 1480)], 700, 40000, 0, TZ)
    assert [(x["name"], x["count"]) for x in d["devices"]] == [("Kachel", 4)]
    assert abs(d["devices"][0]["kwh_day"] - 6.0) < 0.1
    assert {(tuple(x["phases"]), x["watts"]) for x in d["unknown"]} == {((1,), 2200), ((2,), 1500)}


def test_genegeerd_verdwijnt():
    runs = [Run((1,), 1500, 0, 100), Run((1,), 1500, 200, 300)]
    d = build(runs, [Signature(1, "", (1,), 1500, True)], 700, 1000, 0, TZ)
    assert d["unknown"] == [] and d["devices"] == [] and len(d["ignored"]) == 1


def test_gokken():
    assert guess(1500, 8 * 3600, 1, 1)[0]["name"] == "Elektrische kachel"
    assert guess(2200, 170, 5, 1)[0]["name"] == "Waterkoker"
    assert guess(1300, 300, 40, 1)[0]["name"].startswith("Kachel of boiler")


def st(v, unit="W", dc="power"):
    return {"state": v, "attributes": {"unit_of_measurement": unit, "device_class": dc}}


def test_fases_vinden():
    s = {f"sensor.nrg_power_delivered_l{i}": st("100.0") for i in (1, 2, 3)}
    s |= {f"sensor.nrg_power_returned_l{i}": st("0.0") for i in (1, 2, 3)}
    s |= {f"sensor.nrg_current_l{i}": st("3.0", "A", "current") for i in (1, 2, 3)}
    s |= {f"sensor.zappi_power_l{i}": st("9.0") for i in (1, 2, 3)}
    got = detect(s)
    assert got[2].entity == "sensor.nrg_power_delivered_l2" and got[2].back == "sensor.nrg_power_returned_l2"
    dsmr = {f"sensor.electricity_meter_power_consumption_phase_l{i}": st("0.4", "kW") for i in (1, 2, 3)}
    assert detect(dsmr)[3].factor == 1000
    amps = {f"sensor.nrg_current_l{i}": st("3.0", "A", "current") for i in (1, 2, 3)}
    assert detect(amps)[1].factor == 230
    assert detect({"sensor.x_l1": st("1")}) == {}


def test_inleren_kiest_het_apparaat_dat_meebeweegt():
    t = Teach("Kachel", 1000)
    t.add(Step(900, (2,), 1900))  # van voor het inleren
    for i, d in enumerate((1900, -1880, 1910, -1905)):
        t.add(Step(1010 + i * 40, (2,), d))
    t.add(Step(1060, (3,), 2200))  # iemand zet tussendoor de waterkoker aan
    t.add(Step(1200, (3,), -2200))
    s = t.status(1300)
    assert s["sure"] and s["best"]["phases"] == [2] and abs(s["best"]["watts"] - 1900) < 15 and not s["best"]["on"]

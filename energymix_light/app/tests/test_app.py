import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer
from conftest import IDS, House

from energymix_light.engine import Engine
from energymix_light.store import Store
from energymix_light.web import create_app


async def until(cond, timeout=10):
    end = time.time() + timeout
    while not cond():
        assert time.time() < end, "duurt te lang"
        await asyncio.sleep(0.02)


@pytest.fixture
def filled(fake_ha):
    now = time.time()
    h = House()
    for k in range(4):
        h.add((2,), 1950, now - 80000 + k * 15000, now - 76000 + k * 15000)
    h.add((1,), 1500, now - 3000, now + 1e6)
    for p, t, w in h.samples(now - 86400, now - 5):
        fake_ha.history[IDS[p]].append((t, w))
    return fake_ha, h


async def test_van_geschiedenis_tot_naam(filled, session, tmp_path):
    fake, _ = filled
    path = tmp_path / "t.db"
    eng = Engine(Store(path), session)
    task = asyncio.create_task(eng.run())
    await until(lambda: eng.buffer is None)
    async with TestClient(TestServer(create_app(eng))) as c:
        s = await (await c.get("/api/state")).json()
        assert [p["phase"] for p in s["phases"]] == [1, 2, 3] and s["sources"]["auto"]
        k = next(u for u in s["unknown"] if u["phases"] == [2])
        assert k["count"] == 4 and abs(k["watts"] - 1950) < 40
        assert next(u for u in s["unknown"] if u["phases"] == [1])["on"]
        s = await (await c.post("/api/device", json={"action": "name", "name": " Kachel <b> ", "phases": [2],
                                                     "watts": k["watts"]})).json()
        assert s["devices"][0]["name"] == "Kachel <b>" and s["devices"][0]["count"] == 4
        assert set(await (await c.get("/api/chart")).json()) == {"1", "2", "3"}
        assert len(await (await c.get("/api/candidates")).json()) == 3
        assert "<title>Grote verbruikers" in await (await c.get("/")).text()
        for bad in ({"action": "name", "name": "", "phases": [2], "watts": 1000},
                    {"action": "name", "name": "x", "phases": [9], "watts": 1000}, {"action": "?"}):
            assert (await c.post("/api/device", json=bad)).status == 400
        assert (await c.post("/api/device", data="x")).status == 415
        assert (await c.post("/api/settings", json={"sources": {"1": "sensor.bestaat_niet"}})).status == 400
    # Verbinding weg en terug: niets dubbel
    before = len(eng.store.steps(999)), len(eng.store.runs())
    await fake.sockets[0].close()
    await until(lambda: len(fake.sockets) == 2 and eng.buffer is None and not eng.learning)
    assert (len(eng.store.steps(999)), len(eng.store.runs())) == before
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    eng.store.close()
    # Herstart van de add-on: idem, en de naam staat er nog
    eng = Engine(Store(path), session)
    task = asyncio.create_task(eng.run())
    await until(lambda: eng.buffer is None)
    assert (len(eng.store.steps(999)), len(eng.store.runs())) == before
    assert eng.state()["devices"][0]["name"] == "Kachel <b>"
    assert any(u["on"] for u in eng.state()["unknown"])
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_inleren_live(filled, session, tmp_path):
    fake, h = filled
    eng = Engine(Store(tmp_path / "t.db"), session)
    task = asyncio.create_task(eng.run())
    await until(lambda: eng.buffer is None)
    t0 = time.time()
    async with TestClient(TestServer(create_app(eng))) as c:
        await c.post("/api/teach", json={"action": "start", "name": "Badkamer"})
        assert (await c.post("/api/teach", json={"action": "save"})).status == 400
        h.add((3,), 1200, t0 + 30, t0 + 90)
        h.add((3,), 1200, t0 + 150, t0 + 210)
        last = 0
        for p, t, w in h.samples(t0 + 1, t0 + 290):  # tijd loopt vooruit op de klok
            await fake.push(IDS[p], w, t)
            last = t
        await until(lambda: (eng.pipe.det[3].last_t or 0) >= last - 0.1)
        s = await (await c.get("/api/state")).json()
        assert s["teach"]["sure"] and s["teach"]["best"]["phases"] == [3]
        s = await (await c.post("/api/teach", json={"action": "save"})).json()
        assert s["teach"] is None and s["devices"][0]["name"] == "Badkamer" and s["devices"][0]["count"] == 2
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_alleen_via_ingress(tmp_path, monkeypatch):
    from energymix_light import web
    monkeypatch.setattr(web, "INGRESS", {"172.30.32.2"})
    async with TestClient(TestServer(create_app(Engine(Store(tmp_path / "t.db"))))) as c:
        assert (await c.get("/api/state")).status == 403

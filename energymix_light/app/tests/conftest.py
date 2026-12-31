import json
import random

import aiohttp
import pytest
from aiohttp import web

IDS = {p: f"sensor.dongle_power_delivered_l{p}" for p in (1, 2, 3)}


class House:
    """Nagebouwd huis: per fase vast verbruik, ruis en apparaten die aan en uit gaan (verzonnen waarden)."""

    def __init__(self, base=(400, 600, 300), noise=15, seed=1):
        self.base, self.noise, self.rnd = base, noise, random.Random(seed)
        self.on = []  # (fases, watt, t_aan, t_uit)

    def add(self, phases, watts, t_on, t_off):
        self.on.append((phases, watts, t_on, t_off))

    def power(self, p, t):
        w = self.base[p - 1] + self.rnd.uniform(-self.noise, self.noise)
        return round(w + sum(x[1] for x in self.on if p in x[0] and x[2] <= t < x[3]))

    def samples(self, t0, t1, every=10):
        t = t0
        while t < t1:
            for p in (1, 2, 3):
                yield p, t + p * 0.001, self.power(p, t)
            t += every


@pytest.fixture
def house():
    return House()


@pytest.fixture
async def fake_ha(monkeypatch):
    """Minimale Home Assistant: auth, states, geschiedenis en events."""

    class Fake:
        history = {e: [] for e in IDS.values()}
        sockets = []

        def state(self, e, v, t):
            from datetime import datetime, timezone
            return {"entity_id": e, "state": str(v), "last_updated": datetime.fromtimestamp(t, timezone.utc).isoformat(),
                    "attributes": {"device_class": "power", "unit_of_measurement": "W", "friendly_name": e}}

        async def push(self, e, v, t):
            for ws in self.sockets:
                await ws.send_json({"type": "event", "event": {"data": {"entity_id": e, "new_state": self.state(e, v, t)}}})

        async def handler(self, request):
            from datetime import datetime
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json({"type": "auth_required"})
            await ws.receive_json()
            await ws.send_json({"type": "auth_ok"})
            self.sockets.append(ws)
            async for raw in ws:
                m = json.loads(raw.data)
                res = None
                if m["type"] == "get_states":
                    res = [self.state(e, h[-1][1] if h else 0, h[-1][0] if h else 0) for e, h in self.history.items()]
                elif m["type"] == "get_config":
                    res = {"time_zone": "Europe/Amsterdam"}
                elif m["type"].startswith("history/"):
                    a, b = (datetime.fromisoformat(m[k]).timestamp() for k in ("start_time", "end_time"))
                    res = {e: [{"s": str(w), "lu": t} for t, w in h if a <= t < b] for e, h in self.history.items()}
                await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": res})
            return ws

    fake = Fake()
    fake.history = {e: [] for e in IDS.values()}
    fake.sockets = []
    app = web.Application()
    app.router.add_get("/api/websocket", fake.handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setenv("HA_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("HA_TOKEN", "x")
    yield fake
    await runner.cleanup()


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s

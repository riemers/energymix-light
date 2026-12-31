"""Dashboard en API, alleen bereikbaar via Home Assistant (Ingress)."""

from __future__ import annotations

import os
import time
from pathlib import Path

from aiohttp import web

from .engine import Engine
from .mapping import match_signature
from .teach import Teach

STATIC = Path(__file__).parent / "static"
INGRESS = {"172.30.32.2", "127.0.0.1", "::1"}


@web.middleware
async def only_ingress(request: web.Request, handler):
    if request.remote not in INGRESS and not os.environ.get("ALLOW_ALL"):
        raise web.HTTPForbidden(text="Alleen via Home Assistant")
    if request.method == "POST" and request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    resp = await handler(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def bad(msg: str) -> web.HTTPBadRequest:
    return web.HTTPBadRequest(text=msg)


def clean_name(body: dict, key: str = "name") -> str:
    name = body.get(key)
    if not isinstance(name, str) or not name.strip():
        raise bad("Geef een naam")
    return " ".join(name.split())[:60]


def pattern(body: dict) -> tuple[tuple[int, ...], float]:
    try:
        phases = tuple(sorted({int(p) for p in body["phases"]}))
        watts = float(body["watts"])
    except (KeyError, TypeError, ValueError):
        raise bad("Ongeldig patroon") from None
    if not phases or not set(phases) <= {1, 2, 3} or not 100 <= watts <= 50000:
        raise bad("Ongeldig patroon")
    return phases, watts


def create_app(engine: Engine) -> web.Application:
    store = engine.store

    async def body_of(request: web.Request) -> dict:
        try:
            b = await request.json()
        except ValueError:
            raise bad("Ongeldige JSON") from None
        if not isinstance(b, dict):
            raise bad("Ongeldige JSON")
        return b

    def reply() -> web.Response:
        engine.changed()
        return web.json_response(engine.state())

    def save_name(name: str, phases: tuple[int, ...], watts: float, ignored: bool = False) -> None:
        # Een oude naam of "negeren" op ditzelfde patroon maakt plaats
        old = match_signature(phases, watts, store.sigs())
        if old:
            store.delete_sigs([old.id])
        store.add_sig(name, phases, watts, ignored)

    async def index(_):
        return web.FileResponse(STATIC / "index.html")

    async def state(_):
        return web.json_response(engine.state())

    async def chart(_):
        since = int(time.time() // 60) - 1440
        out: dict[int, list] = {}
        for m, p, w in store.minutes(since):
            out.setdefault(p, []).append([m * 60, round(w)])
        return web.json_response(out)

    async def candidates(_):
        from .sources import candidates as c
        st = engine.ha.states if engine.ha else {}
        return web.json_response([{"id": e, "name": (st[e].get("attributes") or {}).get("friendly_name") or e,
                                   "state": st[e].get("state"),
                                   "unit": (st[e].get("attributes") or {}).get("unit_of_measurement")} for e in c(st)])

    async def device(request):
        b = await body_of(request)
        act = b.get("action")
        if act == "name":
            save_name(clean_name(b), *pattern(b))
        elif act == "ignore":
            save_name("", *pattern(b), ignored=True)
        elif act == "rename":
            store.rename(clean_name(b, "old"), clean_name(b))
        elif act == "delete":
            ids = b.get("ids")
            if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
                raise bad("Ongeldige ids")
            store.delete_sigs(ids)
        else:
            raise bad("Onbekende actie")
        return reply()

    async def teach(request):
        b = await body_of(request)
        act = b.get("action")
        if act == "start":
            engine.teach = Teach(clean_name(b), time.time())
        elif act == "cancel":
            engine.teach = None
        elif act == "save":
            best = engine.teach.best() if engine.teach else None
            if not best or best["flips"] < 2:
                raise bad("Nog niet vaak genoeg gezien")
            save_name(engine.teach.name, tuple(best["phases"]), best["watts"])
            engine.teach = None
        else:
            raise bad("Onbekende actie")
        return reply()

    async def settings(request):
        b = await body_of(request)
        if "min_w" in b:
            if not isinstance(b["min_w"], (int, float)) or not 300 <= b["min_w"] <= 5000:
                raise bad("Kies een grens tussen 300 en 5000 W")
            store.set("min_w", int(b["min_w"]))
            store.commit()
        if "sources" in b:
            src = b["sources"]
            if src is not None:
                known = engine.ha.states if engine.ha else {}
                if not isinstance(src, dict) or not set(src) <= {"1", "2", "3"}:
                    raise bad("Ongeldige fases")
                src = {p: e for p, e in src.items() if e}
                if not src or any(e not in known for e in src.values()):
                    raise bad("Onbekende sensor")
                if len(set(src.values())) != len(src):
                    raise bad("Kies voor elke fase een andere sensor")
            engine.set_sources(src)
        return reply()

    app = web.Application(middlewares=[only_ingress], client_max_size=64 * 1024)
    app.add_routes([web.get("/", index), web.get("/api/state", state), web.get("/api/chart", chart),
                    web.get("/api/candidates", candidates), web.post("/api/device", device),
                    web.post("/api/teach", teach), web.post("/api/settings", settings)])
    return app

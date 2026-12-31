"""Kleine Home Assistant websocket-client (afgeleid van die in Energymix)."""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
from pathlib import Path
from typing import Any, Callable

import aiohttp

log = logging.getLogger(__name__)
S6_ENV = Path("/run/s6/container_environment")  # s6-overlay haalt de environment weg bij het hoofdproces


def supervisor_token() -> str:
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    f = S6_ENV / "SUPERVISOR_TOKEN"
    return token or (f.read_text().strip() if f.exists() else "")


class HomeAssistant:
    def __init__(self, session: aiohttp.ClientSession, on_change: Callable[[str, dict | None], None]):
        self._session = session
        self._on_change = on_change
        # HA_URL + HA_TOKEN: alleen om buiten de add-on te ontwikkelen
        url = os.environ.get("HA_URL", "").rstrip("/")
        self.url = (url.replace("http", "ws", 1) + "/api/websocket") if url else "ws://supervisor/core/websocket"
        self.token = os.environ.get("HA_TOKEN", "") if url else supervisor_token()
        self.states: dict[str, dict[str, Any]] = {}
        self.connected = False
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}

    async def run(self, on_connect: Callable[[], Any]) -> None:
        backoff = 2
        while True:
            try:
                await self._session_once(on_connect)
                backoff = 2
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("Verbinding met Home Assistant weg (%s), opnieuw over %ss", e or type(e).__name__, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def _session_once(self, on_connect: Callable[[], Any]) -> None:
        async with self._session.ws_connect(self.url, heartbeat=30, max_msg_size=0) as ws:
            self._ws = ws
            msg = await ws.receive_json()
            if msg.get("type") == "auth_required":
                await ws.send_json({"type": "auth", "access_token": self.token})
                msg = await ws.receive_json()
            if msg.get("type") != "auth_ok":
                raise PermissionError(f"aanmelden mislukt: {msg.get('message')}")
            reader = asyncio.create_task(self._reader(ws))
            work = None
            try:
                await self.call({"type": "subscribe_events", "event_type": "state_changed"})
                self.states = {s["entity_id"]: s for s in await self.call({"type": "get_states"})}
                self.connected = True
                log.info("Verbonden met Home Assistant (%d entiteiten)", len(self.states))
                work = asyncio.create_task(on_connect())
                done, _ = await asyncio.wait({reader, work}, return_when=asyncio.FIRST_COMPLETED)
                if work in done:
                    work.result()  # fout doorgeven: dan opnieuw verbinden
                await reader
            finally:
                self.connected = False
                for task in (reader, work):
                    if task and not task.done():
                        task.cancel()
                for f in self._pending.values():
                    if not f.done():
                        f.set_exception(ConnectionError("verbinding verbroken"))
                self._pending.clear()
                self._ws = None

    async def _reader(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        async for raw in ws:
            if raw.type != aiohttp.WSMsgType.TEXT:
                break
            msg = raw.json()
            if msg.get("type") == "result":
                fut = self._pending.pop(msg.get("id"), None)
                if fut and not fut.done():
                    if msg.get("success"):
                        fut.set_result(msg.get("result"))
                    else:
                        fut.set_exception(RuntimeError(str(msg.get("error"))))
            elif msg.get("type") == "event":
                data = msg["event"].get("data", {})
                eid, new = data.get("entity_id"), data.get("new_state")
                if not eid:
                    continue
                if new is None:
                    self.states.pop(eid, None)
                else:
                    self.states[eid] = new
                try:
                    self._on_change(eid, new)
                except Exception:  # noqa: BLE001
                    log.exception("Fout bij verwerken van %s", eid)

    async def call(self, payload: dict, timeout: float = 30) -> Any:
        if not self._ws:
            raise ConnectionError("niet verbonden met Home Assistant")
        i = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[i] = fut
        try:
            await self._ws.send_json({"id": i, **payload})
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(i, None)

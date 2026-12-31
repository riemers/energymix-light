from __future__ import annotations

import asyncio
import logging
import os
import signal

import aiohttp
from aiohttp import web

from .engine import Engine
from .store import Store
from .web import create_app


async def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    store = Store(os.environ.get("DB_PATH", "/data/energymix_light.db"))
    async with aiohttp.ClientSession() as session:
        engine = Engine(store, session)
        runner = web.AppRunner(create_app(engine))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 8099))).start()
        task = asyncio.current_task()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        try:
            await engine.run()
        except asyncio.CancelledError:
            pass
        finally:
            await runner.cleanup()
            store.close()


if __name__ == "__main__":
    asyncio.run(main())

from __future__ import annotations

import asyncio
import signal

from vbinge.db.session import get_engine, get_sessionmaker
from vbinge.jobs.scheduler import run_scheduler
from vbinge.logging import configure_logging
from vbinge.settings import get_config, get_env


async def _run() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await run_scheduler(get_engine(), get_sessionmaker(), stop)


def main() -> None:
    configure_logging(get_env().log_level)
    get_config()
    asyncio.run(_run())


if __name__ == "__main__":
    main()

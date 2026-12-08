from __future__ import annotations

import asyncio
import logging
import signal

from vbinge.adapters.tmdb import TmdbAdapter
from vbinge.db.session import get_sessionmaker
from vbinge.jobs.handlers import JobContext
from vbinge.jobs.worker import run_worker
from vbinge.logging import configure_logging
from vbinge.settings import get_config, get_env


async def _run() -> None:
    env = get_env()
    if not env.tmdb_api_read_token:
        raise SystemExit("TMDB_API_READ_TOKEN is not set in .env")
    tmdb = TmdbAdapter(env.tmdb_api_read_token)  # SourceDisabled until the source register is confirmed
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    logging.getLogger(__name__).info("worker started")
    try:
        await run_worker(JobContext(get_sessionmaker(), tmdb), stop)
    finally:
        await tmdb.aclose()


def main() -> None:
    configure_logging(get_env().log_level)
    get_config()  # fail fast on invalid config
    asyncio.run(_run())


if __name__ == "__main__":
    main()

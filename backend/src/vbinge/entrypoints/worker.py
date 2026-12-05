from __future__ import annotations

import logging

from vbinge.logging import configure_logging
from vbinge.settings import get_config, get_env


def main() -> None:
    configure_logging(get_env().log_level)
    get_config()  # fail fast on invalid config
    logging.getLogger(__name__).info("worker placeholder: job consumer arrives in M3")


if __name__ == "__main__":
    main()

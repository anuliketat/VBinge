from __future__ import annotations

import uvicorn

from vbinge.logging import configure_logging
from vbinge.settings import get_env


def main() -> None:
    configure_logging(get_env().log_level)
    uvicorn.run(
        "vbinge.api.app:create_app", factory=True, host="127.0.0.1", port=8000, reload=False
    )


if __name__ == "__main__":
    main()

from __future__ import annotations

import sys

from vbinge.settings import load_config


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["check-config"]:
        load_config()
        print("config OK")
        return 0
    print("usage: vbinge-cli check-config", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Watchmode availability adapter: interface + stub. Disabled by default (source register)."""

from __future__ import annotations

from vbinge.adapters.gate import require_enabled
from vbinge.settings import SourceEntry


class WatchmodeAdapter:
    SOURCE_KEY = "watchmode"

    def __init__(self, *, entry: SourceEntry | None = None) -> None:
        require_enabled(self.SOURCE_KEY, entry)

    async def title_sources(self, watchmode_id: int, region: str = "IN") -> list[dict[str, object]]:
        raise NotImplementedError(
            "Watchmode adapter is a stub; TMDB watch providers is the availability source"
        )

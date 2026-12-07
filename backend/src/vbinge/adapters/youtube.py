"""YouTube Data API adapter: public metadata for trailer video IDs only (1 quota unit per 50 IDs)."""

from __future__ import annotations

from collections.abc import Sequence

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vbinge.adapters.errors import SchemaDrift
from vbinge.adapters.gate import require_enabled
from vbinge.adapters.http import SourceClient
from vbinge.settings import SourceEntry

BATCH = 50


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Snippet(_M):
    title: str
    channelTitle: str | None = None  # noqa: N815
    publishedAt: str | None = None  # noqa: N815


class Stats(_M):
    viewCount: int | None = None  # noqa: N815
    likeCount: int | None = None  # noqa: N815
    commentCount: int | None = None  # noqa: N815


class VideoMeta(_M):
    id: str
    snippet: Snippet
    statistics: Stats = Field(default_factory=Stats)


class VideoList(_M):
    items: list[VideoMeta] = Field(default_factory=list)


class YouTubeAdapter:
    SOURCE_KEY = "youtube"

    def __init__(
        self,
        api_key: str,
        *,
        entry: SourceEntry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        require_enabled(self.SOURCE_KEY, entry)
        self._key = api_key
        self.client = SourceClient(
            self.SOURCE_KEY,
            "https://www.googleapis.com/youtube/v3",
            rate_per_s=5,
            burst=5,
            transport=transport,
        )

    async def videos(self, video_ids: Sequence[str]) -> list[VideoMeta]:
        out: list[VideoMeta] = []
        ids = list(dict.fromkeys(video_ids))
        for i in range(0, len(ids), BATCH):
            raw = await self.client.get_json(
                "/videos",
                {"part": "snippet,statistics", "id": ",".join(ids[i : i + BATCH]), "key": self._key},
            )
            try:
                out.extend(VideoList.model_validate(raw).items)
            except ValidationError as exc:
                raise SchemaDrift(
                    "YouTube videos payload failed validation", source=self.SOURCE_KEY, payload=raw
                ) from exc
        return out

    async def aclose(self) -> None:
        await self.client.aclose()

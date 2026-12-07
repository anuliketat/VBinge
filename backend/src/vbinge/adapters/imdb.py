"""IMDb non-commercial datasets adapter (personal use only): stream title.ratings.tsv.gz and keep only
rows for IMDb IDs we already hold. The full dataset is never persisted."""

from __future__ import annotations

import zlib
from collections.abc import AsyncIterator, Iterable

import httpx
from pydantic import BaseModel

from vbinge.adapters.gate import require_enabled
from vbinge.settings import SourceEntry

RATINGS_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"


class ImdbRating(BaseModel):
    imdb_id: str
    average_rating: float
    num_votes: int


async def _lines(chunks: AsyncIterator[bytes]) -> AsyncIterator[str]:
    d = zlib.decompressobj(zlib.MAX_WBITS | 16)
    tail = ""
    async for chunk in chunks:
        tail += d.decompress(chunk).decode("utf-8", errors="replace")
        *done, tail = tail.split("\n")
        for line in done:
            yield line
    tail += d.flush().decode("utf-8", errors="replace")
    if tail:
        yield tail


async def filter_ratings(chunks: AsyncIterator[bytes], wanted: Iterable[str]) -> dict[str, ImdbRating]:
    keep = set(wanted)
    out: dict[str, ImdbRating] = {}
    header = True
    async for line in _lines(chunks):
        if header:
            header = False
            if not line.startswith("tconst\taverageRating\tnumVotes"):
                raise ValueError("unexpected IMDb ratings header")
            continue
        tconst, _, rest = line.partition("\t")
        if tconst in keep:
            rating, _, votes = rest.partition("\t")
            out[tconst] = ImdbRating(imdb_id=tconst, average_rating=float(rating), num_votes=int(votes))
            if len(out) == len(keep):
                break
    return out


class ImdbDatasetsAdapter:
    SOURCE_KEY = "imdb_datasets"

    def __init__(
        self,
        *,
        entry: SourceEntry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        url: str = RATINGS_URL,
    ) -> None:
        require_enabled(self.SOURCE_KEY, entry)
        self.url, self.transport = url, transport

    async def ratings_for(self, imdb_ids: Iterable[str]) -> dict[str, ImdbRating]:
        async with httpx.AsyncClient(transport=self.transport, timeout=120) as c:
            async with c.stream("GET", self.url) as resp:
                resp.raise_for_status()
                return await filter_ratings(resp.aiter_raw(), imdb_ids)

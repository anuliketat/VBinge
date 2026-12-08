"""TMDB adapter (API v3). Availability data comes from TMDB watch providers (JustWatch data)."""

from __future__ import annotations

from typing import Any, Literal, TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vbinge.adapters.errors import SchemaDrift
from vbinge.adapters.gate import require_enabled
from vbinge.adapters.http import SourceClient
from vbinge.adapters.payloads import PayloadStore
from vbinge.settings import SourceEntry

MediaType = Literal["movie", "tv"]
TMDB_ATTRIBUTION = (
    "This product uses the TMDB API but is not endorsed or certified by TMDB. "
    "Streaming availability data powered by JustWatch."
)
T = TypeVar("T", bound=BaseModel)


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")  # unknown fields tolerated; required ones enforced


class WatchProviderInfo(_M):
    provider_id: int
    provider_name: str
    display_priorities: dict[str, int] = Field(default_factory=dict)


class WatchProviderList(_M):
    results: list[WatchProviderInfo]


class ProviderEntry(_M):
    provider_id: int
    provider_name: str
    display_priority: int | None = None


class RegionProviders(_M):
    link: str | None = None
    flatrate: list[ProviderEntry] = Field(default_factory=list)
    free: list[ProviderEntry] = Field(default_factory=list)
    ads: list[ProviderEntry] = Field(default_factory=list)
    rent: list[ProviderEntry] = Field(default_factory=list)
    buy: list[ProviderEntry] = Field(default_factory=list)


class TitleWatchProviders(_M):
    id: int | None = None
    results: dict[str, RegionProviders] = Field(default_factory=dict)


class DiscoverItem(_M):
    id: int


class Page(_M):
    page: int
    total_pages: int
    total_results: int | None = None
    results: list[DiscoverItem]


class ExternalIds(_M):
    imdb_id: str | None = None
    wikidata_id: str | None = None


class Keyword(_M):
    id: int
    name: str


class Keywords(_M):
    keywords: list[Keyword] = Field(default_factory=list)  # movie
    results: list[Keyword] = Field(default_factory=list)  # tv

    @property
    def names(self) -> list[str]:
        return [k.name for k in (self.keywords or self.results)]


class Video(_M):
    key: str
    site: str
    type: str | None = None
    official: bool | None = None


class Videos(_M):
    results: list[Video] = Field(default_factory=list)


class Review(_M):
    id: str
    author: str | None = None
    content: str
    created_at: str | None = None


class Reviews(_M):
    results: list[Review] = Field(default_factory=list)


class CrewMember(_M):
    id: int
    name: str
    job: str | None = None


class Credits(_M):
    crew: list[CrewMember] = Field(default_factory=list)


class TitleDetails(_M):
    id: int
    title: str | None = None  # movie
    name: str | None = None  # tv
    original_language: str
    original_title: str | None = None
    original_name: str | None = None
    overview: str = ""
    poster_path: str | None = None
    status: str | None = None
    runtime: int | None = None
    origin_country: list[str] = Field(default_factory=list)
    release_date: str | None = None
    first_air_date: str | None = None
    vote_average: float = 0.0
    vote_count: int = 0
    popularity: float = 0.0
    external_ids: ExternalIds = Field(default_factory=ExternalIds)
    keywords: Keywords = Field(default_factory=Keywords)
    videos: Videos = Field(default_factory=Videos)
    reviews: Reviews = Field(default_factory=Reviews)
    credits: Credits = Field(default_factory=Credits)
    watch_providers: TitleWatchProviders = Field(
        default_factory=TitleWatchProviders, validation_alias="watch/providers"
    )

    @property
    def display_title(self) -> str:
        return self.title or self.name or ""

    @property
    def has_watch_providers(self) -> bool:
        """False when the response omitted watch/providers entirely (partial response)."""
        return "watch_providers" in self.model_fields_set

    @property
    def year(self) -> int | None:
        raw = self.release_date or self.first_air_date
        return int(raw[:4]) if raw and raw[:4].isdigit() else None

    @property
    def directors(self) -> list[str]:
        return [c.name for c in self.credits.crew if c.job == "Director"]


class ChangesPage(_M):
    page: int
    total_pages: int
    results: list[DiscoverItem]


class TmdbAdapter:
    SOURCE_KEY = "tmdb"

    def __init__(
        self,
        read_token: str,
        *,
        entry: SourceEntry | None = None,
        payloads: PayloadStore | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: SourceClient | None = None,
    ) -> None:
        require_enabled(self.SOURCE_KEY, entry)
        self.payloads = payloads
        self.client = client or SourceClient(
            self.SOURCE_KEY,
            "https://api.themoviedb.org/3",
            headers={"Authorization": f"Bearer {read_token}", "Accept": "application/json"},
            rate_per_s=20,
            burst=20,
            transport=transport,
        )

    async def _fetch(self, model: type[T], path: str, params: dict[str, Any] | None = None) -> T:
        raw = await self.client.get_json(path, params)
        try:
            return model.model_validate(raw)
        except ValidationError as exc:
            if self.payloads:
                await self.payloads.save(self.SOURCE_KEY, raw, quarantine=True)
            raise SchemaDrift(f"TMDB {path} payload failed validation", source="tmdb", payload=raw) from exc

    async def provider_list(self, media: MediaType, region: str = "IN") -> list[WatchProviderInfo]:
        """All providers, filtered to those listing `region`. TMDB's own watch_region filter returns an
        empty list for movies, so we filter on display_priorities ourselves."""
        data = await self._fetch(WatchProviderList, f"/watch/providers/{media}")
        return [p for p in data.results if region in p.display_priorities]

    async def regions(self) -> list[str]:
        raw = await self.client.get_json("/watch/providers/regions")
        return [r["iso_3166_1"] for r in raw["results"]]

    async def discover(
        self,
        media: MediaType,
        *,
        provider_ids: list[int],
        region: str = "IN",
        monetization: str = "flatrate",
        page: int = 1,
    ) -> Page:
        return await self._fetch(
            Page,
            f"/discover/{media}",
            {
                "watch_region": region,
                "with_watch_providers": "|".join(str(i) for i in provider_ids),
                "with_watch_monetization_types": monetization,
                "sort_by": "popularity.desc",
                "page": page,
            },
        )

    async def details(self, media: MediaType, tmdb_id: int) -> TitleDetails:
        rel = "release_dates" if media == "movie" else "content_ratings"
        append = f"external_ids,keywords,credits,videos,{rel},reviews,watch/providers"
        return await self._fetch(TitleDetails, f"/{media}/{tmdb_id}", {"append_to_response": append})

    async def title_providers(self, media: MediaType, tmdb_id: int) -> TitleWatchProviders:
        return await self._fetch(TitleWatchProviders, f"/{media}/{tmdb_id}/watch/providers")

    async def trending(
        self, media: MediaType, window: Literal["day", "week"] = "week", page: int = 1
    ) -> Page:
        return await self._fetch(Page, f"/trending/{media}/{window}", {"page": page})

    async def changes(
        self, media: MediaType, *, start_date: str, end_date: str, page: int = 1
    ) -> ChangesPage:
        return await self._fetch(
            ChangesPage,
            f"/{media}/changes",
            {"start_date": start_date, "end_date": end_date, "page": page},
        )

    async def search(self, media: MediaType, query: str, year: int | None = None) -> Page:
        params: dict[str, Any] = {"query": query}
        if year:
            params["year" if media == "movie" else "first_air_date_year"] = year
        return await self._fetch(Page, f"/search/{media}", params)

    async def aclose(self) -> None:
        await self.client.aclose()

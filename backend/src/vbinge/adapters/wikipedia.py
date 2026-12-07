"""Wikipedia adapter: plot section (MediaWiki Action API, CC BY-SA) and daily pageviews."""

from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from vbinge.adapters.errors import NotFound, SchemaDrift
from vbinge.adapters.gate import require_enabled
from vbinge.adapters.http import SourceClient
from vbinge.adapters.wikidata import user_agent
from vbinge.settings import SourceEntry

PLOT_HEADINGS = ("plot", "synopsis", "premise", "plot summary", "story")
LICENSE = "CC BY-SA 4.0"


class PlotExtract(BaseModel):
    title: str
    revision_id: int
    url: str
    license: str = LICENSE
    heading: str
    paragraphs: list[str]


class _ParagraphParser(HTMLParser):
    SKIP = {"sup", "style", "script", "table", "figure"}

    def __init__(self) -> None:
        super().__init__()
        self.paragraphs: list[str] = []
        self._buf: list[str] | None = None
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag == "p" and self._skip == 0:
            self._buf = []
        elif tag in self.SKIP:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "p" and self._buf is not None:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if text:
                self.paragraphs.append(text)
            self._buf = None

    def handle_data(self, data: str) -> None:
        if self._buf is not None and self._skip == 0:
            self._buf.append(data)


def html_to_paragraphs(html: str) -> list[str]:
    p = _ParagraphParser()
    p.feed(html)
    return p.paragraphs


def find_plot_section(sections: list[dict[str, Any]]) -> dict[str, Any] | None:
    for s in sections:
        if str(s.get("line", "")).strip().casefold() in PLOT_HEADINGS and s.get("toclevel", 1) <= 2:
            return s
    return None


class WikipediaAdapter:
    SOURCE_KEY = "wikipedia"

    def __init__(
        self,
        contact: str,
        *,
        entry: SourceEntry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        require_enabled(self.SOURCE_KEY, entry)
        headers = {"User-Agent": user_agent(contact), "Accept": "application/json"}
        self.api = SourceClient(
            self.SOURCE_KEY,
            "https://en.wikipedia.org",
            headers=headers,
            rate_per_s=5,
            burst=5,
            transport=transport,
        )
        self.metrics = SourceClient(
            self.SOURCE_KEY,
            "https://wikimedia.org",
            headers=headers,
            rate_per_s=5,
            burst=5,
            transport=transport,
        )

    async def plot(self, title: str) -> PlotExtract:
        base = {"action": "parse", "page": title, "redirects": 1, "format": "json", "formatversion": 2}
        idx = await self.api.get_json("/w/api.php", {**base, "prop": "sections|revid"})
        try:
            parse = idx["parse"]
            revid, canonical = int(parse["revid"]), str(parse["title"])
            section = find_plot_section(parse["sections"])
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(idx, dict) and "error" in idx:
                raise NotFound(f"no Wikipedia page '{title}'", source=self.SOURCE_KEY) from exc
            raise SchemaDrift("Wikipedia parse shape changed", source=self.SOURCE_KEY, payload=idx) from exc
        if section is None:
            raise NotFound(f"no plot section on '{canonical}'", source=self.SOURCE_KEY)
        body = await self.api.get_json(
            "/w/api.php", {**base, "prop": "text", "section": section["index"], "disablelimitreport": 1}
        )
        try:
            html = body["parse"]["text"]
        except (KeyError, TypeError) as exc:
            raise SchemaDrift(
                "Wikipedia section shape changed", source=self.SOURCE_KEY, payload=body
            ) from exc
        return PlotExtract(
            title=canonical,
            revision_id=revid,
            url=f"https://en.wikipedia.org/wiki/{quote(canonical.replace(' ', '_'))}?oldid={revid}",
            heading=str(section["line"]),
            paragraphs=html_to_paragraphs(html),
        )

    async def pageviews(self, title: str, start: date, end: date) -> dict[str, int]:
        art = quote(title.replace(" ", "_"), safe="")
        path = (
            "/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
            f"{art}/daily/{start:%Y%m%d}/{end:%Y%m%d}"
        )
        doc = await self.metrics.get_json(path)
        try:
            return {i["timestamp"][:8]: int(i["views"]) for i in doc["items"]}
        except (KeyError, TypeError, ValueError) as exc:
            raise SchemaDrift("pageviews shape changed", source=self.SOURCE_KEY, payload=doc) from exc

    async def aclose(self) -> None:
        await self.api.aclose()
        await self.metrics.aclose()

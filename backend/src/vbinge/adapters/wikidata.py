"""Wikidata adapter (CC0): enwiki sitelink, awards, nominations, director, series, based-on."""

from __future__ import annotations

import re
from typing import Any

import httpx
from pydantic import BaseModel

from vbinge.adapters.errors import SchemaDrift
from vbinge.adapters.gate import require_enabled
from vbinge.adapters.http import SourceClient
from vbinge.settings import SourceEntry

QID = re.compile(r"^Q[1-9]\d*$")
PROPS = {
    "awards": "P166",
    "nominations": "P1411",
    "directors": "P57",
    "series": "P179",
    "based_on": "P144",
}


class WikidataFacts(BaseModel):
    qid: str
    enwiki_title: str | None = None
    awards: list[str] = []
    nominations: list[str] = []
    directors: list[str] = []
    series: list[str] = []
    based_on: list[str] = []


def user_agent(contact: str) -> str:
    return f"VBinge/0.1 (personal non-commercial; {contact})"


def parse_entity(qid: str, doc: dict[str, Any]) -> WikidataFacts:
    try:
        ent = doc["entities"][qid]
        claims = ent.get("claims", {})
        sitelinks = ent.get("sitelinks", {})
    except (KeyError, TypeError) as exc:
        raise SchemaDrift("Wikidata entity shape changed", source="wikidata", payload=doc) from exc
    facts: dict[str, Any] = {"qid": qid, "enwiki_title": (sitelinks.get("enwiki") or {}).get("title")}
    for field, prop in PROPS.items():
        ids = []
        for c in claims.get(prop, []):
            value = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(value, dict) and isinstance(value.get("id"), str):
                ids.append(value["id"])
        facts[field] = ids
    return WikidataFacts(**facts)


class WikidataAdapter:
    SOURCE_KEY = "wikidata"

    def __init__(
        self,
        contact: str,
        *,
        entry: SourceEntry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        require_enabled(self.SOURCE_KEY, entry)
        self.client = SourceClient(
            self.SOURCE_KEY,
            "https://www.wikidata.org",
            headers={"User-Agent": user_agent(contact), "Accept": "application/json"},
            rate_per_s=1,
            burst=3,
            transport=transport,
        )

    async def entity(self, qid: str) -> WikidataFacts:
        if not QID.match(qid):
            raise ValueError(f"invalid QID: {qid!r}")
        doc = await self.client.get_json(f"/wiki/Special:EntityData/{qid}.json")
        return parse_entity(qid, doc)

    async def aclose(self) -> None:
        await self.client.aclose()

"""Which Wikidata item, Wikipedia page and photo belong to each NBA player id.

Wikidata stores the NBA.com player id itself (property P3647), so no name is
ever matched. Birth dates come along to prove the link: they are compared with
the league's own rosters.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from typing import TYPE_CHECKING
from urllib.parse import unquote

from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

URL = "https://query.wikidata.org/sparql"
QUERY = """
SELECT ?item ?itemLabel ?nba ?page ?image ?born WHERE {
  ?item wdt:P3647 ?nba .
  OPTIONAL { ?page schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
  OPTIONAL { ?item wdt:P18 ?image . }
  OPTIONAL { ?item p:P569 ?birth . ?birth a wikibase:BestRank ;
             psv:P569 [ wikibase:timeValue ?born ; wikibase:timePrecision 11 ] . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul" . }
}
"""
SYSTEMS = {"item": "wikidata", "itemLabel": "label", "page": "enwiki", "image": "commons_image", "born": "birth_date"}


def last_part(url: str) -> str:
    return unquote(url.rsplit("/", 1)[-1]).replace("_", " ")


def parse(job: Job) -> dict[str, list[Row]]:
    reply = json.loads(job.fetch("players.json", URL, {"query": QUERY, "format": "json"}, max_age_h=24 * 7))
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for r in reply["results"]["bindings"]:
        for field, system in SYSTEMS.items():
            if field in r:
                value = r[field]["value"]
                if field == "born":
                    value = value[:10]
                elif field != "itemLabel":
                    value = last_part(value)
                found[r["nba"]["value"]][system].add(value)
    rows, looked_up = [], job.fetched_on("players.json")
    for nba_id, systems in found.items():
        if len(systems["birth_date"]) > 1:
            job.skip("birth date: Wikidata gives more than one")
            systems["birth_date"].clear()
        if not nba_id.isdigit():
            job.skip("NBA id is not a number")
        elif len(systems["wikidata"]) > 1:
            job.skip("two Wikidata items claim one NBA id")
        else:
            rows += [
                {"player_id": int(nba_id), "system": system, "external_id": value, "known_at": looked_up}
                for system, values in systems.items()
                for value in values
            ]
    return {"entity_links": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    born = {}
    pages = set()
    for r in tables["entity_links"]:
        if r["system"] == "birth_date":
            born[r["player_id"]] = r["external_id"]
        elif r["system"] == "enwiki":
            pages.add(r["player_id"])
    roster = {r["player_id"]: r["birth_date"] for r in job.rows("roster_spots", "*") if r["birth_date"]}
    both = [p for p in roster if p in born]
    played = {p["player_id"] for p in job.rows("player_games", "*")}
    return [
        share_check("birth dates match the league's rosters", sum(roster[p] == born[p] for p in both), len(both), 0.97),
        share_check("players in our games have a Wikipedia page", len(played & pages), len(played), 0.85),
    ]


SOURCE = Source(
    "wikidata_players",
    "Player identity links",
    ("entity_links",),
    parse,
    checks,
    needs=("roster_spots", "player_games"),
    batch_pattern="all",
)

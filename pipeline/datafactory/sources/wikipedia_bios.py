"""Each player's Wikipedia article as it read the day before the season began.

Today's page would leak the future: it lists awards the player had not yet won.
So this asks Wikipedia for the last revision before 1 October of the season.
A batch is one team in one season, such as 2025-26.OKC.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING
from urllib.parse import quote

from ingest import FetchError

from datafactory.source import Check, Job, Source, share_check
from datafactory.wikitext import plain

if TYPE_CHECKING:
    from datafactory.contracts import Row

URL = "https://en.wikipedia.org/w/api.php"


def season_and_team(batch: str) -> tuple[str, str]:
    season, _, team = batch.partition(".")
    return season, team


def played_for(job: Job) -> dict[int, str]:
    """Player id to name, for everyone who played for the batch's team that season."""
    season, team = season_and_team(job.batch)
    ids = {t["team_id"] for t in job.rows("team_seasons", season) if t["abbreviation"] == team}
    if not ids:
        raise FetchError(f"no team {team} in {season}")
    return {r["player_id"]: r["name"] for r in job.rows("player_games", season) if r["team_id"] in ids}


def parse(job: Job) -> dict[str, list[Row]]:
    season, _ = season_and_team(job.batch)
    as_of = dt.date(int(season[:4]), 9, 30)
    if as_of >= dt.date.today():
        raise FetchError(f"{season} has not started, so its texts do not exist yet")
    pages = {r["player_id"]: r["external_id"] for r in job.rows("entity_links", "all") if r["system"] == "enwiki"}
    rows = []
    for player_id in played_for(job):
        if player_id not in pages:
            job.skip("no Wikipedia page")
            continue
        reply = json.loads(
            job.fetch(
                f"{player_id}.json",
                URL,
                {
                    "action": "query",
                    "format": "json",
                    "formatversion": 2,
                    "maxlag": 5,
                    "prop": "revisions",
                    "titles": pages[player_id],
                    "rvprop": "ids|timestamp|content",
                    "rvslots": "main",
                    "rvlimit": 1,
                    "rvdir": "older",
                    "rvstart": f"{as_of}T23:59:59Z",
                    "meta": "siteinfo",
                    "siprop": "rightsinfo",
                },
            )
        )
        if "error" in reply:
            raise FetchError(f"Wikipedia: {reply['error'].get('code')}")
        page = reply["query"]["pages"][0]
        if not page.get("revisions"):
            job.skip("page did not exist yet")
            continue
        revision = page["revisions"][0]
        source = revision["slots"]["main"]["content"]
        if source.lstrip().upper().startswith("#REDIRECT"):
            job.skip("page was only a redirect then")
            continue
        text = plain(source)
        rows.append(
            {
                "doc_id": f"enwiki:{revision['revid']}:{season}",
                "player_id": player_id,
                "season": season,
                "kind": "biography",
                "title": page["title"],
                "text": text,
                "chars": len(text),
                "url": f"https://en.wikipedia.org/w/index.php?title={quote(page['title'])}&oldid={revision['revid']}",
                "licence": reply["query"]["rightsinfo"]["text"],
                "written_at": revision["timestamp"][:10],
                "known_at": as_of.isoformat(),
            }
        )
    return {"documents": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    docs, names = tables["documents"], played_for(job)
    surname = sum(names[d["player_id"]].replace(".", "").split()[1].lower() in d["text"].lower() for d in docs)
    sport = sum("basketball" in d["text"].lower() for d in docs)
    markup = sum(not any(m in d["text"] for m in ("{{", "}}", "[[", "]]", "<ref")) for d in docs)
    early = sum(d["written_at"] <= d["known_at"] for d in docs)
    return [
        share_check("nothing written after the cut-off date", early, len(docs), 1.0),
        share_check("text names the player", surname, len(docs), 0.9),
        share_check("text is about a basketball player", sport, len(docs), 0.98),
        share_check("no markup left", markup, len(docs), 0.98),
        share_check("players have a text", len(docs), len(names), 0.6),
    ]


SOURCE = Source(
    "wikipedia_bios",
    "Wikipedia biographies as of season start",
    ("documents",),
    parse,
    checks,
    needs=("team_seasons", "player_games", "entity_links"),
    batch_pattern=r"\d{4}-\d{2}\.[A-Z]{3}",
)

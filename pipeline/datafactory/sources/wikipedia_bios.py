"""Each player's Wikipedia article as it read the day before the season began.

A batch is one team in one season, such as 2025-26.OKC. A player who changed
teams belongs to the first one, so nobody's text is collected twice. The list
of players comes from who went on to play that season, so having a text here is
itself knowledge of the future: use what a text says, never whether there is one.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ingest import FetchError

from datafactory.source import Check, Job, Source, share_check
from datafactory.wikipedia import page_before, text_checks

if TYPE_CHECKING:
    from datafactory.contracts import Row

SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def surname(name: str) -> str:
    """The last word that is not a suffix. Some players, such as Nene, have one name."""
    words = name.lower().replace(".", "").split()
    return next((w for w in reversed(words) if w not in SUFFIXES), name.lower())


def first_played_for(job: Job) -> dict[int, str]:
    """Player id to name, for everyone whose first game that season was for the batch's team."""
    season, _, team = job.batch.partition(".")
    ids = {t["team_id"] for t in job.rows("team_seasons", season) if t["abbreviation"] == team}
    if not ids:
        raise FetchError(f"no team {team} in {season}")
    first: dict[int, Row] = {}
    for r in sorted(job.rows("player_games", season), key=lambda r: (r["game_date"], r["game_id"])):
        first.setdefault(r["player_id"], r)
    return {p: r["name"] for p, r in first.items() if r["team_id"] in ids}


def parse(job: Job) -> dict[str, list[Row]]:
    season = job.batch.partition(".")[0]
    pages = {r["player_id"]: r["external_id"] for r in job.rows("entity_links", "all") if r["system"] == "enwiki"}
    rows = []
    for player_id in first_played_for(job):
        if player_id not in pages:
            job.skip("no Wikipedia page")
        elif page := page_before(job, f"{player_id}.json", pages[player_id], season):
            rows.append({**page, "player_id": player_id, "kind": "biography"})
    return {"documents": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    docs, names = tables["documents"], first_played_for(job)
    named = sum(surname(names[d["player_id"]]) in d["text"].lower() for d in docs)
    return [
        *text_checks(docs),
        share_check("text names the player", named, len(docs), 0.9),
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
    first_season="2002-03",
)

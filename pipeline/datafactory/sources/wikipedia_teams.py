"""Each team's Wikipedia article as it read the day before the season began."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from datafactory.source import Check, Job, Source, share_check
from datafactory.wikipedia import page_before, text_checks

if TYPE_CHECKING:
    from datafactory.contracts import Row


def parse(job: Job) -> dict[str, list[Row]]:
    rows = []
    for team in job.rows("team_seasons"):
        page = page_before(job, f"{team['team_id']}.json", team["name"], job.batch, redirects=1)
        if page:
            rows.append({**page, "team_id": team["team_id"], "kind": "team"})
    return {"documents": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    docs, names = tables["documents"], {t["team_id"]: t["name"] for t in job.rows("team_seasons")}
    named = sum(names[d["team_id"]].split()[-1].lower() in d["text"].lower() for d in docs)
    return [
        *text_checks(docs),
        share_check("text names the team", named, len(docs), 1.0),
        share_check("teams have a text", len(docs), len(names), 0.95),
    ]


SOURCE = Source(
    "wikipedia_teams",
    "Wikipedia team articles as of season start",
    ("documents",),
    parse,
    checks,
    needs=("team_seasons",),
    first_season="2002-03",
)

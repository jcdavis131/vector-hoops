"""Who was on each team's roster, with height, weight and birth date."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import TYPE_CHECKING

from datafactory.releases import number, season_csv
from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

COLUMNS = (
    "team_id",
    "player",
    "player_id",
    "position",
    "height",
    "weight",
    "birth_date",
    "exp",
    "school",
    "how_acquired",
)


def inches(text: str) -> int | None:
    """ "6-4" is 76."""
    feet, _, rest = text.partition("-")
    return int(feet) * 12 + int(rest) if feet and rest else None


def birth_date(text: str) -> str | None:
    """ "JUN 30, 2003" is 2003-06-30."""
    return dt.datetime.strptime(text, "%b %d, %Y").date().isoformat() if text else None


def parse(job: Job) -> dict[str, list[Row]]:
    # The feed gives the roster as the season closed, so that is when it was known.
    season_end = max(g["game_date"] for g in job.rows("games"))
    rows = []
    for r in season_csv(job, "nba_stats_rosters", "rosters_{year}.csv", COLUMNS):
        rows.append(
            {
                "player_id": int(r["player_id"]),
                "team_id": int(r["team_id"]),
                "season": job.batch,
                "name": r["player"],
                "position": r["position"] or None,
                "height_in": inches(r["height"]),
                "weight_lb": number(r["weight"]),
                "birth_date": birth_date(r["birth_date"]),
                "years_in_nba": 0 if r["exp"] == "R" else number(r["exp"]),
                "school": r["school"] or None,
                "how_acquired": r["how_acquired"] or None,
                "known_at": season_end,
            }
        )
    return {"roster_spots": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    rows = tables["roster_spots"]
    teams = {t["team_id"]: t["name"] for t in job.rows("team_seasons")}
    missing = sorted(set(teams) - {r["team_id"] for r in rows})
    absent = f"; missing: {', '.join(teams[t] for t in missing)}" if missing else ""
    year = int(job.batch[:4])
    adult = sum(18 <= year + 1 - int(r["birth_date"][:4]) <= 48 for r in rows if r["birth_date"])
    return [
        # The 2025-26 file lacks two teams, so a gap is reported and only a large one fails.
        Check("teams with a roster", len(missing) <= 3, f"{len(teams) - len(missing)} of {len(teams)}{absent}"),
        share_check("birth dates give a plausible age", adult, len(rows), 0.97),
    ]


SOURCE = Source("nba_rosters", "NBA rosters", ("roster_spots",), parse, checks, needs=("games", "team_seasons"))

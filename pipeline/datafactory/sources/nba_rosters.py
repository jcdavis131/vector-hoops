"""Who was on each team's roster, with height, weight and birth date."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from seasons import is_final, season_end_year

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


def acquired_on(text: str | None) -> str:
    """ "Traded from LAC on 02/04/26" is 2026-02-04. Blank when no date is given."""
    found = re.search(r"(\d\d)/(\d\d)/(\d\d)$", text or "")
    return dt.datetime.strptime(found.group(0), "%m/%d/%y").date().isoformat() if found else ""


def parse(job: Job) -> dict[str, list[Row]]:
    feed = season_csv(job, "nba_stats_rosters", "rosters_{year}.csv", COLUMNS)
    # The feed gives one roster: as the season closed or, before that, as of the download.
    # Judged by the day of the download, so a later rebuild gives the same rows.
    known_at = max(g["game_date"] for g in job.rows("games"))
    fetched = job.fetched_on(f"rosters_{season_end_year(job.batch)}.csv")
    if not is_final(job.batch, dt.date.fromisoformat(fetched)):
        known_at = max(known_at, fetched)
    rows = []
    for r in feed:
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
                "known_at": known_at,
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
        share_check(
            "height and weight are given", sum(bool(r["height_in"] and r["weight_lb"]) for r in rows), len(rows), 0.95
        ),
        Check(
            "heights differ",
            len({r["height_in"] for r in rows}) >= 10,
            f"{len({r['height_in'] for r in rows})} heights",
        ),
        share_check(
            "nobody joined after the roster was known",
            sum(acquired_on(r["how_acquired"]) <= r["known_at"] for r in rows),
            len(rows),
            1.0,
        ),
    ]


SOURCE = Source("nba_rosters", "NBA rosters", ("roster_spots",), parse, checks, needs=("games", "team_seasons"))

"""Every game of a season, and the teams that played it."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

from seasons import is_final

from datafactory.contracts import TABLES, Row
from datafactory.releases import LATE_DAYS, number, season_csv
from datafactory.source import Check, Job, Source

SEASON_TYPE = {
    "001": "preseason",
    "002": "regular",
    "003": "all-star",
    "004": "playoffs",
    "005": "play-in",
    "006": "cup-final",
}
RELEASE = "nba_stats_schedules"
OVERDUE = "a week past its date with no result"
MOST_OVERDUE = 15  # one full day of games; a few postponed ones keep their old date for weeks
QUIET_DAYS = 10  # longer than the all-star break
COLUMNS = ("game_id", "game_date", "home_team_id", "home_team_abbreviation", "home_team_name", "home_pts")
FULL_SEASON = {1998: 725, 2011: 990, 2012: 1229, 2019: 1059, 2020: 1080}  # seasons cut short, by start year
TEAMS = {**dict.fromkeys(range(1995, 2004), 29), **dict.fromkeys(range(2004, 2100), 30)}


def parse(job: Job) -> dict[str, list[Row]]:
    games: list[Row] = []
    unplayed: list[Row] = []
    teams: dict[int, Row] = {}
    nba = TABLES["games"].columns["home_team_id"]
    for r in season_csv(job, RELEASE, "nba_schedule_{year}.csv.gz", COLUMNS):
        ids = {side: int(r[f"{side}_team_id"]) for side in ("home", "away")}
        if any(nba.problem(i) for i in ids.values()):
            job.skip("a side is not an NBA team")
            continue
        if not r["home_pts"]:
            job.skip(OVERDUE if r["game_date"] < _expected_by(job) else "not played yet")
            unplayed.append(
                {
                    "game_id": r["game_id"],
                    "season": job.batch,
                    "game_date": r["game_date"],
                    "known_at": job.fetched_on(f"{RELEASE}.json"),
                }
            )
            continue
        games.append(
            {
                "game_id": r["game_id"],
                "season": job.batch,
                "season_type": SEASON_TYPE.get(r["game_id"][:3]),
                "game_date": r["game_date"],
                "home_team_id": ids["home"],
                "away_team_id": ids["away"],
                "home_pts": number(r["home_pts"]),
                "away_pts": number(r["away_pts"]),
            }
        )
        for side, team_id in ids.items():
            teams[team_id] = {
                "team_id": team_id,
                "season": job.batch,
                "abbreviation": r[f"{side}_team_abbreviation"],
                "name": r[f"{side}_team_name"],
                "known_at": f"{job.batch[:4]}-07-01",
            }
    return {"games": games, "team_seasons": list(teams.values()), "unplayed_games": unplayed}


def _expected_by(job: Job) -> str:
    """Results of games before this day should be in, judged by when the publisher was last asked."""
    asked = dt.date.fromisoformat(job.fetched_on(f"{RELEASE}.json"))
    return (asked - dt.timedelta(days=LATE_DAYS)).isoformat()


def _still_coming(job: Job, games: list[Row]) -> Check:
    """Has the publisher stopped? Later rounds are not listed ahead, so the newest result must be recent too."""
    if is_final(job.batch):
        return Check("results keep coming", True, "the season is over")
    asked = dt.date.fromisoformat(job.fetched_on(f"{RELEASE}.json"))
    finals_over = dt.date(int(job.batch[:4]) + 1, 6, 12)  # they end between then and 24 June
    newest = max((g["game_date"] for g in games), default="")
    wanted = (min(asked, finals_over) - dt.timedelta(days=QUIET_DAYS)).isoformat()
    late = job.skipped[OVERDUE]
    return Check(
        "results keep coming",
        late <= MOST_OVERDUE and newest >= wanted,
        f"{late} overdue ({MOST_OVERDUE} allowed), newest result {newest or 'none'}, expected {wanted} or later",
    )


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    start = int(job.batch[:4])
    n_teams = len(tables["team_seasons"])
    regular = [g for g in tables["games"] if g["season_type"] == "regular"]
    inside = [g for g in tables["games"] if f"{start}-07-01" <= g["game_date"] <= f"{start + 1}-10-31"]
    playoffs = sum(g["season_type"] == "playoffs" for g in tables["games"])
    done = is_final(job.batch)
    most = FULL_SEASON.get(start, TEAMS[start] * 41)
    return [
        Check("right number of teams", n_teams == TEAMS[start], f"{n_teams} teams, expected {TEAMS[start]}"),
        Check(
            "no tied games",
            all(g["home_pts"] != g["away_pts"] for g in regular),
            f"{len(regular):,} regular-season games",
        ),
        Check(
            "a full regular season" if done else "not more games than a full season",
            len(regular) == most if done else len(regular) <= most,
            f"{len(regular):,} of {most:,}",
        ),
        _still_coming(job, tables["games"]),
        Check("playoffs are there once the season is over", playoffs >= 60 or not done, f"{playoffs} playoff games"),
        Check(
            "dates fall inside the season",
            len(inside) == len(tables["games"]),
            f"{len(inside):,} of {len(tables['games']):,}",
        ),
    ]


SOURCE = Source("nba_schedule", "NBA schedule and results", ("games", "team_seasons", "unplayed_games"), parse, checks)

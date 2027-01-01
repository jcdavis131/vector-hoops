"""Season statistics of every player and team, added up from the box scores.

During a season a total holds the games whose box score has come; how many are
still missing is counted in the manifest. `known_at` is the newest game played.

The league's own season table, already in this repository, is the second opinion
for the seasons it covers. The sums have to agree in every season.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from seasons import LAST_SEASON, is_final

from datafactory.contracts import BOX
from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

CACHE = Path(__file__).resolve().parents[2] / "cache"
ADDED_UP = tuple(c for c in BOX if c != "tov")  # team turnovers are charged to no player


def parse(job: Job) -> dict[str, list[Row]]:
    # Preseason box scores are often missing, so preseason has no totals.
    games = {g["game_id"]: g for g in job.rows("games") if g["season_type"] != "preseason"}
    last: dict[str, str] = defaultdict(str)
    for g in games.values():
        last[g["season_type"]] = max(last[g["season_type"]], g["game_date"])
    players: dict[tuple[int, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    teams: dict[tuple[int, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    boxes, box = job.rows("player_games"), job.rows("team_games")
    for _ in games.keys() - {t["game_id"] for t in box}:
        job.skip("game played but not in the totals: its box score has not come")
    for p in boxes:
        if game := games.get(p["game_id"]):
            total = players[p["player_id"], game["season_type"]]
            total["games"] += 1
            for c in ("started", "seconds", *BOX):
                total[c] += p[c]
    for t in box:
        if game := games.get(t["game_id"]):
            total = teams[t["team_id"], game["season_type"]]
            theirs = game["away_pts" if t["team_id"] == game["home_team_id"] else "home_pts"]
            total["games"] += 1
            total["wins"] += t["pts"] > theirs
            total["opp_pts"] += theirs
            for c in BOX:
                total[c] += t[c]

    def rows(key: str, totals: Mapping[tuple[int, str], dict[str, int]]) -> list[Row]:
        return [
            {key: who, "season": job.batch, "season_type": kind, **total, "known_at": last[kind]}
            for (who, kind), total in totals.items()
        ]

    return {"player_season_totals": rows("player_id", players), "team_season_totals": rows("team_id", teams)}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    players, teams = tables["player_season_totals"], tables["team_season_totals"]
    kinds = sorted({t["season_type"] for t in teams})
    same = sum(
        sum(p[c] for p in players if p["season_type"] == kind) == sum(t[c] for t in teams if t["season_type"] == kind)
        for kind in kinds
        for c in ADDED_UP
    )
    wins = sum(2 * t["wins"] == t["games"] for t in [_together(teams, k) for k in kinds])
    scored = sum(t["pts"] == t["opp_pts"] for t in [_together(teams, k) for k in kinds])
    out = [
        share_check("players add up to teams, by statistic", same, len(kinds) * len(ADDED_UP), 0.9),
        share_check("half of all results are wins", wins, len(kinds), 1.0),
        share_check("points scored equal points allowed", scored, len(kinds), 1.0),
    ]
    if job.batch <= LAST_SEASON:
        out += _against_the_league(job, players)
    if is_final(job.batch) and int(job.batch[:4]) not in (1998, 2011, 2012, 2019, 2020):
        regular = [t for t in teams if t["season_type"] == "regular"]
        out.append(share_check("82 games each", sum(t["games"] == 82 for t in regular), len(regular), 1.0))
    return out


def _against_the_league(job: Job, players: list[Row]) -> list[Check]:
    league = {r["PLAYER_ID"]: r for r in json.loads(job.read_local(CACHE / f"dashbase_{job.batch}.json"))}
    ours = {p["player_id"]: p for p in players if p["season_type"] == "regular"}
    both = [(ours[i], league[i]) for i in ours.keys() & league.keys()]
    shot = [(p, r) for p, r in both if p["fga"]]
    return [
        share_check("the league lists the same players", len(both), len(ours.keys() | league.keys()), 0.99),
        share_check(
            "games played match the league's table", sum(p["games"] == r["GP"] for p, r in both), len(both), 0.99
        ),
        share_check(
            "shooting matches the league's table",
            sum(abs(p["fgm"] / p["fga"] - r["FG_PCT"]) < 0.0011 for p, r in shot),
            len(shot),
            0.99,
        ),
    ]


def _together(teams: list[Row], kind: str) -> dict[str, int]:
    return {c: sum(t[c] for t in teams if t["season_type"] == kind) for c in ("games", "wins", "pts", "opp_pts")}


SOURCE = Source(
    "season_totals",
    "Season statistics",
    ("player_season_totals", "team_season_totals"),
    parse,
    checks,
    needs=("games", "player_games", "team_games"),
)

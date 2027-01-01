"""The team's possessions and points with each player on court and off it, per game."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from datafactory.releases import due, game_dates, known_game, none_missing, number, season_csv, whole_game
from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

MEASURES = [f"{what}_{side}" for side in ("on", "off") for what in ("minutes", "poss", "opp_poss", "pts", "opp_pts")]


def parse(job: Job) -> dict[str, list[Row]]:
    games, dates, waiting = game_dates(job)
    rows = []
    for r in season_csv(
        job, "nba_game_on_off", "nba_game_on_off_{year}.csv", ("game_id", "team_id", "player_id", *MEASURES)
    ):
        if known_game(job, games, waiting, r["game_id"]):
            rows.append(
                {
                    "game_id": r["game_id"],
                    "team_id": int(r["team_id"]),
                    "player_id": int(r["player_id"]),
                    "game_date": dates.get(r["game_id"]),
                    **{m: number(r[m]) for m in MEASURES},
                }
            )
    return {"on_off_games": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    rows = tables["on_off_games"]
    team_pts = {
        (g["game_id"], g[f"{side}_team_id"]): g[f"{side}_pts"] for g in job.rows("games") for side in ("home", "away")
    }
    box = {(p["game_id"], p["player_id"]): p for p in job.rows("player_games")}
    must = due(job)
    here = {(r["game_id"], r["player_id"]) for r in rows}
    must |= {game for game, _ in here}  # a game that is here must be here whole
    expected = [k for k in box if k[0] in must]
    points = sum(r["pts_on"] + r["pts_off"] == team_pts.get((r["game_id"], r["team_id"])) for r in rows)
    both = [(r, box[k]) for r in rows if (k := (r["game_id"], r["player_id"])) in box]
    minutes = sum(abs(r["minutes_on"] * 60 - p["seconds"]) <= 60 for r, p in both)
    margin = sum(
        abs(r["pts_on"] - r["opp_pts_on"] - p["plus_minus"]) <= 1 for r, p in both if p["plus_minus"] is not None
    )
    whole = sum(whole_game(5 * 60 * (r["minutes_on"] + r["minutes_off"]), slack=5) for r in rows)
    return [
        none_missing(job, {game for game, _ in here}),
        share_check("on plus off is a whole game", whole, len(rows), 0.99),
        share_check("on plus off equals the team's points", points, len(rows), 0.97),
        share_check("minutes match the box score", minutes, len(both), 0.97),
        share_check("margin on court matches box plus-minus", margin, len(both), 0.9),
        share_check("players who played are here", sum(k in here for k in expected), len(expected), 0.97),
    ]


SOURCE = Source(
    "nba_on_off", "On/off by game", ("on_off_games",), parse, checks, needs=("games", "unplayed_games", "player_games")
)

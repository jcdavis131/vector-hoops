"""Where every shot was taken, with the ten players on court.

The feed measures in tenths of a foot from the rim. Here x is feet to the side
of the rim and y is feet out from it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from math import hypot
from typing import TYPE_CHECKING

from datafactory.releases import flag, game_dates, known_game, number, season_csv
from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

FIVE = range(1, 6)
COLUMNS = (
    "game_id",
    "period",
    "clock_seconds",
    "team_id",
    "shooter_id",
    "shot_value",
    "made",
    "x_legacy",
    "y_legacy",
    *(f"{side}_player_{i}" for side in ("off", "def") for i in FIVE),
)


def parse(job: Job) -> dict[str, list[Row]]:
    games, dates = game_dates(job)
    rows = []
    order: Counter[str] = Counter()
    for r in season_csv(job, "nba_shot_lineups", "shot_lineups_{year}.csv", COLUMNS):
        if not known_game(job, games, r["game_id"]):
            continue
        order[r["game_id"]] += 1  # the feed has no shot id; its order within a game is stable
        rows.append(
            {
                "game_id": r["game_id"],
                "shot_number": order[r["game_id"]],
                "team_id": int(r["team_id"]),
                "player_id": int(r["shooter_id"]),
                "game_date": dates.get(r["game_id"]),
                "period": number(r["period"]),
                "clock_s": number(r["clock_seconds"]),
                "x_ft": float(r["x_legacy"]) / 10,
                "y_ft": float(r["y_legacy"]) / 10,
                "value": number(r["shot_value"]),
                "made": flag(r["made"]),
                **{f"{side}_{i}": number(r[f"{side}_player_{i}"]) for side in ("off", "def") for i in FIVE},
            }
        )
    return {"shots": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    shots = tables["shots"]
    taken = Counter((s["game_id"], s["player_id"]) for s in shots)
    made = Counter((s["game_id"], s["player_id"]) for s in shots if s["made"])
    box = [p for p in job.rows("player_games") if p["fga"]]
    same = sum(taken[k] == p["fga"] and made[k] == p["fgm"] for p in box if (k := (p["game_id"], p["player_id"])))
    # The three-point line is 22 ft in the corners and 23.75 ft elsewhere.
    three = [s for s in shots if s["value"] == 3]
    beyond = sum(hypot(s["x_ft"], s["y_ft"]) >= 21.5 for s in three)
    inside = sum(hypot(s["x_ft"], s["y_ft"]) <= 24.25 for s in shots if s["value"] == 2)
    named = sum(s["player_id"] in [s[f"off_{i}"] for i in FIVE] for s in shots)
    return [
        share_check("shots match the box score", same, len(box), 0.99),
        share_check("threes are behind the line", beyond, len(three), 0.99),
        share_check("twos are inside the line", inside, len(shots) - len(three), 0.99),
        share_check("shooter is one of his five", named, len(shots), 0.95),
    ]


SOURCE = Source("nba_shots", "Shot locations and line-ups", ("shots",), parse, checks, needs=("games", "player_games"))

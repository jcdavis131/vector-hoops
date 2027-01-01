"""Where every shot was taken, with the ten players on court.

The feed measures in tenths of a foot from the rim. Here x is feet to the side
of the rim and y is feet out from it.

The feed's line-ups lag behind substitutions on some shots. `lineup_ok` says
whether the ten named were on court according to `stints`.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from math import hypot
from typing import TYPE_CHECKING

from datafactory.releases import due, flag, game_dates, known_game, none_missing, number, season_csv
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


def game_second(period: int, clock_s: float) -> float:
    """Seconds since the tip. Quarters are 12 minutes and overtimes 5."""
    before = 720 * min(period - 1, 4) + 300 * max(period - 5, 0)
    return before + (720 if period <= 4 else 300) - clock_s


def lineup_ok(shot: Row, on_court: dict[int, list[tuple[int, float, float]]]) -> bool | None:
    """Were the ten named on court, five a side, with the shooter among his own? None: no stints to ask.

    Within a second of a substitution both the old and the new player count.
    """
    if len({team for spells in on_court.values() for team, _, _ in spells}) != 2:
        return None
    five = [shot[f"off_{i}"] for i in FIVE]
    ten = [(p, True) for p in five] + [(shot[f"def_{i}"], False) for i in FIVE]
    at = game_second(shot["period"], shot["clock_s"])
    return shot["player_id"] in five and all(
        any(
            (team == shot["team_id"]) == ours and start - 1 <= at <= end + 1 for team, start, end in on_court.get(p, ())
        )
        for p, ours in ten
    )


def parse(job: Job) -> dict[str, list[Row]]:
    games, dates, waiting = game_dates(job)
    on_court: dict[str, dict[int, list[tuple[int, float, float]]]] = defaultdict(lambda: defaultdict(list))
    for s in job.rows("stints", optional=True):
        on_court[s["game_id"]][s["player_id"]].append((s["team_id"], s["start_s"], s["end_s"]))
    rows = []
    order: Counter[str] = Counter()
    for r in season_csv(job, "nba_shot_lineups", "shot_lineups_{year}.csv", COLUMNS):
        if not known_game(job, games, waiting, r["game_id"]):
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
        rows[-1]["lineup_ok"] = lineup_ok(rows[-1], on_court[r["game_id"]])
    return {"shots": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    shots = tables["shots"]
    taken = Counter((s["game_id"], s["player_id"]) for s in shots)
    made = Counter((s["game_id"], s["player_id"]) for s in shots if s["made"])
    here, must = {s["game_id"] for s in shots}, due(job)
    box = [p for p in job.rows("player_games") if p["fga"] and (p["game_id"] in must or p["game_id"] in here)]
    same = sum(taken[k] == p["fga"] and made[k] == p["fgm"] for p in box if (k := (p["game_id"], p["player_id"])))
    # The line is 22 ft in the corners and 23.75 ft elsewhere; for three seasons it was 22 ft all round.
    arc = 22.0 if 1994 <= int(job.batch[:4]) <= 1996 else 23.75
    three = [s for s in shots if s["value"] == 3]
    beyond = sum(hypot(s["x_ft"], s["y_ft"]) >= 21.5 for s in three)
    inside = sum(hypot(s["x_ft"], s["y_ft"]) <= arc + 0.5 for s in shots if s["value"] == 2)
    asked = [s["lineup_ok"] for s in shots if s["lineup_ok"] is not None]
    out = [
        none_missing(job, here),
        share_check("shots match the box score", same, len(box), 0.99),
        share_check("threes are behind the line", beyond, len(three), 0.99),
        share_check("twos are inside the line", inside, len(shots) - len(three), 0.99),
    ]
    if asked:  # there are no stints before 2015-16
        out.append(share_check("the ten named were on court", sum(asked), len(asked), 0.95))
    return out


SOURCE = Source(
    "nba_shots",
    "Shot locations and line-ups",
    ("shots",),
    parse,
    checks,
    needs=("games", "unplayed_games", "player_games", "stints"),
)

"""Player and team box scores, checked against each other and the final score."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping

from datafactory.contracts import BOX, Row
from datafactory.releases import due, game_dates, known_game, none_missing, number, season_csv, whole_game
from datafactory.source import Check, Job, Source, share_check

THEIR_NAME = {
    "fgm": "field_goals_made",
    "fga": "field_goals_attempted",
    "fg3m": "three_pointers_made",
    "fg3a": "three_pointers_attempted",
    "ftm": "free_throws_made",
    "fta": "free_throws_attempted",
    "oreb": "rebounds_offensive",
    "dreb": "rebounds_defensive",
    "ast": "assists",
    "stl": "steals",
    "blk": "blocks",
    "tov": "turnovers",
    "pf": "fouls_personal",
    "pts": "points",
}
SHARED_COLUMNS = ("game_id", "team_id", "minutes", *THEIR_NAME.values())
ADDED_UP = tuple(c for c in BOX if c != "tov")  # team turnovers are charged to no player


def clock_seconds(text: str) -> int:
    """ "45:15" is 2715."""
    minutes, _, seconds = text.partition(":")
    return int(float(minutes)) * 60 + int(float(seconds or 0))


def parse(job: Job) -> dict[str, list[Row]]:
    games, dates, waiting = game_dates(job)
    players, teams = [], []
    for r in season_csv(
        job,
        "nba_stats_player_boxscores",
        "player_boxscores_{year}.csv",
        (*SHARED_COLUMNS, "person_id", "position", "plus_minus_points"),
    ):
        if not known_game(job, games, waiting, r["game_id"]):
            continue
        if not r["minutes"]:
            job.skip("player did not play")
            continue
        players.append(
            {
                "game_id": r["game_id"],
                "player_id": int(r["person_id"]),
                "team_id": int(r["team_id"]),
                "game_date": dates.get(r["game_id"]),
                "name": f"{r['first_name']} {r['family_name']}".strip(),
                "started": bool(r["position"]),
                "seconds": clock_seconds(r["minutes"]),
                **{ours: number(r[theirs]) for ours, theirs in THEIR_NAME.items()},
                "plus_minus": number(r["plus_minus_points"]),
            }
        )
    for r in season_csv(job, "nba_stats_team_boxscores", "team_boxscores_{year}.csv", (*SHARED_COLUMNS, "side")):
        if known_game(job, games, waiting, r["game_id"]):
            teams.append(
                {
                    "game_id": r["game_id"],
                    "team_id": int(r["team_id"]),
                    "game_date": dates.get(r["game_id"]),
                    "is_home": r["side"] == "home",
                    **{ours: number(r[theirs]) for ours, theirs in THEIR_NAME.items()},
                }
            )
    # Two files, updated apart: a recent game that only one of them has waits for the other.
    alone = {r["game_id"] for r in players} ^ {r["game_id"] for r in teams}
    halves = alone - due(job)
    for _ in halves:
        job.skip("recent game with only a player or only a team box score")
    return {
        "player_games": [r for r in players if r["game_id"] not in halves],
        "team_games": [r for r in teams if r["game_id"] not in halves],
    }


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    summed: dict[tuple[str, int], dict[str, int]] = defaultdict(
        lambda: dict.fromkeys((*BOX, "seconds", "starters", "plus_minus"), 0)
    )
    for p in tables["player_games"]:
        total = summed[p["game_id"], p["team_id"]]
        for c in (*BOX, "seconds"):
            total[c] += p[c]
        total["starters"] += p["started"]
        total["plus_minus"] += p["plus_minus"] or 0
    final, home = {}, set()
    for g in job.rows("games"):
        home.add((g["game_id"], g["home_team_id"]))
        final[g["game_id"], g["home_team_id"]] = g["home_pts"]
        final[g["game_id"], g["away_team_id"]] = g["away_pts"]
    teams = tables["team_games"]
    same = sum(all(summed[t["game_id"], t["team_id"]][c] == t[c] for c in ADDED_UP) for t in teams)
    score = sum(final.get((t["game_id"], t["team_id"])) == t["pts"] for t in teams)
    made = sum(2 * p["fgm"] + p["fg3m"] + p["ftm"] == p["pts"] for p in tables["player_games"])
    whole = sum(whole_game(s["seconds"], slack=15) for s in summed.values())
    counted = {k for k in final if not k[0].startswith("001")}  # preseason boxes are often missing
    found = counted & {(t["game_id"], t["team_id"]) for t in teams}
    must, sides = due(job), Counter(game for game, _ in found)
    wanted = {k for k in counted if k[0] in must or sides[k[0]]}
    five = sum(s["starters"] == 5 for s in summed.values())
    side = sum(t["is_home"] == ((t["game_id"], t["team_id"]) in home) for t in teams)
    margin = defaultdict(int)
    for t in teams:
        for k, sign in ((t["team_id"], 1), (None, -1)):
            margin[t["game_id"], k] += sign * t["pts"]
    level = sum(
        summed[t["game_id"], t["team_id"]]["plus_minus"] == 5 * (2 * t["pts"] + margin[t["game_id"], None])
        for t in teams
    )
    lost = sum(0 < summed[t["game_id"], t["team_id"]]["tov"] <= t["tov"] for t in teams)
    return [
        none_missing(job, {p["game_id"] for p in tables["player_games"]}),
        Check(
            "both teams in every game after preseason",
            wanted <= found,
            f"{len(found):,} of {len(counted):,}, {len(wanted):,} due",
        ),
        share_check("team points equal the final score", score, len(teams), 0.999),
        share_check("players add up to the team", same, len(teams), 0.995),
        share_check("points equal shots made", made, len(tables["player_games"]), 0.9999),
        share_check("minutes fill the game", whole, len(summed), 0.98),
        share_check("home and away as in the schedule", side, len(teams), 1.0),
        share_check("plus-minus adds up to five times the margin", level, len(teams), 0.98),
        share_check("player turnovers fit within the team's", lost, len(teams), 0.99),
        share_check("five starters", five, len(summed), 0.99),
    ]


SOURCE = Source(
    "nba_box_scores",
    "NBA box scores",
    ("player_games", "team_games"),
    parse,
    checks,
    needs=(
        "games",
        "unplayed_games",
    ),
)

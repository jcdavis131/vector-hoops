"""When each player was on court, and what each pair of teammates did together.

`stints` is the feed cleaned. `pair_games` is worked out here: the feed gives
the team's scoring margin over every stint, and stints overlap, so the running
margin at every substitution can be solved. A pair's margin is then the change
over the time both were on. When players are swapped between two free throws,
the clock reads the same before and after, so a point can land on the wrong
five. It shows in stints that contradict each other or a player's total that
differs from his box-score plus-minus. Those team-games keep their exact times
and have no pair margins.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from itertools import combinations
from typing import TYPE_CHECKING

from datafactory.releases import due, flag, game_dates, known_game, number, season_csv, whole_game
from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

COLUMNS = (
    "game_id",
    "team_id",
    "person_id",
    "in_time_real",
    "out_time_real",
    "player_pts",
    "pt_diff",
    "rotation_complete",
)
Span = tuple[float, float]


def parse(job: Job) -> dict[str, list[Row]]:
    games, dates = game_dates(job)
    stints: list[Row] = []
    by_team: dict[tuple[str, int], list[Row]] = defaultdict(list)
    for r in season_csv(job, "nba_stats_game_rotations", "game_rotations_{year}.csv", COLUMNS):
        if not known_game(job, games, r["game_id"]):
            continue
        if not flag(r["rotation_complete"]):
            job.skip("stint of a team-game the publisher marks incomplete")
            continue
        if r["in_time_real"] == r["out_time_real"]:
            job.skip("stint of no length")
            continue
        stint = {
            "game_id": r["game_id"],
            "team_id": int(r["team_id"]),
            "player_id": int(r["person_id"]),
            "game_date": dates.get(r["game_id"]),
            "start_s": float(r["in_time_real"]) / 10,
            "end_s": float(r["out_time_real"]) / 10,
            "pts": number(r["player_pts"]),
            "margin": number(r["pt_diff"]),
        }
        stints.append(stint)
        by_team[stint["game_id"], stint["team_id"]].append(stint)
    box = {(p["game_id"], p["player_id"]): p["plus_minus"] for p in job.rows("player_games")}
    pairs: list[Row] = []
    for team_stints in by_team.values():
        margin = running_margin(team_stints)
        if margin is None:
            job.skip("pair margins of a team-game whose stints contradict each other")
        elif not matches_box(team_stints, box):
            job.skip("pair margins of a team-game that differs from the box score")
            margin = None
        pairs += pair_rows(team_stints, margin)
    return {"stints": stints, "pair_games": pairs}


def running_margin(stints: Iterable[Row]) -> dict[float, int] | None:
    """The team's margin at each substitution time, or None if the stints disagree.

    Each stint says how much the margin changed between two times. Starting
    from 0 at the tip, following those links fixes every reachable time.
    """
    links: dict[float, list[tuple[float, int]]] = defaultdict(list)
    for s in stints:
        if s["margin"] is None:
            return None
        links[s["start_s"]].append((s["end_s"], s["margin"]))
        links[s["end_s"]].append((s["start_s"], -s["margin"]))
    margin, todo = {0.0: 0}, [0.0]
    while todo:
        here = todo.pop()
        for there, change in links[here]:
            value = margin[here] + change
            if there not in margin:
                margin[there] = value
                todo.append(there)
            elif margin[there] != value:
                return None
    return margin if len(margin) == len(links) else None


def matches_box(stints: Iterable[Row], box: Mapping[tuple[str, int], int | None]) -> bool:
    """Does every player's margin over his stints equal his plus-minus? A game without a box score passes."""
    total: dict[tuple[str, int], int] = defaultdict(int)
    for s in stints:
        total[s["game_id"], s["player_id"]] += s["margin"]
    return all(box.get(k) in (None, v) for k, v in total.items())


def merge(spans: Iterable[Span]) -> list[Span]:
    """Join spells that touch, such as one ending and the next starting at a break."""
    out: list[Span] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def overlap(a: Iterable[Span], b: list[Span]) -> list[Span]:
    return [(lo, hi) for s, e in a for t, f in b if (lo := max(s, t)) < (hi := min(e, f))]


def pair_rows(stints: list[Row], margin: Mapping[float, int] | None) -> Iterable[Row]:
    spans: dict[int, list[Span]] = defaultdict(list)
    for s in stints:
        spans[s["player_id"]].append((s["start_s"], s["end_s"]))
    spans = {p: merge(v) for p, v in spans.items()}
    first, end = stints[0], max(s["end_s"] for s in stints)
    at = margin or defaultdict(int)

    def total(parts: Iterable[Span]) -> tuple[float, int]:
        parts = list(parts)
        return sum(e - s for s, e in parts), sum(at[e] - at[s] for s, e in parts)

    alone = {p: total(v) for p, v in spans.items()}
    for a, b in combinations(sorted(spans), 2):
        both = total(overlap(spans[a], spans[b]))
        cells = {
            "both": both,
            "a_only": (alone[a][0] - both[0], alone[a][1] - both[1]),
            "b_only": (alone[b][0] - both[0], alone[b][1] - both[1]),
        }
        cells["neither"] = (end - sum(c[0] for c in cells.values()), at[end] - sum(c[1] for c in cells.values()))
        yield {
            **{k: first[k] for k in ("game_id", "team_id", "game_date")},
            "player_a": a,
            "player_b": b,
            **{f"seconds_{k}": round(v[0], 1) for k, v in cells.items()},
            **{f"margin_{k}": v[1] if margin else None for k, v in cells.items()},
        }


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    on_court: dict[tuple[str, int], float] = defaultdict(float)
    team_time: dict[tuple[str, int], float] = defaultdict(float)
    for s in tables["stints"]:
        on_court[s["game_id"], s["player_id"]] += s["end_s"] - s["start_s"]
        team_time[s["game_id"], s["team_id"]] += s["end_s"] - s["start_s"]
    box = {(p["game_id"], p["player_id"]): p for p in job.rows("player_games")}
    boxed = {game for game, _ in box}  # each file is updated on its own day
    both = {k: v for k, v in on_court.items() if k[0] in boxed}
    minutes = sum(k in box and abs(v - box[k]["seconds"]) <= 2 for k, v in both.items())
    final = {}
    for g in job.rows("games"):
        final[g["game_id"], g["home_team_id"]] = g["home_pts"] - g["away_pts"]
        final[g["game_id"], g["away_team_id"]] = g["away_pts"] - g["home_pts"]
    solved = {
        (p["game_id"], p["team_id"]): sum(p[f"margin_{c}"] for c in CELLS)
        for p in tables["pair_games"]
        if p["margin_both"] is not None
    }
    must = due(job)
    expected = [k for k in final if k[0] in must and k[0][:3] != "001"]
    ends_right = sum(final[k] == v for k, v in solved.items())
    return [
        share_check("stints match box-score minutes", minutes, len(both), 0.995),
        share_check(
            "five players on court all game",
            sum(whole_game(v, slack=1) for v in team_time.values()),
            len(team_time),
            0.99,
        ),
        share_check("solved margin ends at the final score", ends_right, len(solved), 0.995),
        share_check("team-games with exact margins", len(solved), len(team_time), 0.9),
        share_check("team-games covered after preseason", sum(k in team_time for k in expected), len(expected), 0.98),
    ]


CELLS = ("both", "a_only", "b_only", "neither")

SOURCE = Source(
    "nba_rotations",
    "Player stints and pairings",
    ("stints", "pair_games"),
    parse,
    checks,
    needs=("games", "player_games"),
    first_season="2015-16",
)

"""Join the clean tables into one line per player and per team, showing what is known of each."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from artifact_io import atomic_write_json

from datafactory.contracts import TABLES, Row
from datafactory.lake import Lake, now, write_rows


def compile_lake(lake: Lake) -> int:
    """Write compiled/players.jsonl, teams.jsonl and coverage.json."""
    players: dict[int, dict[str, Any]] = defaultdict(lambda: {"rows": defaultdict(int), "seasons": set(), "links": {}})
    teams: dict[int, dict[str, Any]] = defaultdict(lambda: {"rows": defaultdict(int), "names": {}})
    season_of: dict[str, str] = {}
    for g in lake.rows("games"):
        season_of[g["game_id"]] = g["season"]
        for side in ("home", "away"):
            teams[g[f"{side}_team_id"]]["rows"]["games"] += 1
    linked: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for name in TABLES:
        if name == "games":
            continue
        for row in lake.rows(name):
            if name == "entity_links":
                linked[row["player_id"]][row["system"]].append(row["external_id"])
                continue
            _count(name, row, players, teams, season_of)
    for player_id, player in players.items():
        player["links"] = {system: sorted(ids) for system, ids in linked.get(player_id, {}).items()}
    folder = lake.root / "compiled"
    write_rows(folder / "players.jsonl", [_line("player_id", i, p) for i, p in sorted(players.items())])
    write_rows(folder / "teams.jsonl", [_line("team_id", i, t) for i, t in sorted(teams.items())])
    report = coverage(players, teams, lake)
    atomic_write_json(folder / "coverage.json", report, indent=1)
    for name, share in report["players_with"].items():
        print(f"{name:24}{share:>7.1%} of {report['players']:,} players")
    return 0


def _count(name: str, row: Row, players: dict, teams: dict, season_of: dict[str, str]) -> None:
    season = row.get("season") or season_of.get(row.get("game_id"))
    for column in ("player_id", "player_a", "player_b"):
        if row.get(column):
            player = players[row[column]]
            player["rows"][name] += 1
            if season:
                player["seasons"].add(season)
            if name == "roster_spots" or (name == "player_games" and "name" not in player):
                player["name"] = row["name"]
    if row.get("team_id"):
        team = teams[row["team_id"]]
        team["rows"][name] += 1
        if name == "team_seasons":
            team["names"][season] = row["name"]


def _line(key: str, entity_id: int, entity: dict[str, Any]) -> Row:
    return {key: entity_id, **{k: sorted(v) if isinstance(v, set) else v for k, v in entity.items()}}


def coverage(players: dict, teams: dict, lake: Lake) -> dict[str, Any]:
    """Of the players who appeared in a game, how many each table says something about."""
    played = [p for p in players.values() if p["rows"].get("player_games")]
    has = {n: sum(bool(p["rows"].get(n)) for p in played) for n, t in TABLES.items() if "player_id" in t.columns}
    has["pair_games"] = sum(bool(p["rows"].get("pair_games")) for p in played)
    has["entity_links"] = sum(bool(p["links"]) for p in played)
    return {
        "built_at": now(),
        "players": len(played),
        "teams": len(teams),
        "players_with": {n: v / len(played) if played else 0.0 for n, v in has.items()},
        "tables": [
            {"table": name, "source": m["source"], "batch": m["batch"]}
            | {k: entry[k] for k in ("rows", "known_from", "known_to")}
            for m in lake.manifests()
            for name, entry in m["tables"].items()
        ],
    }

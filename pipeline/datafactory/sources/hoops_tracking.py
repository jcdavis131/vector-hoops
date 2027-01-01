"""Season tracking averages (distance, speed, touches, drives) already in this repository."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from ingest import FetchError
from seasons import TRACKING_FIRST_SEASON, is_final

from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

CACHE = Path(__file__).resolve().parents[2] / "cache"


def parse(job: Job) -> dict[str, list[Row]]:
    if not is_final(job.batch):  # the file does not say when it was made
        raise FetchError(f"{job.batch} is not over, so its averages would change")
    season_end = max(g["game_date"] for g in job.rows("games") if g["season_type"] == "regular")
    data = json.loads(job.read_local(CACHE / f"tracking_{job.batch}.json"))
    rows = []
    for player_id, metrics in data.items():
        for metric, value in metrics.items():
            if value is None:
                job.skip("not measured")
                continue
            rows.append(
                {
                    "player_id": int(player_id),
                    "season": job.batch,
                    "metric": metric.lower(),
                    "value": value,
                    "known_at": season_end,
                }
            )
    return {"player_season_metrics": rows}


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    values: dict[str, list[float]] = defaultdict(list)
    for r in tables["player_season_metrics"]:
        values[r["metric"]].append(r["value"])
    players = {r["player_id"] for r in tables["player_season_metrics"]}
    played = {p["player_id"] for p in job.rows("player_games") if p["game_id"].startswith("002")}
    flat = sorted(m for m, v in values.items() if len(set(v)) < 3)
    speed = values.get("avg_speed", [])
    return [
        share_check("tracked players played that season", len(players & played), len(players), 0.99),
        Check("no metric is one constant", not flat, ", ".join(flat) or f"{len(values)} metrics vary"),
        share_check("speed is a human speed (2 to 7 mph)", sum(2 <= v <= 7 for v in speed), len(speed), 0.99),
    ]


SOURCE = Source(
    "hoops_tracking",
    "Season tracking averages",
    ("player_season_metrics",),
    parse,
    checks,
    needs=("games", "player_games"),
    first_season=TRACKING_FIRST_SEASON,
)

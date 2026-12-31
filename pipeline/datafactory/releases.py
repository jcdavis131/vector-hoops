"""Season files published as GitHub releases by SportsDataverse.

Files are named by the year the season ends (2026 is 2025-26). GitHub lists a
SHA-256 for every file; a download that does not match it is refused.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import json
from collections.abc import Iterable
from typing import TYPE_CHECKING

from ingest import FetchError, require_columns
from seasons import is_final, season_end_year

if TYPE_CHECKING:
    from datafactory.contracts import Row
    from datafactory.source import Job

API = "https://api.github.com/repos/sportsdataverse/sportsdataverse-data/releases/tags/"
LISTING_MAX_AGE_H = 12
LATE_DAYS = 7  # during a season each file is updated on its own day


def season_csv(job: Job, tag: str, name: str, columns: Iterable[str]) -> Iterable[Row]:
    """Rows of one season's CSV as text. `name` holds {year} for the season's ending year."""
    name = name.format(year=season_end_year(job.batch))
    listing = json.loads(job.fetch(f"{tag}.json", API + tag, shared=True, max_age_h=LISTING_MAX_AGE_H))
    asset = next((a for a in listing.get("assets", []) if a["name"] == name), None)
    if asset is None:
        raise FetchError(f"release {tag} has no file {name}")
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise FetchError(f"release {tag} lists no checksum for {name}")
    data = job.fetch(name, asset["browser_download_url"], sha256=digest.removeprefix("sha256:"))
    text = (gzip.decompress(data) if name.endswith(".gz") else data).decode("utf-8")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    require_columns(reader.fieldnames or (), columns, name)
    return reader


def number(text: str | None) -> int | float | None:
    """ "12" and "12.0" are 12, "0.5" is 0.5, blank is None. Anything else is an error."""
    if text is None or not text.strip():
        return None
    value = float(text)
    return int(value) if value.is_integer() else value


def flag(text: str) -> bool:
    if text.lower() not in ("true", "false"):
        raise ValueError(f"{text!r} is not true or false")
    return text.lower() == "true"


def known_game(job: Job, games: dict[str, Row], game_id: str) -> bool:
    """False, and counted, for all-star and exhibition games, which `games` leaves out.

    Any other unknown game returns True, so its rows fail the contract loudly.
    """
    if game_id in games or game_id[:3] not in ("001", "003"):
        return True
    job.skip("all-star or exhibition game")
    return False


def whole_game(player_seconds: float, slack: float) -> bool:
    """Do five players' seconds fill 48 minutes plus some number of 5-minute overtimes?"""
    over = player_seconds - 5 * 48 * 60
    return over >= -slack and abs(over - 1500 * round(over / 1500)) <= slack


def due(job: Job) -> set[str]:
    """Games every file must have by now: all of a finished season, else those a week behind the newest result."""
    games = job.rows("games")
    if is_final(job.batch) or not games:
        return {g["game_id"] for g in games}
    newest = dt.date.fromisoformat(max(g["game_date"] for g in games))
    last = (newest - dt.timedelta(days=LATE_DAYS)).isoformat()
    return {g["game_id"] for g in games if g["game_date"] <= last}


def game_dates(job: Job) -> tuple[dict[str, Row], dict[str, str]]:
    games = {g["game_id"]: g for g in job.rows("games")}
    return games, {gid: g["game_date"] for gid, g in games.items()}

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
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING

from ingest import FetchError, require_columns
from seasons import is_final, season_end_year

from datafactory.contracts import GAME_ID
from datafactory.source import Check, ChecksumError

if TYPE_CHECKING:
    from datafactory.contracts import Row
    from datafactory.source import Job

API = "https://api.github.com/repos/sportsdataverse/sportsdataverse-data/releases/tags/"
LISTING_MAX_AGE_H = 1  # long enough for one run, short enough for a second try
LATE_DAYS = 7  # during a season each file is updated on its own day


def season_csv(job: Job, tag: str, name: str, columns: Iterable[str]) -> Iterable[Row]:
    """Rows of one season's CSV as text. `name` holds {year} for the season's ending year."""
    name = name.format(year=season_end_year(job.batch))
    try:
        data = _asset(job, tag, name, LISTING_MAX_AGE_H)
    except ChecksumError:  # the file was replaced after the list was read
        data = _asset(job, tag, name, 0)
    text = (gzip.decompress(data) if name.endswith(".gz") else data).decode("utf-8")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    require_columns(reader.fieldnames or (), columns, name)
    return reader


def _asset(job: Job, tag: str, name: str, max_age_h: float) -> bytes:
    listing = json.loads(job.fetch(f"{tag}.json", API + tag, shared=True, max_age_h=max_age_h))
    asset = next((a for a in listing.get("assets", []) if a["name"] == name), None)
    if asset is None:
        raise FetchError(f"release {tag} has no file {name}")
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise FetchError(f"release {tag} lists no checksum for {name}")
    return job.fetch(name, asset["browser_download_url"], sha256=digest.removeprefix("sha256:"))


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
    """False, and counted, for a game that `games` leaves out for a good reason.

    That is an all-star or exhibition game or, during a season, a game whose result is not
    in the schedule yet. Any other unknown game returns True, so its rows fail the contract loudly.
    """
    if game_id in games:
        return True
    if game_id[:3] in ("001", "003"):
        job.skip("all-star or exhibition game")
        return False
    if re.fullmatch(GAME_ID, game_id) and game_id[3:5] == job.batch[2:4] and not is_final(job.batch):
        job.skip("game ahead of the schedule's results")
        return False
    return True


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


def none_missing(job: Job, here: set[str], *, share: float = 0.0, few: int = 0) -> Check:
    """Is every game that is due here? Names those that are not. Preseason games are often left out."""
    must = {g for g in due(job) if g[:3] != "001"}
    gone = sorted(must - here)
    allowed = max(few, int(share * len(must)))
    named = f": {', '.join(gone[:10])}{' ...' if len(gone) > 10 else ''}" if gone else ""
    return Check(
        "games that are due are here",
        len(gone) <= allowed,
        f"{len(gone)} of {len(must):,} missing, {allowed} allowed{named}",
    )


def game_dates(job: Job) -> tuple[dict[str, Row], dict[str, str]]:
    games = {g["game_id"]: g for g in job.rows("games")}
    return games, {gid: g["game_date"] for gid, g in games.items()}

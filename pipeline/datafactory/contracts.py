"""What every clean table must look like, and the check that holds rows to it.

A source may only publish into a table declared here. Each table says what one
row is (`grain`), which columns identify it (`key`), and which column says when
the row became public knowledge (`known_at`). `known_at` is what lets a later
training job use only what was known at the time.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

Row = dict[str, Any]

SEASON = r"\d{4}-\d{2}"
GAME_ID = r"00[1-6]\d{7}"
SEASON_TYPES = ("preseason", "regular", "all-star", "playoffs", "play-in", "cup-final")


def _is_date(v: Any) -> bool:
    try:
        return isinstance(v, str) and dt.date.fromisoformat(v).isoformat() == v
    except ValueError:
        return False


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


TYPES = {
    "str": lambda v: isinstance(v, str) and v != "",
    "int": _is_int,
    "float": lambda v: _is_int(v) or (isinstance(v, float) and math.isfinite(v)),
    "bool": lambda v: isinstance(v, bool),
    "date": _is_date,
}


@dataclass(frozen=True)
class Column:
    type: str
    required: bool = True
    low: float | None = None
    high: float | None = None
    allowed: tuple[Any, ...] | None = None
    pattern: str | None = None
    ref: str | None = None  # "games.game_id": the value must exist in that clean table

    def problem(self, value: Any) -> str | None:
        """Why this value is not acceptable, or None."""
        if value is None:
            return "missing" if self.required else None
        if not TYPES[self.type](value):
            return f"not a {self.type}"
        if self.low is not None and value < self.low:
            return f"below {self.low}"
        if self.high is not None and value > self.high:
            return f"above {self.high}"
        if self.allowed is not None and value not in self.allowed:
            return "not an allowed value"
        if self.pattern is not None and not re.fullmatch(self.pattern, value):
            return "wrong format"
        return None


DATE = Column("date")


@dataclass(frozen=True)
class Table:
    name: str
    modality: str
    grain: str
    key: tuple[str, ...]
    columns: Mapping[str, Column]
    known_at: str  # the date column that says when the row became public
    max_rejected: float = 0.01  # share of rows that may be set aside before the batch fails
    empties: bool = False  # rows leave it as the season goes on, down to none

    def __post_init__(self) -> None:
        if unknown := [c for c in (*self.key, self.known_at) if c not in self.columns]:
            raise ValueError(f"{self.name}: {unknown} are not columns")
        if self.columns[self.known_at] != DATE:
            raise ValueError(f"{self.name}: {self.known_at} must be a required date")

    @property
    def split_by_season(self) -> bool:
        """Rows of two seasons can never share a key."""
        return bool({"game_id", "season"} & set(self.key))


@dataclass
class Checked:
    good: list[Row] = field(default_factory=list)
    rejected: list[Row] = field(default_factory=list)
    duplicates: int = 0


def check_rows(table: Table, rows: Iterable[Row], refs: Mapping[str, set[Any]]) -> Checked:
    """Split rows into good and rejected. Every rejected row carries its reasons.

    `refs` maps "games.game_id" to the ids that exist. A column whose ref is
    absent from it is rejected, so a missing parent table cannot pass silently.
    """
    out = Checked()
    seen: set[tuple[Any, ...]] = set()
    for row in rows:
        why = [f"{c}: undeclared column" for c in row if c not in table.columns]
        for name, col in table.columns.items():
            value = row.get(name)
            if problem := col.problem(value):
                why.append(f"{name}: {problem}")
            elif col.ref and value is not None and value not in refs.get(col.ref, ()):
                why.append(f"{name}: not in {col.ref}")
        key = tuple(row.get(k) for k in table.key)
        if not why and key in seen:
            out.duplicates += 1
            why.append("duplicate key")
        if why:
            out.rejected.append({"why": why, "row": row})
        else:
            seen.add(key)
            out.good.append({c: row.get(c) for c in table.columns})
    return out


# --- the tables ---------------------------------------------------------------

PLAYER = Column("int", low=1)
TEAM = Column("int", low=1610612737, high=1610612766)
GAME = Column("str", pattern=GAME_ID, ref="games.game_id")
SEASON_COL = Column("str", pattern=SEASON)
SEASON_TYPE = Column("str", allowed=SEASON_TYPES)
TOTAL = Column("int", low=0)
COUNT = Column("int", low=0, high=400)
OPT_COUNT = Column("int", required=False, low=0, high=400)
TEXT = Column("str")
OPT_TEXT = Column("str", required=False)
SECONDS = Column("float", low=0, high=6000)
MARGIN = Column("int", required=False, low=-120, high=120)

BOX = dict.fromkeys(
    ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts"), COUNT
)

_TABLES = (
    Table(
        "games",
        "tabular",
        "one game",
        ("game_id",),
        {
            "game_id": Column("str", pattern=GAME_ID),
            "season": SEASON_COL,
            "season_type": SEASON_TYPE,
            "game_date": DATE,
            "home_team_id": TEAM,
            "away_team_id": TEAM,
            "home_pts": COUNT,
            "away_pts": COUNT,
        },
        known_at="game_date",
    ),
    Table(
        "unplayed_games",
        "tabular",
        "one game on the schedule that has no result yet",
        ("game_id",),
        {"game_id": Column("str", pattern=GAME_ID), "season": SEASON_COL, "game_date": DATE, "known_at": DATE},
        known_at="known_at",
        empties=True,
    ),
    Table(
        "team_seasons",
        "tabular",
        "one team in one season",
        ("team_id", "season"),
        {
            "team_id": TEAM,
            "season": SEASON_COL,
            "abbreviation": Column("str", pattern="[A-Z]{3}"),
            "name": TEXT,
            "known_at": DATE,  # 1 July, when the league year begins
        },
        known_at="known_at",
    ),
    Table(
        "roster_spots",
        "tabular",
        "one player on one team's roster in one season",
        ("player_id", "team_id", "season"),
        {
            "player_id": PLAYER,
            "team_id": TEAM,
            "season": SEASON_COL,
            "name": TEXT,
            "position": OPT_TEXT,
            "height_in": Column("int", required=False, low=60, high=96),
            "weight_lb": Column("int", required=False, low=120, high=400),
            "birth_date": Column("date", required=False),
            "years_in_nba": Column("int", required=False, low=0, high=30),
            "school": OPT_TEXT,
            "how_acquired": OPT_TEXT,
            "known_at": DATE,
        },
        known_at="known_at",
    ),
    Table(
        "player_games",
        "tabular",
        "one player in one game",
        ("game_id", "player_id"),
        {
            "game_id": GAME,
            "player_id": PLAYER,
            "team_id": TEAM,
            "game_date": DATE,
            "name": TEXT,
            "started": Column("bool"),
            "seconds": SECONDS,
            **BOX,
            "plus_minus": MARGIN,
        },
        known_at="game_date",
    ),
    Table(
        "team_games",
        "tabular",
        "one team in one game",
        ("game_id", "team_id"),
        {"game_id": GAME, "team_id": TEAM, "game_date": DATE, "is_home": Column("bool"), **BOX},
        known_at="game_date",
    ),
    Table(
        "player_season_totals",
        "tabular",
        "one player's totals in one part of one season, for all his teams",
        ("player_id", "season", "season_type"),
        {
            "player_id": PLAYER,
            "season": SEASON_COL,
            "season_type": SEASON_TYPE,
            **dict.fromkeys(("games", "started", "seconds", *BOX), TOTAL),
            "known_at": DATE,
        },
        known_at="known_at",
    ),
    Table(
        "team_season_totals",
        "tabular",
        "one team's totals in one part of one season",
        ("team_id", "season", "season_type"),
        {
            "team_id": TEAM,
            "season": SEASON_COL,
            "season_type": SEASON_TYPE,
            **dict.fromkeys(("games", "wins", *BOX, "opp_pts"), TOTAL),
            "known_at": DATE,
        },
        known_at="known_at",
    ),
    Table(
        "stints",
        "lineups",
        "one unbroken spell of one player on court",
        ("game_id", "player_id", "start_s"),
        {
            "game_id": GAME,
            "team_id": TEAM,
            "player_id": PLAYER,
            "game_date": DATE,
            "start_s": SECONDS,
            "end_s": SECONDS,
            "pts": OPT_COUNT,
            "margin": MARGIN,
        },
        known_at="game_date",
    ),
    Table(
        "pair_games",
        "lineups",
        "two teammates in one game, split by who was on court",
        ("game_id", "player_a", "player_b"),
        {
            "game_id": GAME,
            "team_id": TEAM,
            "player_a": PLAYER,
            "player_b": PLAYER,
            "game_date": DATE,
            **{f"seconds_{w}": SECONDS for w in ("both", "a_only", "b_only", "neither")},
            **{f"margin_{w}": MARGIN for w in ("both", "a_only", "b_only", "neither")},
        },
        known_at="game_date",
    ),
    Table(
        "on_off_games",
        "lineups",
        "one player in one game: his team with him on court and off it",
        ("game_id", "player_id"),
        {
            "game_id": GAME,
            "team_id": TEAM,
            "player_id": PLAYER,
            "game_date": DATE,
            **{
                f"{what}_{side}": Column("float", low=0, high=400)
                for side in ("on", "off")
                for what in ("minutes", "poss", "opp_poss", "pts", "opp_pts")
            },
        },
        known_at="game_date",
    ),
    Table(
        "shots",
        "movement",
        "one field-goal attempt",
        ("game_id", "shot_number"),
        {
            "game_id": GAME,
            "shot_number": Column("int", low=1, high=400),
            "team_id": TEAM,
            "player_id": PLAYER,
            "game_date": DATE,
            "period": Column("int", low=1, high=10),
            "clock_s": Column("float", low=0, high=720),
            "x_ft": Column("float", low=-26, high=26),
            "y_ft": Column("float", low=-6, high=90),
            "value": Column("int", allowed=(2, 3)),
            "made": Column("bool"),
            **{f"{side}_{i}": Column("int", required=False, low=1) for side in ("off", "def") for i in range(1, 6)},
            "lineup_ok": Column("bool", required=False),  # do the ten agree with `stints`? None: no stints
        },
        known_at="game_date",
    ),
    Table(
        "player_season_metrics",
        "movement",
        "one measured number for one player in one season",
        ("player_id", "season", "metric"),
        {"player_id": PLAYER, "season": SEASON_COL, "metric": TEXT, "value": Column("float"), "known_at": DATE},
        known_at="known_at",
    ),
    Table(
        "entity_links",
        "identity",
        "one outside id for one NBA player",
        ("player_id", "system", "external_id"),
        {
            "player_id": PLAYER,
            "system": Column(
                "str", allowed=("wikidata", "enwiki", "commons_image", "espn", "bbref", "birth_date", "label")
            ),
            "external_id": TEXT,
            "known_at": DATE,  # the day it was looked up: having a link tells who made the league
        },
        known_at="known_at",
    ),
    Table(
        "documents",
        "text",
        "one text about one player or one team as it read on one date",
        ("doc_id",),
        {
            "doc_id": TEXT,
            "player_id": Column("int", required=False, low=1),
            "team_id": Column("int", required=False, low=TEAM.low, high=TEAM.high),
            "season": SEASON_COL,
            "kind": Column("str", allowed=("biography", "team")),
            "title": TEXT,
            "text": Column("str"),
            "chars": Column("int", low=80, high=400_000),
            "url": Column("str", pattern=r"https://\S+"),
            "licence": TEXT,
            "written_at": DATE,
            "known_at": DATE,
        },
        known_at="known_at",
        max_rejected=0.05,
    ),
    Table(
        "images",
        "image",
        "one freely licensed picture of one player: its description, not its pixels",
        ("image_id", "player_id"),
        {
            "image_id": TEXT,
            "player_id": PLAYER,
            "title": TEXT,
            "file_url": Column("str", pattern=r"https://upload\.wikimedia\.org/\S+"),
            "page_url": Column("str", pattern=r"https://commons\.wikimedia\.org/\S+"),
            "width": Column("int", low=1),
            "height": Column("int", low=1),
            "mime": Column("str", allowed=("image/jpeg", "image/png", "image/webp", "image/tiff")),
            "sha1": Column("str", pattern="[0-9a-f]{40}"),
            "licence": Column("str", pattern=r"(CC0|Public domain|CC BY(-SA)? [\d.]+( .*)?|PDM.*|No restrictions)"),
            "author": OPT_TEXT,
            "restrictions": OPT_TEXT,  # such as "personality": the person's own rights still apply
            "taken_on": Column("date", required=False),
            "known_at": DATE,
        },
        known_at="known_at",
        max_rejected=0.15,
    ),
)

TABLES: dict[str, Table] = {t.name: t for t in _TABLES}

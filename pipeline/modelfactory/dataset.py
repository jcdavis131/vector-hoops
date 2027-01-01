"""Freeze a training set: one row per player and season, features, masks and a split.

Three origins, one shape:
  matrix  the 30-season training matrix this repository builds
  rows    a rows.jsonl made outside the repository
  lake    the data factory's season totals, read only up to a cutoff date
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from artifact_io import sha256_file
from composite_v2 import IDENTITY_FEATURES
from datafactory.contracts import BOX
from seasons import TRAIN_LAST_START_YEAR, VAL_LAST_START_YEAR, is_final

from modelfactory.store import Store, StoreError, arrays_sha256, fingerprint

if TYPE_CHECKING:
    from datafactory.lake import Lake

TRAIN, VAL, TEST = 0, 1, 2
VAL_YEARS = VAL_LAST_START_YEAR - TRAIN_LAST_START_YEAR
MIN_SECONDS = 500 * 60  # fewer minutes than this say little about a player


@dataclass(frozen=True)
class Dataset:
    id: str
    player_id: np.ndarray
    season_start: np.ndarray
    x: np.ndarray  # one column per feature, 0 where not measured
    mask: np.ndarray  # 1 where measured
    label: np.ndarray  # a style group, or -1
    name: np.ndarray
    features: list[str]
    targets: list[int]  # columns a model may be asked to predict for the next season
    train_through: int  # start year of the last training season; the two after it are validation

    @property
    def fixed_facts(self) -> list[int]:
        """Columns that hardly change in a career, such as height and draft slot. They name a player by themselves."""
        return [i for i, f in enumerate(self.features) if f in IDENTITY_FEATURES]

    @property
    def split(self) -> np.ndarray:
        """By the season a row describes, so a model never trains on a later year than it is tested on."""
        late = self.season_start > self.train_through
        return np.where(late, np.where(self.season_start > self.train_through + VAL_YEARS, TEST, VAL), TRAIN)

    def keys(self) -> list[tuple[int, int]]:
        return list(zip(self.player_id.tolist(), self.season_start.tolist(), strict=True))

    def only(self, rows: np.ndarray) -> Dataset:
        per_row = ("player_id", "season_start", "x", "mask", "label", "name")
        return replace(self, **{f: getattr(self, f)[rows] for f in per_row})

    def next_row(self) -> np.ndarray:
        """For each row, the same player's row one season later, or -1."""
        at = {k: i for i, k in enumerate(self.keys())}
        return np.array([at.get((p, s + 1), -1) for p, s in at], dtype=np.int64)


def load(store: Store, dataset_id: str) -> Dataset:
    about = store.record("datasets", dataset_id)
    return Dataset(
        dataset_id,
        **store.arrays("datasets", dataset_id, "data.npz"),
        features=about["features"],
        targets=about["targets"],
        train_through=about["train_through"],
    )


def freeze(
    store: Store,
    kind: str,
    *,
    keys: Sequence[tuple[int, int]],
    x: np.ndarray,
    mask: np.ndarray,
    label: Sequence[int],
    name: Sequence[str],
    features: list[str],
    targets: list[str],
    about: dict[str, Any],
    train_through: int = TRAIN_LAST_START_YEAR,
) -> str:
    """Save it under a name made from its content, its meaning included. The same content gives the same name."""
    if len(set(keys)) != len(keys):
        raise StoreError("a player has two rows for one season")
    x, mask = np.asarray(x, np.float32), np.asarray(mask, np.float32)
    if not np.isfinite(x[mask > 0]).all():
        raise StoreError("a measured value is not a number")
    order = np.array(sorted(range(len(keys)), key=lambda i: keys[i]))
    pairs = np.array(keys, dtype=np.int64)[order]
    arrays = {
        "player_id": pairs[:, 0],
        "season_start": pairs[:, 1],
        "x": np.where(mask > 0, x, 0)[order],
        "mask": mask[order],
        "label": np.asarray(label, np.int64)[order],
        "name": np.asarray(name, dtype=str)[order],
    }
    meaning = {"features": features, "targets": [features.index(t) for t in targets], "train_through": train_through}
    dataset_id = f"{kind}-{fingerprint([arrays_sha256(arrays), meaning])}"
    if dataset_id not in store.names("datasets"):
        record = {"kind": kind, "rows": len(keys), **meaning, **about}
        store.save("datasets", dataset_id, record, {"data.npz": arrays})
    return dataset_id


def _file(path: Path) -> dict[str, str]:
    return {"file": path.name, "sha256": sha256_file(path)}


def from_matrix(store: Store, folder: Path, train_through: int = TRAIN_LAST_START_YEAR) -> str:
    matrix, manifest = folder / "train_matrix.npz", folder / "feature_manifest.json"
    about = json.loads(manifest.read_text(encoding="utf-8"))
    with np.load(matrix, allow_pickle=False) as z:
        return freeze(
            store,
            "matrix",
            keys=[(int(p), int(s[:4])) for p, s in zip(z["player_id"], z["season"], strict=True)],
            x=z["Z"],
            mask=z["mask"],
            label=z["cluster"],
            name=z["name"],
            features=about["features"],
            targets=about["game_features"],
            train_through=train_through,
            about={
                "inputs": [_file(matrix), _file(manifest)],
                "terms": "Unresolved: part of it comes from Basketball-Reference, whose terms bar training AI models.",
            },
        )


def from_rows(store: Store, path: Path, train_through: int = TRAIN_LAST_START_YEAR) -> str:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    game = [f"game_{i}" for i in range(len(rows[0]["v14"]))]
    extra = ("total_min_real", "mpg_real", "gp_real", "position", "salary")
    scale = {"total_min_real": lambda v: np.log1p(v) / 8, "mpg_real": lambda v: v / 48, "gp_real": lambda v: v / 82}
    scale |= {"position": lambda v: v / 5, "salary": lambda v: np.clip(v, -3, 3) / 3}
    x = [[*np.clip(r["v14"], -4, 4), *(scale[c](r[c]) if r[c] is not None else 0 for c in extra)] for r in rows]
    mask = [[*(1 for _ in game), *(r[c] is not None for c in extra)] for r in rows]
    return freeze(
        store,
        "rows",
        keys=[(r["player_id"], r["season_start"]) for r in rows],
        x=np.array(x),
        mask=np.array(mask),
        label=[int(r["clusters"]["game14"].rsplit(".", 1)[-1]) for r in rows],
        name=[r["name"] for r in rows],
        features=[*game, *extra],
        targets=game,
        train_through=train_through,
        about={
            "inputs": [_file(path)],
            "row_keys": {str(r["row_id"]): [r["player_id"], r["season_start"]] for r in rows},
            "terms": "Unresolved: made outside the repository, with Basketball-Reference minutes and salaries.",
        },
    )


def from_lake(store: Store, lake: Lake, before: str, train_through: int = TRAIN_LAST_START_YEAR) -> str:
    """Regular-season rates per 36 minutes, in units of that season's own spread.

    A season enters only once it is over. That is asked twice: on the cutoff date, and on
    the day its totals were built, since a batch nobody refreshed may stop halfway.
    """
    ended = {
        m["batch"]
        for m in lake.published("player_season_totals")
        if all(is_final(m["batch"], dt.date.fromisoformat(day[:10])) for day in (before, m["built_at"]))
    }
    rows = [
        r
        for r in lake.known_before("player_season_totals", before)
        if r["season_type"] == "regular" and r["season"] in ended and r["seconds"] >= MIN_SECONDS
    ]
    if not rows:
        raise StoreError(f"the lake has no finished season before {before}")
    names = {p["player_id"]: p["name"] for p in lake.known_before("player_games", before)}
    features = list(BOX)
    x = np.array([[r[c] * 36 * 60 / r["seconds"] for c in features] for r in rows])
    season = np.array([int(r["season"][:4]) for r in rows])
    for s in np.unique(season):
        of = season == s
        x[of] = np.clip((x[of] - x[of].mean(0)) / np.maximum(x[of].std(0), 1e-6), -4, 4)
    parents = {
        f"{m['source']}/{m['batch']}/{t}": m["tables"][t]["sha256"]
        for t in ("player_season_totals", "player_games")
        for m in lake.published(t)
    }
    return freeze(
        store,
        "lake",
        keys=[(r["player_id"], int(r["season"][:4])) for r in rows],
        x=x,
        mask=np.ones_like(x),
        label=[-1] * len(rows),
        name=[names.get(r["player_id"], "") for r in rows],
        features=features,
        targets=features,
        train_through=train_through,
        about={"before": before, "parents": parents, "terms": "See datafactory/policy.json."},
    )

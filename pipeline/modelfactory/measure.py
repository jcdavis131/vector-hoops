"""How good an embedding is: does it find the same player a season later?

For each player and season, every player of the next season is ranked by cosine
similarity. The rank of the player themselves is the result. Ties count against
the model, so a collapsed embedding scores nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from modelfactory.dataset import Dataset


MAIN = "mrr"  # decided before any run: it uses every rank, so it is steadier than top1


def unit(e: np.ndarray) -> np.ndarray:
    return e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-12)


def queries(data: Dataset, split: int) -> np.ndarray:
    """Rows of this split whose player has a next season."""
    return np.flatnonzero((data.split == split) & (data.next_row() >= 0))


def ranks(e: np.ndarray, data: Dataset, split: int) -> np.ndarray:
    """0 is a perfect answer. One value per query, in row order."""
    e, after = unit(e), data.next_row()
    out = np.empty(len(data.player_id), dtype=np.int64)
    asked = queries(data, split)
    for season in np.unique(data.season_start[asked]):
        q = asked[data.season_start[asked] == season]
        pool = np.flatnonzero(data.season_start == season + 1)
        close = e[q] @ e[pool].T
        # Read the player's own score from the same product: computed apart, it rounds differently.
        row = np.arange(len(q))
        own = close[row, np.searchsorted(pool, after[q])].copy()
        out[q] = (close >= own[:, None]).sum(1) - 1
    return out[asked]


def scores(rank: np.ndarray) -> dict[str, np.ndarray]:
    """Per query, so two models can be compared question by question."""
    return {"mrr": 1 / (1 + rank), "top1": (rank == 0) * 1.0, "top5": (rank < 5) * 1.0}


def summary(rank: np.ndarray) -> dict[str, float]:
    return (
        {"n": len(rank), **{k: round(float(v.mean()), 4) for k, v in scores(rank).items()}} if len(rank) else {"n": 0}
    )


def mean_scores(rank_by_seed: list[np.ndarray]) -> dict[str, np.ndarray]:
    """Each question's score averaged over seeds."""
    each = [scores(r) for r in rank_by_seed]
    return {k: np.mean([s[k] for s in each], axis=0) for k in each[0]}


def difference(
    ours: Mapping[str, np.ndarray], theirs: Mapping[str, np.ndarray], player: np.ndarray, *, draws: int = 4000
) -> dict[str, dict[str, float]]:
    """Ours minus theirs with a 95% interval.

    Whole players are redrawn, not rows, because one player's seasons are alike.
    """
    _, who = np.unique(player, return_inverse=True)
    n = who.max() + 1
    weight = np.random.default_rng(0).multinomial(n, np.full(n, 1 / n), size=draws)
    asked = weight @ np.bincount(who, minlength=n)
    out = {}
    for name in ours:
        gap = ours[name] - theirs[name]
        spread = (weight @ np.bincount(who, weights=gap, minlength=n)) / asked
        low, high = np.quantile(spread, (0.025, 0.975))
        out[name] = {"by": round(float(gap.mean()), 4), "low": round(float(low), 4), "high": round(float(high), 4)}
    return out

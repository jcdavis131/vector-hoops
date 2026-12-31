"""How good an embedding is: does it find the same player a season later?

For each player and season, every player of the next season is ranked by cosine
similarity. The rank of the player themselves is the result. Ties count against
the model, so a collapsed embedding scores nothing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from modelfactory.dataset import Dataset


TIE = 1e-6  # equal rows can differ this much inside one matrix product
# How many standard errors a 95% interval needs when the error itself comes from few seeds
# (Student's t), for 1, 2, 3... degrees of freedom. The last one stands for all beyond it.
STUDENT = (12.71, 4.30, 3.18, 2.78, 2.57, 2.45, 2.36, 2.31, 2.26, 2.23)
MAIN = "mrr"  # decided before any run: it uses every rank, so it is steadier than top1


def unit(e: np.ndarray) -> np.ndarray:
    return e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-12)


def queries(data: Dataset, split: int) -> np.ndarray:
    """Rows whose answer, the same player a season later, lies in this split."""
    after = data.next_row()
    return np.flatnonzero((after >= 0) & (data.split[after] == split))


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
        out[q] = (close >= own[:, None] - TIE).sum(1) - 1
    return out[asked]


def scores(rank: np.ndarray) -> dict[str, np.ndarray]:
    """Per query, so two models can be compared question by question."""
    return {"mrr": 1 / (1 + rank), "top1": (rank == 0) * 1.0, "top5": (rank < 5) * 1.0}


def summary(rank: np.ndarray) -> dict[str, float]:
    return (
        {"n": len(rank), **{k: round(float(v.mean()), 4) for k, v in scores(rank).items()}} if len(rank) else {"n": 0}
    )


def luck(ours: Sequence[np.ndarray], theirs: Sequence[np.ndarray] | None, name: str) -> float | None:
    """How far apart two averaged maps can score because of their seeds alone (95%).

    Takes each side's ranks by seed, or None for an opponent that has no seeds because it was
    not trained. A side whose seeds are unknown is taken to vary like the other one. None if
    both are unknown.
    """
    sides = [ours] if theirs is None else [ours, theirs]
    each = [np.array([scores(r)[name].mean() for r in side]) for side in sides if len(side) > 1]
    if not each:
        return None
    free = sum(len(e) - 1 for e in each)
    variance = sum(((e - e.mean()) ** 2).sum() for e in each) / free
    error = variance * sum(1 / max(len(side), min(map(len, each))) for side in sides)
    return STUDENT[min(free, len(STUDENT)) - 1] * float(np.sqrt(error))


def difference(
    ours: Mapping[str, np.ndarray],
    theirs: Mapping[str, np.ndarray],
    player: np.ndarray,
    by_luck: Mapping[str, float],
    draws: int = 4000,
) -> dict[str, dict[str, float]]:
    """Ours minus theirs with a 95% interval.

    Whole players are redrawn, not rows, because one player's seasons are alike.
    `by_luck` is what seeds alone may add, from `luck`; it widens the interval.
    """
    _, who = np.unique(player, return_inverse=True)
    n = who.max() + 1
    weight = np.random.default_rng(0).multinomial(n, np.full(n, 1 / n), size=draws)
    asked = weight @ np.bincount(who, minlength=n)
    out = {}
    for name in ours:
        gap = ours[name] - theirs[name]
        spread = (weight @ np.bincount(who, weights=gap, minlength=n)) / asked
        by = gap.mean()
        low, high = (
            by + side * np.hypot(q - by, by_luck[name])
            for side, q in zip((-1, 1), np.quantile(spread, (0.025, 0.975)), strict=True)
        )
        out[name] = {"by": round(float(by), 4), "low": round(float(low), 4), "high": round(float(high), 4)}
    return out

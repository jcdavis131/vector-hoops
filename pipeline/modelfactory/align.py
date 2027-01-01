"""How two embeddings differ once their arbitrary axes are lined up.

Two trainings of one model give maps that are turned and mirrored against each
other. Orthogonal Procrustes finds the best turn. It is fitted on the training
seasons and measured on later ones, so it cannot flatter itself. Two measures
that need no turn, linear CKA and shared neighbours, guard against a bad fit.

A distance means nothing alone. Read it between `chance` (rows shuffled) and
`seeds` (one model trained twice).
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import combinations
from typing import Any

import numpy as np

from modelfactory.measure import unit

NEIGHBOURS = 10


def pad(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Give the narrower map empty axes, so maps of different widths can be compared."""
    wide = max(a.shape[1], b.shape[1])
    return tuple(np.pad(e.astype(np.float64), ((0, 0), (0, wide - e.shape[1]))) for e in (a, b))


def turn(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The rotation or mirroring Q that brings a @ Q closest to b."""
    u, _, vt = np.linalg.svd(a.T @ b)
    return u @ vt


def procrustes(a: np.ndarray, b: np.ndarray, fit: np.ndarray, held: np.ndarray) -> tuple[float, np.ndarray]:
    """Unexplained share of b on the held rows (0 is identical), and each held row's own distance."""
    a, b = pad(a, b)
    ca, cb = a[fit].mean(0), b[fit].mean(0)
    fa, fb = a[fit] - ca, b[fit] - cb
    q = turn(fa, fb)
    size = float(((fa @ q) * fb).sum() / (fa**2).sum())
    off = size * (a[held] - ca) @ q - (b[held] - cb)
    return float((off**2).sum() / ((b[held] - cb) ** 2).sum()), np.linalg.norm(off, axis=1)


def cka(a: np.ndarray, b: np.ndarray) -> float:
    """Linear centred kernel alignment: 1 when one map is a turned, resized copy of the other."""
    a, b = a - a.mean(0), b - b.mean(0)
    return float(np.linalg.norm(a.T @ b) ** 2 / (np.linalg.norm(a.T @ a) * np.linalg.norm(b.T @ b)))


def shared_neighbours(a: np.ndarray, b: np.ndarray, k: int = NEIGHBOURS) -> float:
    """Mean share of each row's k nearest rows that both maps agree on."""

    def nearest(e: np.ndarray) -> np.ndarray:
        close = unit(e) @ unit(e).T
        np.fill_diagonal(close, -np.inf)
        return np.argpartition(-close, k, axis=1)[:, :k]

    na, nb = nearest(a), nearest(b)
    return float(np.mean([len(np.intersect1d(x, y)) / k for x, y in zip(na, nb, strict=True)]))


def distances(a: np.ndarray, b: np.ndarray, fit: np.ndarray, held: np.ndarray) -> dict[str, float]:
    return {
        "procrustes": round(procrustes(a, b, fit, held)[0], 4),
        "cka": round(cka(a[held], b[held]), 4),
        "neighbours": round(shared_neighbours(a[held], b[held]), 4),
    }


def average(seeds: Sequence[np.ndarray], rounds: int = 10) -> np.ndarray:
    """The seeds' common map (generalised Procrustes): turn each onto the mean, average, repeat."""
    middle = seeds[0].astype(np.float64)
    for _ in range(rounds):
        middle = np.mean([e @ turn(e.astype(np.float64), middle) for e in seeds], axis=0)
    return unit(middle).astype(np.float32)


def _middle(found: list[dict[str, float]]) -> dict[str, float] | None:
    return {k: round(float(np.median([f[k] for f in found])), 4) for k in found[0]} if found else None


def compare(
    ours: Sequence[np.ndarray], theirs: Sequence[np.ndarray], fit: np.ndarray, held: np.ndarray
) -> dict[str, Any]:
    """Seeds of one run against seeds of another, beside what seeds alone and chance would give."""
    shuffled = np.random.default_rng(0).permutation(len(ours[0]))
    return {
        "between": _middle([distances(a, b, fit, held) for a in ours for b in theirs]),
        "seeds": _middle([distances(a, b, fit, held) for run in (ours, theirs) for a, b in combinations(run, 2)]),
        "chance": distances(ours[0], ours[0][shuffled], fit, held),
    }

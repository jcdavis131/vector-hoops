"""The one model family so far: multi-head attention over a player-season's statistics.

Each statistic is a token. Attention mixes them into one summary, which becomes
the embedding and also predicts the player's next season. Trained to place a
player near themselves a year later, and optionally near players of their style.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, fields
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from torch import Tensor, nn

from modelfactory.dataset import TRAIN, Dataset

NEVER = -1e9


@dataclass(frozen=True)
class Recipe:
    epochs: int
    width: int = 128
    heads: int = 4
    layers: int = 2
    widen: int = 2  # the feed-forward layer, in multiples of `width`
    out: int = 64
    dropout: float = 0.05
    rate: float = 3e-4
    decay: float = 1e-4
    batch: int = 512
    sharpness: float = 0.04  # softmax temperature: lower punishes near misses harder
    style: float = 0.0  # weight of "same style group is close"
    spread: float = 0.0  # weight of "do not collapse"
    next_season: float = 0.0  # weight of predicting next season's statistics

    @classmethod
    def read(cls, given: dict[str, Any]) -> Recipe:
        if unknown := given.keys() - {f.name for f in fields(cls)}:
            raise ValueError(f"a recipe has no setting called {', '.join(sorted(unknown))}")
        recipe = cls(**given)
        if recipe.width % recipe.heads:
            raise ValueError(f"width {recipe.width} does not divide into {recipe.heads} heads")
        return recipe


class Net(nn.Module):
    def __init__(self, features: int, targets: int, r: Recipe) -> None:
        super().__init__()
        self.value = nn.Parameter(torch.randn(features, r.width) * 0.1)
        self.known = nn.Parameter(torch.randn(features, r.width) * 0.02)
        self.which = nn.Parameter(torch.randn(features, r.width) * 0.02)
        self.token = nn.Sequential(nn.GELU(), nn.Dropout(r.dropout), nn.Linear(r.width, r.width))
        self.ask = nn.Parameter(torch.randn(1, 1, r.width) * 0.02)
        layer = nn.TransformerEncoderLayer(
            r.width, r.heads, r.width * r.widen, r.dropout, batch_first=True, norm_first=True
        )
        self.mix = nn.TransformerEncoder(layer, r.layers, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(r.width)
        self.embed = nn.Linear(r.width, r.out)
        self.foresee = nn.Linear(r.width, targets)

    def forward(self, x: Tensor, mask: Tensor) -> tuple[Tensor, Tensor]:
        tokens = self.token(x[..., None] * self.value + mask[..., None] * self.known + self.which)
        seen = self.norm(self.mix(torch.cat([self.ask.expand(len(x), -1, -1), tokens], 1))[:, 0])
        return F.normalize(self.embed(seen), dim=-1), self.foresee(seen)


def find_next(now: Tensor, later: Tensor, player: Tensor, sharpness: float) -> Tensor:
    """Each player should be closest to themselves a year later. Their other seasons are not wrong answers."""
    itself = torch.eye(len(now), dtype=torch.bool, device=now.device)
    close = (now @ later.T / sharpness).masked_fill((player[:, None] == player[None]) & ~itself, NEVER)
    answer = torch.arange(len(now), device=now.device)
    return (F.cross_entropy(close, answer) + F.cross_entropy(close.T, answer)) / 2


def same_style(e: Tensor, label: Tensor, sharpness: float) -> Tensor:
    itself = torch.eye(len(e), dtype=torch.bool, device=e.device)
    alike = (label[:, None] == label[None]) & ~itself & (label[:, None] >= 0)
    share = F.log_softmax((e @ e.T / sharpness).masked_fill(itself, NEVER), 1)
    return -((share * alike).sum(1) / alike.sum(1).clamp(min=1)).mean()


def foresight(guess: Tensor, truth: Tensor, known: Tensor) -> Tensor:
    """Error predicting next season, over what was measured."""
    miss = F.smooth_l1_loss(guess, truth, reduction="none") * known
    return miss.sum() / known.sum().clamp(min=1)


def _pieces(n: int, size: int) -> Iterator[slice]:
    return (slice(i, i + size) for i in range(0, n, size))


def fit(data: Dataset, recipe: Recipe, seed: int, device: str) -> dict[str, np.ndarray]:
    """Train on pairs of seasons that both lie in the training years. Returns arrays only."""
    torch.manual_seed(seed)
    shuffle = np.random.default_rng(seed)
    x, mask, player, label = (
        torch.as_tensor(a, device=device) for a in (data.x, data.mask, data.player_id, data.label)
    )
    after, split = data.next_row(), data.split
    first = np.flatnonzero((after >= 0) & (split == TRAIN))
    first = first[split[after[first]] == TRAIN]
    if len(first) < 2:
        raise ValueError(f"{data.id} has {len(first)} pairs of training seasons; a model needs more seasons")
    net = Net(x.shape[1], len(data.targets), recipe).to(device)
    adam = torch.optim.AdamW(net.parameters(), recipe.rate, weight_decay=recipe.decay)
    slower = torch.optim.lr_scheduler.CosineAnnealingLR(adam, recipe.epochs)
    for _ in range(recipe.epochs):
        net.train()
        order = shuffle.permutation(first)
        for piece in _pieces(len(order), recipe.batch):
            a = torch.as_tensor(order[piece], device=device)
            b = torch.as_tensor(after[order[piece]], device=device)
            ea, guess = net(x[a], mask[a])
            eb, _ = net(x[b], mask[b])
            loss = find_next(ea, eb, player[a], recipe.sharpness)
            if recipe.style:
                loss = loss + recipe.style * same_style(ea, label[a], recipe.sharpness)
            if recipe.spread and len(a) > 1:
                loss = loss + recipe.spread * (F.relu(1 - ea.std(0)).mean() + F.relu(1 - eb.std(0)).mean())
            if recipe.next_season:
                truth, known = x[b][:, data.targets], mask[b][:, data.targets]
                loss = loss + recipe.next_season * foresight(guess, truth, known)
            adam.zero_grad()
            loss.backward()
            adam.step()
        slower.step()
    if not np.isfinite(loss.item()):
        raise ValueError("training diverged: the loss is not a number")
    return {
        **encode(net, data, device),
        **{f"net.{k}": v.cpu().numpy() for k, v in net.state_dict().items()},
    }


def encode(net: Net, data: Dataset, device: str) -> dict[str, np.ndarray]:
    """The embedding and next-season prediction of every row."""
    net.eval()
    with torch.no_grad():
        parts = [
            net(torch.as_tensor(data.x[p], device=device), torch.as_tensor(data.mask[p], device=device))
            for p in _pieces(len(data.x), 512)
        ]
    embedding, guess = (torch.cat(side).cpu().numpy() for side in zip(*parts, strict=True))
    return {"embedding": embedding, "next_season": guess}


def restore(saved: dict[str, np.ndarray], data: Dataset, recipe: Recipe) -> Net:
    """The trained network, from the arrays `fit` returned."""
    net = Net(len(data.features), len(data.targets), recipe)
    net.load_state_dict({k[4:]: torch.as_tensor(v) for k, v in saved.items() if k.startswith("net.")})
    return net

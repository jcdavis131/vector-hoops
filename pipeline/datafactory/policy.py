"""Who allowed what. Read from policy.json, which only the owner's decision changes.

planned   known about, no pipeline yet
pilot     may fetch the listed batches, up to a size limit
approved  may fetch any batch, up to a size limit for each
blocked   may not run; `why` says what is in the way
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

POLICY = Path(__file__).with_name("policy.json")
STATES = ("planned", "pilot", "approved", "blocked")


class NotAllowedError(Exception):
    """The owner has not allowed this run."""


@dataclass(frozen=True)
class Rule:
    name: str
    state: str
    modality: str
    why: str
    terms: str
    terms_url: str
    max_mb: float = 0
    batches: tuple[str, ...] = ()
    decided_by: str = ""
    decided_on: str = ""

    def __post_init__(self) -> None:
        if self.state not in STATES:
            raise ValueError(f"policy.json: {self.name} has unknown state {self.state!r}")
        if self.state == "approved" and not (self.decided_by and self.decided_on):
            raise ValueError(f"policy.json: {self.name} is approved but does not say by whom and when")
        if self.state in ("pilot", "approved") and self.max_mb <= 0:
            raise ValueError(f"policy.json: {self.name} needs a size limit")

    def allow(self, batch: str) -> int:
        """The byte limit for this batch, or NotAllowedError."""
        if self.state in ("planned", "blocked"):
            raise NotAllowedError(f"{self.name} is {self.state}: {self.why}")
        if self.state == "pilot" and batch not in self.batches:
            raise NotAllowedError(
                f"{self.name} is a pilot limited to {', '.join(self.batches)}; {batch} needs approval"
            )
        return int(self.max_mb * 1_000_000)


def load_policy(path: Path = POLICY) -> dict[str, Rule]:
    raw = json.loads(path.read_text(encoding="utf-8"))["sources"]
    return {n: Rule(name=n, **{**r, "batches": tuple(r.get("batches", ()))}) for n, r in raw.items()}

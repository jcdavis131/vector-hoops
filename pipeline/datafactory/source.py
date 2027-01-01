"""What a source module provides, and the job object it works through.

A source module in datafactory/sources/ defines one SOURCE. It says where the
bytes come from (`fetch`), how they become rows (`parse`) and how the rows are
compared with something independent (`checks`). It never writes a file, never
opens a connection and never decides whether it may run: the runner does.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import pkgutil
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ingest import FetchError, ttl_hours
from seasons import is_final

from datafactory.contracts import SEASON, TABLES, Row

if TYPE_CHECKING:
    from datafactory.lake import Lake
    from datafactory.net import Client

SHARED = "_shared"  # raw folder for files that serve every batch of a source


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def share_check(name: str, agree: int, total: int, at_least: float, *, few: int = 0) -> Check:
    """Passes when enough comparisons agree. Nothing to compare is a failure.

    Up to `few` that disagree are let through, for a season so young that they are a large share.
    """
    share = agree / total if total else 0.0
    return Check(
        name,
        total > 0 and (share >= at_least or total - agree <= few),
        f"{agree:,} of {total:,} agree ({share:.2%}, need {at_least:.1%})",
    )


class ChecksumError(FetchError):
    """A download is not the file its publisher listed."""


@dataclass
class Job:
    """One source, one batch, one run."""

    source: Source
    batch: str
    lake: Lake
    client: Client | None  # None: offline, use only what is already on disk
    refresh: bool = False
    inputs: list[dict[str, Any]] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)
    used: dict[str, str] = field(default_factory=dict)

    def fetch(
        self,
        name: str,
        url: str,
        params: dict[str, Any] | None = None,
        *,
        sha256: str | None = None,
        shared: bool = False,
        max_age_h: float | None = None,
        refuse: Callable[[bytes], str | None] = lambda data: None,
    ) -> bytes:
        """The file's bytes, from disk when still good, else downloaded and receipted.

        Bytes that are empty, that differ from the publisher's checksum or that
        `refuse` gives a reason against are never saved.
        """
        path = self.lake.raw_path(self.source.name, SHARED if shared else self.batch, name)
        receipt = self.lake.receipt(path)
        if receipt and (receipt["url"], receipt.get("params")) != (url, params or {}):
            receipt = None  # the answer to another question
        if receipt is None or (self.client is not None and self._stale(receipt, sha256, max_age_h)):
            if self.client is None:
                raise FetchError(f"{self.source.name}/{self.batch}: {name} is not on disk and this run is offline")
            data = self.client.get(url, params)
            if not data:
                raise FetchError(f"{url}: empty reply")
            if sha256 and hashlib.sha256(data).hexdigest() != sha256:
                raise ChecksumError(f"{name}: does not match the checksum its publisher lists")
            if reason := refuse(data):
                raise FetchError(f"{url}: {reason}")
            receipt = self.lake.save_raw(path, data, url=url, params=params or {})
        self.inputs.append({"file": name, **{k: receipt[k] for k in ("url", "sha256", "bytes", "fetched_at")}})
        return path.read_bytes()

    def fetched_on(self, name: str) -> str:
        """The date a file of this run was downloaded."""
        return next(i["fetched_at"][:10] for i in self.inputs if i["file"] == name)

    def _stale(self, receipt: dict[str, Any], sha256: str | None, max_age_h: float | None) -> bool:
        if self.refresh:
            return True
        if sha256:  # the publisher's checksum says exactly whether it changed
            return receipt["sha256"] != sha256
        if max_age_h is None:
            if not re.fullmatch(SEASON, self.batch) or is_final(self.batch):
                return False
            max_age_h = ttl_hours()
        fetched = dt.datetime.strptime(receipt["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
        return dt.datetime.now(dt.UTC) - fetched > dt.timedelta(hours=max_age_h)

    def read_local(self, path: Path) -> bytes:
        """A file already in this repository, recorded as an input like any download."""
        from artifact_io import sha256_file

        if not path.exists():
            raise FetchError(f"{path.name} is not in the repository")
        self.inputs.append({"file": path.name, "url": "repository", "sha256": sha256_file(path)})
        return path.read_bytes()

    def rows(self, table: str, batch: str | None = None, *, optional: bool = False) -> list[Row]:
        """Published rows of a parent table, for this batch unless another is named ("*" is every batch)."""
        if table not in self.source.needs:
            raise ValueError(f"{self.source.name} reads {table} without listing it in `needs`")
        batch = None if batch == "*" else batch or self.batch
        parents = self.lake.published(table, batch=batch)
        if not parents and not optional:
            raise FetchError(f"{table} {batch or ''} is not published yet; run the source that fills it first")
        self.used |= {f"{m['source']}/{m['batch']}/{table}": m["tables"][table]["sha256"] for m in parents}
        return list(self.lake.rows(table, batch=batch))

    def skip(self, reason: str) -> None:
        """Count a row left out on purpose, so the manifest says so."""
        self.skipped[reason] += 1


Parsed = Mapping[str, Iterable[Row]]


@dataclass(frozen=True)
class Source:
    name: str
    title: str
    tables: tuple[str, ...]
    parse: Callable[[Job], Parsed]
    checks: Callable[[Job, Mapping[str, list[Row]]], list[Check]]
    needs: tuple[str, ...] = ()
    batch_pattern: str = SEASON
    first_season: str = "1996-97"  # nothing exists before it

    def __post_init__(self) -> None:
        if unknown := [t for t in (*self.tables, *self.needs) if t not in TABLES]:
            raise ValueError(f"{self.name}: no contract for {unknown}")


def load_sources() -> dict[str, Source]:
    """Every source module, parents before the sources that need them."""
    from datafactory import sources as package

    found: dict[str, Source] = {}
    for info in pkgutil.iter_modules(package.__path__):
        source = importlib.import_module(f"{package.__name__}.{info.name}").SOURCE
        if source.name != info.name:
            raise ValueError(f"sources/{info.name}.py names itself {source.name!r}")
        for table in source.tables:
            if TABLES[table].split_by_season and any(table in s.tables for s in found.values()):
                raise ValueError(f"two sources fill {table}")
        found[source.name] = source
    return _parents_first(found)


def _parents_first(sources: dict[str, Source]) -> dict[str, Source]:
    ordered: dict[str, Source] = {}
    waiting = dict(sorted(sources.items()))
    while waiting:
        unmet = {t for s in waiting.values() for t in s.tables}
        ready = [n for n, s in waiting.items() if not unmet.intersection(set(s.needs) - set(s.tables))]
        if not ready:
            raise ValueError(f"sources need each other in a circle: {sorted(waiting)}")
        for name in ready:
            ordered[name] = waiting.pop(name)
    return ordered

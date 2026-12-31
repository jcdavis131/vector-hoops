"""Take one batch through the line: allow, fetch, parse, check, publish.

Nothing is published unless every table and every check of the batch passes.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ingest import FetchError

from datafactory import contracts
from datafactory.contracts import TABLES, Row, Table, check_rows
from datafactory.lake import Lake, now
from datafactory.net import Client
from datafactory.policy import NotAllowedError, Rule
from datafactory.source import Check, Job, Source

OK, CHECK_FAILED, FETCH_FAILED, NOT_ALLOWED = 0, 1, 2, 3
MAX_SHRINK = 0.05


@dataclass
class Outcome:
    source: str
    batch: str
    code: int = OK
    message: str = ""
    checks: list[Check] = field(default_factory=list)
    published: dict[str, int] = field(default_factory=dict)
    rejected: dict[str, dict[str, int]] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    downloaded_bytes: int = 0

    def record(self) -> dict[str, Any]:
        return asdict(self)


def code_version(source: Source) -> str:
    """Changes when the parser or the contracts do, so stale tables can be found."""
    digest = hashlib.sha256()
    for path in (Path(contracts.__file__), Path(contracts.__file__).with_name("sources") / f"{source.name}.py"):
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") if path.exists() else b"")
    return digest.hexdigest()[:16]


def run_batch(
    source: Source,
    batch: str,
    lake: Lake,
    rule: Rule | None,
    *,
    offline: bool = False,
    refresh: bool = False,
    accept_shrink: bool = False,
    client: Client | None = None,
) -> Outcome:
    out = Outcome(source.name, batch)
    limit = 0
    try:
        if rule is None:
            raise NotAllowedError(f"{source.name} has no entry in policy.json")
        limit = rule.allow(batch)
        job = Job(source, batch, lake, None if offline else client or Client(limit), refresh)
        parsed = {name: list(rows) for name, rows in source.parse(job).items()}
        good = _check_tables(job, parsed, out, accept_shrink)
        if all(c.ok for c in out.checks):
            out.checks += source.checks(job, good)
        out.skipped = dict(job.skipped)
        if job.client is not None:
            out.downloaded_bytes = limit - job.client.left if client is None else 0
    except NotAllowedError as e:
        out.code, out.message = NOT_ALLOWED, str(e)
        return out
    except FetchError as e:
        out.code, out.message = FETCH_FAILED, str(e)
        return out
    if failed := [c.name for c in out.checks if not c.ok]:
        out.code, out.message = CHECK_FAILED, f"nothing published; failed: {', '.join(failed)}"
        return out
    about = {
        "built_at": now(),
        "code": code_version(source),
        "inputs": job.inputs,
        "parents": job.used,
        "skipped": out.skipped,
        "terms": rule.terms_url,
        "checks": [asdict(c) for c in out.checks],
    }
    for name, rows in good.items():
        lake.publish(TABLES[name], source.name, batch, rows, {**about, "rejected": out.rejected.get(name, {})})
        out.published[name] = len(rows)
    return out


def _check_tables(job: Job, parsed: Mapping[str, list[Row]], out: Outcome, accept_shrink: bool) -> dict[str, list[Row]]:
    source, good = job.source, {}
    if set(parsed) != set(source.tables):
        raise ValueError(f"{source.name} promised {source.tables} but returned {tuple(parsed)}")
    for name, rows in parsed.items():
        table = TABLES[name]
        checked = check_rows(table, rows, _refs(table, job.lake, parsed))
        job.lake.set_aside(name, source.name, job.batch, checked.rejected)
        good[name] = checked.good
        out.rejected[name] = dict(Counter(why for r in checked.rejected for why in r["why"]).most_common(10))
        out.checks += _table_checks(table, checked, job, accept_shrink)
    return good


def _refs(table: Table, lake: Lake, parsed: Mapping[str, list[Row]]) -> dict[str, set[Any]]:
    refs: dict[str, set[Any]] = {}
    for ref in {c.ref for c in table.columns.values() if c.ref}:
        parent, column = ref.split(".")
        rows = parsed[parent] if parent in parsed else lake.rows(parent)
        refs[ref] = {r.get(column) for r in rows}
    return refs


def _table_checks(table: Table, checked: contracts.Checked, job: Job, accept_shrink: bool) -> list[Check]:
    kept, rejected = len(checked.good), len(checked.rejected)
    share = rejected / (kept + rejected) if kept + rejected else 0.0
    checks = [
        Check(f"{table.name}: has rows", kept > 0, f"{kept:,} rows"),
        Check(
            f"{table.name}: few rejected",
            share <= table.max_rejected,
            f"{rejected:,} rejected ({share:.2%}, limit {table.max_rejected:.0%})",
        ),
        Check(f"{table.name}: no duplicates", checked.duplicates == 0, f"{checked.duplicates:,} repeated keys"),
    ]
    before = job.lake.manifest(table.name, job.source.name, job.batch)
    if before and not accept_shrink:
        floor = before["rows"] * (1 - MAX_SHRINK)
        checks.append(Check(f"{table.name}: not shrunk", kept >= floor, f"{kept:,} rows, was {before['rows']:,}"))
    return checks

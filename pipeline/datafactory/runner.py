"""Take one batch through the line: allow, fetch, parse, check, publish.

Nothing is published unless every table and every check of the batch passes.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import traceback
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ingest import FetchError
from seasons import season_label

from datafactory import contracts
from datafactory.contracts import TABLES, Row, Table, check_rows
from datafactory.lake import Lake, now
from datafactory.net import Client
from datafactory.policy import NotAllowedError, Rule
from datafactory.source import Check, Job, Source

OK, CHECK_FAILED, FETCH_FAILED, NOT_ALLOWED, BROKEN = 0, 1, 2, 3, 4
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


PARSING = ("contracts", "releases", "wikipedia", "wikitext")


def code_version(source: Source) -> str:
    """Changes when the parser, its helpers or the contracts do, so stale tables can be found."""
    digest = hashlib.sha256()
    folder = Path(contracts.__file__).parent
    for path in (*(folder / f"{name}.py" for name in PARSING), folder / "sources" / f"{source.name}.py"):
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
    job = Job(source, batch, lake, None, refresh)
    try:
        if rule is None:
            raise NotAllowedError(f"{source.name} has no entry in policy.json")
        limit = rule.allow(batch)
        _exists(source, batch)
        job.client = None if offline else client or Client(limit)
        before = job.client.left if job.client else 0
        try:
            parsed = {name: list(rows) for name, rows in source.parse(job).items()}
        finally:
            out.downloaded_bytes = before - job.client.left if job.client else 0
        _judge(job, parsed, out, accept_shrink, rule)
    except NotAllowedError as e:
        out.code, out.message = NOT_ALLOWED, str(e)
    except FetchError as e:
        out.code, out.message = FETCH_FAILED, str(e)
    except Exception as e:  # noqa: BLE001 - one broken batch must not stop the others
        at = traceback.extract_tb(e.__traceback__)[-1]
        out.code = BROKEN
        out.message = f"nothing published; {type(e).__name__}: {e} ({Path(at.filename).name}:{at.lineno})"
    return out


def newest_season(today: dt.date | None = None) -> str:
    """The newest season there may be files of. By the calendar: a season's files appear from September. seasons.LAST_SEASON is the training matrix's own limit."""
    today = today or dt.datetime.now(dt.UTC).date()
    return season_label(today.year - (today.month < 9))


def current_season(today: dt.date | None = None) -> str:
    """The season a nightly job keeps up: the old one until 1 November.

    In September and October the new one has too few games for the checks to mean anything. Its
    files hold the whole season so far, so nothing is lost by starting then.
    """
    today = today or dt.datetime.now(dt.UTC).date()
    return season_label(today.year - (today.month < 11))


def _exists(source: Source, batch: str) -> None:
    """Refuse a season that never was, and one from before the source began."""
    if not batch:
        raise NotAllowedError(f"say which batch of {source.name} to run")
    season = batch[:7]
    if season[0].isdigit():
        if season_label(int(season[:4])) != season or season > newest_season():
            raise NotAllowedError(f"there is no season {season} yet")
        if season < source.first_season:
            raise NotAllowedError(f"{source.name} has nothing before {source.first_season}")


def _judge(job: Job, parsed: Mapping[str, list[Row]], out: Outcome, accept_shrink: bool, rule: Rule) -> None:
    """Check everything, then publish everything or nothing."""
    source, lake = job.source, job.lake
    if set(parsed) != set(source.tables):
        raise ValueError(f"{source.name} promised {source.tables} but returned {tuple(parsed)}")
    good: dict[str, list[Row]] = {}
    rejected: dict[str, list[Row]] = {}
    for name, rows in parsed.items():
        table = TABLES[name]
        checked = check_rows(table, rows, _refs(table, lake, parsed))
        good[name], rejected[name] = checked.good, checked.rejected
        out.rejected[name] = dict(Counter(why for r in checked.rejected for why in r["why"]).most_common(10))
        out.checks += _table_checks(table, checked, job, accept_shrink)
    if all(c.ok for c in out.checks):
        out.checks += source.checks(job, good)
    out.skipped = dict(job.skipped)
    if failed := [c.name for c in out.checks if not c.ok]:
        out.code, out.message = CHECK_FAILED, f"nothing published; failed: {', '.join(failed)}"
        lake.set_aside(source.name, job.batch, rejected)
        return
    about = {
        "built_at": now(),
        "code": code_version(source),
        "inputs": job.inputs,
        "parents": job.used,
        "skipped": out.skipped,
        "rejected": out.rejected,
        "terms": rule.terms_url,
        "checks": [asdict(c) for c in out.checks],
    }
    lake.publish(source.name, job.batch, good, about, rejected)
    lake.set_aside(source.name, job.batch, {})
    out.published = {name: len(rows) for name, rows in good.items()}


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
        Check(f"{table.name}: has rows", kept > 0 or table.empties, f"{kept:,} rows"),
        Check(
            f"{table.name}: few rejected",
            share <= table.max_rejected,
            f"{rejected:,} rejected ({share:.2%}, limit {table.max_rejected:.0%})",
        ),
        Check(f"{table.name}: no duplicates", checked.duplicates == 0, f"{checked.duplicates:,} repeated keys"),
    ]
    before = job.lake.published(table.name, job.source.name, job.batch)
    if before and not accept_shrink and not table.empties:
        was = before[0]["tables"][table.name]["rows"]
        checks.append(Check(f"{table.name}: not shrunk", kept >= was * (1 - MAX_SHRINK), f"{kept:,} rows, was {was:,}"))
    if not table.split_by_season:
        checks.append(_not_elsewhere(table, checked.good, job))
    return checks


def _not_elsewhere(table: Table, rows: list[Row], job: Job) -> Check:
    """No other batch or source has published a row with the same key."""
    mine = {tuple(r[k] for k in table.key) for r in rows}
    twice = sum(
        tuple(r[k] for k in table.key) in mine
        for m in job.lake.published(table.name)
        if (m["source"], m["batch"]) != (job.source.name, job.batch)
        for r in job.lake.rows(table.name, source=m["source"], batch=m["batch"])
    )
    return Check(f"{table.name}: not in another batch", twice == 0, f"{twice:,} already published elsewhere")

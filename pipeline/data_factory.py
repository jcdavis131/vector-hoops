"""Command line for the data factory (docs/DATA_FACTORY.md).

  python pipeline/data_factory.py board                    every source and where it stands
  python pipeline/data_factory.py run                      every allowed pilot batch, in order
  python pipeline/data_factory.py run --season current     this season only, for a nightly job
  python pipeline/data_factory.py run --season 2015-16     one older season (approved sources only)
  python pipeline/data_factory.py run nba_box_scores 2025-26
  python pipeline/data_factory.py verify                   re-hash everything and name what is out of date
  python pipeline/data_factory.py compile                  per-player and per-team coverage
  python pipeline/data_factory.py new my_source            start a new source

--lake DIR (or HOOPS_LAKE) says where data is kept; the default is
pipeline/data/lake, which git ignores. Exit codes: 0 done, 1 a check failed,
2 a fetch failed, 3 not allowed, 4 a program error or a damaged or busy lake,
5 the command was not understood. A run with several faults gives the first of
4, 1, 2, 3.
"""

from __future__ import annotations

import argparse
import re
import sys
import uuid
from typing import Any, NoReturn

from datafactory.compile import compile_lake
from datafactory.lake import Lake, LakeError, now
from datafactory.policy import load_policy
from datafactory.runner import (
    BROKEN,
    CHECK_FAILED,
    FETCH_FAILED,
    NOT_ALLOWED,
    OK,
    Outcome,
    code_version,
    current_season,
    run_batch,
)
from datafactory.scaffold import new_source
from datafactory.source import Source, load_sources

USAGE = 5
WORD = {
    OK: "PUBLISHED",
    CHECK_FAILED: "CHECK FAILED",
    FETCH_FAILED: "FETCH FAILED",
    NOT_ALLOWED: "NOT ALLOWED",
    BROKEN: "BROKEN",
}


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(USAGE, f"{message}\n")


def show(outcome: Outcome) -> None:
    print(f"{WORD[outcome.code]:13} {outcome.source} {outcome.batch}  {outcome.message}")
    for table, rows in outcome.published.items():
        print(f"    {table}: {rows:,} rows")
    for check in outcome.checks:
        print(f"    {'ok  ' if check.ok else 'FAIL'} {check.name}: {check.detail}")
    for reason, n in outcome.skipped.items():
        print(f"    left out {n:,}: {reason}")
    for table, reasons in outcome.rejected.items():
        for reason, n in reasons.items():
            print(f"    rejected {n:,} from {table}: {reason}")


def cmd_run(args: argparse.Namespace, lake: Lake, sources: dict[str, Source]) -> int:
    policy = load_policy()
    if args.source:
        rule = policy.get(args.source)
        batches = [args.batch] if args.batch else (rule and rule.batches) or [""]
        work = [(sources[args.source], batch) for batch in batches]
    else:
        work = [(source, batch) for name, source in sources.items() if name in policy for batch in policy[name].batches]
    if args.season:  # what belongs to no season, such as player ids, serves every season
        # An approved source may backfill any season it covers, even one the
        # nightly batch list does not name (Cameron, 2027-01-01: all allowed
        # data). A pilot stays limited to its listed batches. Batches that
        # are not a plain season (wikipedia_bios: season.TEAM) stay explicit.
        have = {(source.name, batch) for source, batch in work}
        for source in sources.values():
            rule = policy.get(source.name)
            if (
                rule is not None
                and rule.state == "approved"
                and (source.name, args.season) not in have
                and args.season >= source.first_season
                and re.fullmatch(source.batch_pattern, args.season)
            ):
                work.append((source, args.season))
        work.sort(key=lambda item: list(sources).index(item[0].name))
        if not any(batch.startswith(args.season) for _, batch in work):
            print(f"policy.json allows no batch of {args.season}")
            return NOT_ALLOWED
        work = [(source, batch) for source, batch in work if batch.startswith((args.season, "all"))]
    run: dict[str, Any] = {
        "run_id": f"{now().replace(':', '')}-{uuid.uuid4().hex[:6]}",
        "started_at": now(),
        "planned": [f"{source.name} {batch}" for source, batch in work],
        "outcomes": [],
    }
    lake.record_run(run)
    outcomes: list[Outcome] = []

    def keep(outcome: Outcome) -> None:
        show(outcome)
        outcomes.append(outcome)
        run["outcomes"].append(outcome.record())
        lake.record_run(run)

    for source, batch in work:
        keep(
            _failed_parent(source, batch, outcomes, sources)
            or run_batch(
                source,
                batch,
                lake,
                policy.get(source.name),
                offline=args.offline,
                refresh=args.refresh,
                accept_shrink=args.accept_shrink,
            )
        )
    if not args.source:  # what was built earlier on something that has just changed, from the files on disk
        for source in sources.values():
            for m in [m for m in lake.manifests() if m["source"] == source.name and (source, m["batch"]) not in work]:
                if _out_of_date(m, _current(lake.manifests()), sources):
                    keep(
                        _failed_parent(source, m["batch"], outcomes, sources)
                        or run_batch(source, m["batch"], lake, policy.get(source.name), offline=True)
                    )
    lake.record_run({**run, "finished_at": now()})
    codes = {o.code for o in outcomes}
    return next((c for c in (BROKEN, CHECK_FAILED, FETCH_FAILED, NOT_ALLOWED) if c in codes), OK)


def _failed_parent(source: Source, batch: str, outcomes: list[Outcome], sources: dict[str, Source]) -> Outcome | None:
    """A batch whose parent has just failed waits, or it would be built on data known to be behind."""
    for o in outcomes:
        meets = "all" in (batch, o.batch) or batch[:7] == o.batch[:7]
        if o.code != OK and meets and set(sources[o.source].tables) & set(source.needs):
            return Outcome(source.name, batch, o.code, f"not run, because {o.source} {o.batch} did not pass")
    return None


def _out_of_date(manifest: dict[str, Any], current: dict[str, str], sources: dict[str, Source]) -> str:
    source = sources.get(manifest["source"])
    if source is None or manifest["code"] != code_version(source):
        return "code changed since; run again"
    if changed := [name for name, sha in manifest["parents"].items() if current.get(name) != sha]:
        return f"{changed[0]} changed since; run again"
    return ""


def _current(manifests: list[dict[str, Any]]) -> dict[str, str]:
    return {f"{m['source']}/{m['batch']}/{t}": e["sha256"] for m in manifests for t, e in m["tables"].items()}


def cmd_board(lake: Lake, sources: dict[str, Source]) -> int:
    manifests = lake.manifests()
    current = _current(manifests)
    print(f"{'source':22}{'type':11}{'state':10}{'rows':>11}  {'known to':12}notes")
    for name, rule in load_policy().items():
        done = [m for m in manifests if m["source"] == name]
        rows = sum(e["rows"] for m in done for e in m["tables"].values())
        newest = max((e["known_to"] for m in done for e in m["tables"].values() if e["known_to"]), default="")
        note = next(filter(None, (_out_of_date(m, current, sources) for m in done)), rule.why)
        print(f"{name:22}{rule.modality:11}{rule.state:10}{rows:>11,}  {newest:12}{note}")
    return OK


def cmd_verify(lake: Lake, sources: dict[str, Source]) -> int:
    manifests = lake.manifests()
    current, bad = _current(manifests), 0
    for m in manifests:
        problem = _out_of_date(m, current, sources)
        for table, entry in m["tables"].items():
            try:
                rows = sum(1 for _ in lake.rows(table, source=m["source"], batch=m["batch"]))
                if rows != entry["rows"]:
                    problem = f"{table} has {rows:,} rows, manifest says {entry['rows']:,}"
            except LakeError as e:
                problem = str(e)
        bad += bool(problem)
        print(f"{'FAIL' if problem else 'ok  '} {m['source']}/{m['batch']} {problem}")
    return CHECK_FAILED if bad else OK


def main(argv: list[str] | None = None) -> int:
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lake", help="folder the data is kept in")
    commands = ap.add_subparsers(dest="command", required=True)
    commands.add_parser("board")
    commands.add_parser("verify")
    commands.add_parser("compile")
    commands.add_parser("new").add_argument("name")
    run = commands.add_parser("run")
    run.add_argument("source", nargs="?")
    run.add_argument("batch", nargs="?")
    run.add_argument("--season", help="only batches of this season (or `current`), and those of no season")
    run.add_argument("--offline", action="store_true", help="use only files already on disk")
    run.add_argument("--refresh", action="store_true", help="download again even if on disk")
    run.add_argument("--accept-shrink", action="store_true", help="allow a batch over 5%% smaller than before")
    args = ap.parse_args(argv)
    if args.command == "run" and args.season == "current":
        args.season = current_season()
    if args.command == "new":
        return new_source(args.name)
    lake, sources = Lake(args.lake), load_sources()
    if args.command == "run" and args.source:
        if args.source not in sources:
            ap.error(f"no source {args.source!r}; there are: {', '.join(sources)}")
        if args.batch and not re.fullmatch(sources[args.source].batch_pattern, args.batch):
            ap.error(f"{args.source} batches look like {sources[args.source].batch_pattern}")
    try:
        if args.command == "board":
            return cmd_board(lake, sources)
        if args.command == "verify":
            return cmd_verify(lake, sources)
        with lake.only_me():
            return cmd_run(args, lake, sources) if args.command == "run" else compile_lake(lake)
    except LakeError as e:
        print(e)
        return BROKEN


if __name__ == "__main__":
    sys.exit(main())

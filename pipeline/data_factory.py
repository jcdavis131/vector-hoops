"""Command line for the data factory (docs/DATA_FACTORY.md).

  python pipeline/data_factory.py board                    every source and where it stands
  python pipeline/data_factory.py run                      every allowed pilot batch, in order
  python pipeline/data_factory.py run nba_box_scores 2025-26
  python pipeline/data_factory.py verify                   re-hash everything published
  python pipeline/data_factory.py compile                  per-player and per-team coverage
  python pipeline/data_factory.py new my_source            start a new source

--lake DIR (or HOOPS_LAKE) says where data is kept; the default is
pipeline/data/lake, which git ignores. Exit codes: 0 done, 1 a check failed,
2 a fetch failed, 3 not allowed.
"""

from __future__ import annotations

import argparse
import re
import sys
import uuid

from datafactory.compile import compile_lake
from datafactory.lake import Lake, now
from datafactory.policy import load_policy
from datafactory.runner import CHECK_FAILED, FETCH_FAILED, NOT_ALLOWED, OK, Outcome, code_version, run_batch
from datafactory.scaffold import new_source
from datafactory.source import Source, load_sources

WORD = {OK: "PUBLISHED", CHECK_FAILED: "CHECK FAILED", FETCH_FAILED: "FETCH FAILED", NOT_ALLOWED: "NOT ALLOWED"}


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
    if args.source and args.source not in sources:
        sys.exit(f"no source {args.source!r}; there are: {', '.join(sources)}")
    if args.batch and not re.fullmatch(sources[args.source].batch_pattern, args.batch):
        sys.exit(f"{args.source} batches look like {sources[args.source].batch_pattern}")
    work = [
        (source, batch)
        for name, source in sources.items()
        if args.source in (None, name)
        for batch in ([args.batch] if args.batch else policy[name].batches)
    ]
    run = {"run_id": f"{now().replace(':', '')}-{uuid.uuid4().hex[:6]}", "started_at": now(), "outcomes": []}
    codes = {OK}
    for source, batch in work:
        outcome = run_batch(
            source,
            batch,
            lake,
            policy.get(source.name),
            offline=args.offline,
            refresh=args.refresh,
            accept_shrink=args.accept_shrink,
        )
        show(outcome)
        codes.add(outcome.code)
        run["outcomes"].append(outcome.record())
        lake.record_run({**run, "finished_at": now()})
    return next(c for c in (CHECK_FAILED, FETCH_FAILED, NOT_ALLOWED, OK) if c in codes)


def cmd_board(lake: Lake, sources: dict[str, Source]) -> int:
    published: dict[str, list[dict]] = {}
    for m in lake.manifests():
        published.setdefault(m["source"], []).append(m)
    print(f"{'source':22}{'type':11}{'state':10}{'rows':>11}  notes")
    for name, rule in load_policy().items():
        done = published.get(name, [])
        old = name in sources and any(m["code"] != code_version(sources[name]) for m in done)
        note = "code changed since; run again" if old else rule.why
        print(f"{name:22}{rule.modality:11}{rule.state:10}{sum(m['rows'] for m in done):>11,}  {note}")
    return OK


def cmd_verify(lake: Lake) -> int:
    bad = 0
    for m in lake.manifests():
        try:
            rows = sum(1 for _ in lake.rows(m["table"], source=m["source"], batch=m["batch"]))
            problem = "" if rows == m["rows"] else f"has {rows:,} rows, manifest says {m['rows']:,}"
        except RuntimeError as e:
            problem = str(e)
        bad += bool(problem)
        print(f"{'FAIL' if problem else 'ok  '} {m['table']}/{m['source']}/{m['batch']} {problem}")
    return CHECK_FAILED if bad else OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lake", help="folder the data is kept in")
    commands = ap.add_subparsers(dest="command", required=True)
    commands.add_parser("board")
    commands.add_parser("verify")
    commands.add_parser("compile")
    commands.add_parser("new").add_argument("name")
    run = commands.add_parser("run")
    run.add_argument("source", nargs="?")
    run.add_argument("batch", nargs="?")
    run.add_argument("--offline", action="store_true", help="use only files already on disk")
    run.add_argument("--refresh", action="store_true", help="download again even if on disk")
    run.add_argument("--accept-shrink", action="store_true", help="allow a batch over 5%% smaller than before")
    args = ap.parse_args(argv)
    if args.command == "new":
        return new_source(args.name)
    lake, sources = Lake(args.lake), load_sources()
    if args.command == "run":
        return cmd_run(args, lake, sources)
    if args.command == "compile":
        return compile_lake(lake)
    return cmd_verify(lake) if args.command == "verify" else cmd_board(lake, sources)


if __name__ == "__main__":
    sys.exit(main())

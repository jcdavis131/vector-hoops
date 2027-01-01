"""Command line for the model factory (docs/MODEL_FACTORY.md).

  python pipeline/model_factory.py prepare matrix [FOLDER]     freeze the 30-season training matrix
  python pipeline/model_factory.py prepare lake 2026-08-01     freeze what the data factory knew before a date
  python pipeline/model_factory.py prepare rows FILE           freeze a rows.jsonl made elsewhere
  python pipeline/model_factory.py train RECIPE DATASET        train it with three seeds
  python pipeline/model_factory.py retrain RUN DATASET         the same recipe on newer data
  python pipeline/model_factory.py add NAME FILE DATASET       bring in an embedding trained elsewhere
  python pipeline/model_factory.py compare RUN RUN             how far apart two maps are (Procrustes)
  python pipeline/model_factory.py judge RUN [RUN]             which is better, and is it proven
  python pipeline/model_factory.py board                       every dataset and run
  python pipeline/model_factory.py verify                      re-hash every dataset and run

prepare takes --train-through YEAR, the start year of the last season to learn
from (2021 if left out); the two seasons after it are validation, the rest test.

--store DIR (or HOOPS_MODELS) says where models are kept; the default is
pipeline/data/models, which git ignores. Exit codes: 0 done (judge: better),
1 not proven, worse, not comparable or damaged, 3 the program itself failed, 4 missing, busy or refused, 5 not understood.
Nothing here ships a model: pipeline/promote.py does, when the owner says so.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any, NoReturn

from datafactory.lake import Lake, LakeError
from modelfactory import dataset, jobs
from modelfactory.store import Store, StoreError
from seasons import TRAIN_LAST_START_YEAR

OK, NOT_PROVEN, BROKE, REFUSED, USAGE = 0, 1, 3, 4, 5
CHANGES = ("prepare", "train", "retrain", "add")  # these take the store for themselves
DATA = Path(__file__).resolve().parent / "data"


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(USAGE, f"{message}\n")


def cmd_prepare(args: argparse.Namespace, store: Store) -> int:
    if args.kind == "matrix":
        made = dataset.from_matrix(store, Path(args.origin or DATA), args.train_through)
    elif not args.origin:
        raise StoreError(f"prepare {args.kind} needs a {'date' if args.kind == 'lake' else 'file'}")
    elif args.kind == "rows":
        made = dataset.from_rows(store, Path(args.origin), args.train_through)
    else:
        made = dataset.from_lake(store, Lake(args.lake), args.origin, args.train_through)
    data = dataset.load(store, made)
    seasons = f"{data.season_start.min()} to {data.season_start.max()}"
    print(f"{made}: {len(data.player_id):,} rows, {len(data.features)} statistics, seasons starting {seasons}")
    return OK


def cmd_train(args: argparse.Namespace, store: Store) -> int:
    settings = jobs.read_recipe(args.recipe)
    _say_terms(store, args.dataset)
    return _show_run(store, jobs.train(store, args.recipe, settings, args.dataset, args.seeds, args.device))


def cmd_retrain(args: argparse.Namespace, store: Store) -> int:
    old = store.record("runs", args.run)
    if "recipe" not in old:
        raise StoreError(f"{args.run} was trained elsewhere, so its recipe is not known here")
    if old["dataset"] == args.dataset:
        raise StoreError(f"{args.run} already is that recipe on {args.dataset}")
    _say_terms(store, args.dataset)
    made = jobs.train(
        store, old["recipe_name"], old["recipe"], args.dataset, old["seeds"], args.device, parent=args.run
    )
    return _show_run(store, made)


def _say_terms(store: Store, dataset_id: str) -> None:
    """The owner decides what may be trained on. This only makes sure nobody forgets to ask."""
    if (terms := store.record("datasets", dataset_id).get("terms") or "").startswith("Unresolved"):
        print(f"rights to this data: {terms}")


def cmd_add(args: argparse.Namespace, store: Store) -> int:
    return _show_run(
        store,
        jobs.add(store, args.name, Path(args.file), args.dataset, args.note, args.trained_through, args.seeds_averaged),
    )


def _show_run(store: Store, run_id: str) -> int:
    found = store.record("runs", run_id)["validation"]
    print(run_id)
    for name in ("together", "raw_statistics", "fixed_facts"):
        if name in found:
            print(f"  {name:15} {found[name]}")
    for one in found["seeds"]:
        print(f"  one seed        {one}")
    if "next_season" in found:
        print(f"  next season, mean error  {found['next_season']}")
    return OK


def cmd_compare(args: argparse.Namespace, store: Store) -> int:
    found = jobs.compare(store, args.a, args.b, final=args.final)
    print(
        f"{found['a']}\n{found['b']}\nmeasured on {found['measured_on']:,} {found['split']} rows of {found['shared_rows']:,} shared"
    )
    print(f"\n{'':22}{'Procrustes':>12}{'CKA':>8}{'neighbours':>12}")
    for name, words in (("between", "these two runs"), ("seeds", "seeds of one run"), ("chance", "shuffled rows")):
        if row := found[name]:
            print(f"{words:22}{row['procrustes']:>12}{row['cka']:>8}{row['neighbours']:>12}")
        else:
            print(f"{words:22}{'unknown: neither run kept its seeds':>32}")
    _say_looks(found)
    print("\nProcrustes: 0 is the same map. CKA and neighbours: 1 is the same map.\nMoved most:")
    for row in found["moved_most"][:8]:
        print(f"  {row['by']:.3f}  {row['name']}, season starting {row['season_start']}")
    return OK


def _say_looks(found: dict[str, Any]) -> None:
    if "test_opened" in found:
        print(f"  the test seasons have now been opened {found['test_opened']} times")


def cmd_judge(args: argparse.Namespace, store: Store) -> int:
    found = jobs.judge(store, args.a, args.b, final=args.final)
    print(f"{found['verdict']}: {found['a']} against {found['b']}, {found['questions']} {found['split']} questions")
    for name, gap in found["difference"].items():
        print(f"  {name:5} {gap['by']:+.4f}  (95% between {gap['low']:+.4f} and {gap['high']:+.4f})")
    for doubt in found["doubts"]:
        print(f"  caution: {doubt}")
    _say_looks(found)
    return OK if found["verdict"] == "BETTER" else NOT_PROVEN


def _readable(store: Store, kind: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """One bad record is named and does not hide the others."""
    for name in store.names(kind):
        try:
            yield name, store.record(kind, name)
        except StoreError as e:
            print(f"{kind[:-1]:7} {name}  {e}")


def cmd_board(args: argparse.Namespace, store: Store) -> int:
    for name, about in _readable(store, "datasets"):
        print(f"dataset {name}  {about['rows']:,} rows, {len(about['features'])} statistics")
    for name, about in _readable(store, "runs"):
        old = " (code changed since)" if about.get("code") not in (None, jobs.code_version()) else ""
        print(f"run     {name}  on {about['dataset']}  validation {json.dumps(about['validation']['together'])}{old}")
    for kind in ("datasets", "runs"):
        for name in store.unfinished(kind):
            print(f"{kind[:-1]:7} {name}  unfinished; run the same command again")
    return OK


def cmd_verify(args: argparse.Namespace, store: Store) -> int:
    bad = store.damage()
    print("\n".join(f"FAIL {b}" for b in bad) or "every file matches its record")
    return NOT_PROVEN if bad else OK


def main(argv: list[str] | None = None) -> int:
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", help="folder models are kept in")
    commands = ap.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("kind", choices=("matrix", "rows", "lake"))
    p.add_argument("origin", nargs="?", help="a folder, a file, or a cutoff date")
    p.add_argument("--lake", help="the data factory's folder")
    p.add_argument(
        "--train-through", type=int, default=TRAIN_LAST_START_YEAR, help="start year of the last training season"
    )
    p = commands.add_parser("train")
    p.add_argument("recipe")
    p.add_argument("dataset")
    p.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    q = commands.add_parser("retrain")
    q.add_argument("run")
    q.add_argument("dataset")
    for one in (p, q):
        one.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    p = commands.add_parser("add")
    p.add_argument("name")
    p.add_argument("file")
    p.add_argument("dataset")
    p.add_argument("--note", default="trained elsewhere")
    p.add_argument("--trained-through", type=int, help="start year of the last season it was trained on, if known")
    p.add_argument("--seeds-averaged", type=int, default=1, help="how many trainings the map averages")
    p = commands.add_parser("compare")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--final", action="store_true", help="measure on the test split; every look is counted")
    p = commands.add_parser("judge")
    p.add_argument("a")
    p.add_argument("b", nargs="?")
    p.add_argument("--final", action="store_true", help="open the test split; every look is counted")
    commands.add_parser("board")
    commands.add_parser("verify")
    args = ap.parse_args(argv)
    store = Store(args.store)
    try:
        with store.only_me() if args.command in CHANGES or getattr(args, "final", False) else nullcontext():
            return globals()[f"cmd_{args.command}"](args, store)
    except (StoreError, LakeError, ValueError, OSError) as e:
        print(e)
        return REFUSED
    except Exception:
        traceback.print_exc()
        return BROKE


if __name__ == "__main__":
    sys.exit(main())

"""What the command line does: train, retrain, bring in, compare, judge."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Iterable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import numpy as np
from artifact_io import atomic_savez, atomic_write_json, env_versions, git_state, sha256_file
from seasons import VAL_LAST_START_YEAR

from modelfactory import align, measure
from modelfactory.dataset import TEST, TRAIN, VAL, VAL_YEARS, Dataset, load
from modelfactory.store import Store, StoreError, fingerprint

HERE = Path(__file__).resolve().parent
RECIPES = HERE / "recipes"
BUSY_MB = 1000


def read_recipe(name: str) -> dict[str, Any]:
    path = RECIPES / f"{name}.json"
    if not path.exists():
        raise StoreError(f"no recipe {name!r}; there are: {', '.join(sorted(p.stem for p in RECIPES.glob('*.json')))}")
    return json.loads(path.read_text(encoding="utf-8"))


def code_version() -> str:
    """Changes when any file of the model factory does."""
    digest = hashlib.sha256()
    for path in sorted(HERE.glob("*.py")):
        digest.update(path.name.encode() + path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


def card_is_free() -> None:
    """Refuse to share the graphics card with another job."""
    asked = ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]
    used = subprocess.run(asked, capture_output=True, text=True, timeout=20, check=True).stdout
    if int(used.split()[0]) > BUSY_MB:
        raise StoreError(f"the graphics card is in use ({used.split()[0]} MB); wait, or use --device cpu")


def train(
    store: Store,
    recipe_name: str,
    settings: dict[str, Any],
    dataset_id: str,
    seeds: Iterable[int],
    device: str,
    parent: str | None = None,
) -> str:
    """One recipe, one dataset, several seeds. Stopped halfway, it goes on with the seeds still missing."""
    from modelfactory.trainer import Recipe, fit

    recipe, seeds = Recipe.read(settings), sorted(set(seeds))
    if len(seeds) < 2:
        raise StoreError("train at least two seeds: without them nobody can tell a change from luck")
    data = load(store, dataset_id)
    asked = measure.queries(data, VAL)
    if not len(asked):
        raise StoreError(f"{dataset_id} has no player with a season after {data.train_through} to check the model on")
    about = {
        "recipe": asdict(recipe),
        "dataset": dataset_id,
        "seeds": seeds,
        "device": device,
        "code": code_version(),
        "versions": env_versions(),
        "parent": parent,
    }
    run_id = f"{recipe_name}-{fingerprint(about)}"
    if run_id in store.names("runs"):
        return run_id
    if device != "cpu":
        card_is_free()
    folder = store.folder("runs", run_id)
    folder.mkdir(parents=True, exist_ok=True)
    for seed in seeds:
        file, receipt = folder / f"seed-{seed}.npz", folder / f"seed-{seed}.json"
        if _is_receipt_for(receipt, run_id, seed, file):
            continue
        atomic_savez(file, **fit(data, recipe, seed, device))
        atomic_write_json(receipt, {"run": run_id, "seed": seed, "sha256": sha256_file(file)})
        print(f"  seed {seed} done", flush=True)
    each = [_seed(folder, seed) for seed in seeds]
    whole = align.average([s["embedding"] for s in each])
    arrays = {"embedding": whole}
    if parent:
        arrays["in_parent_frame"] = _in_frame_of(store, parent, data, whole)
    about |= {"recipe_name": recipe_name, "git": git_state(HERE), "origin": "trained here"}
    about |= {"trained_through": data.train_through, "terms": store.record("datasets", dataset_id).get("terms")}
    about["validation"] = _report(data, [s["embedding"] for s in each], whole, VAL)
    if recipe.next_season:
        about["validation"]["next_season"] = _foresight(data, [s["next_season"] for s in each], VAL)
    store.save("runs", run_id, about, {"embedding.npz": arrays})
    _count_test_look(store, _answers(data, asked), trained=run_id)
    return run_id


def _answers(data: Dataset, asked: np.ndarray) -> np.ndarray:
    """The season that answers each question."""
    return data.season_start[data.next_row()[asked]]


def _count_test_look(store: Store, seasons: np.ndarray, **about: Any) -> dict[str, int]:
    """Count a look at the test seasons, by whatever name the dataset's own split calls them."""
    if seasons.max() <= VAL_LAST_START_YEAR:
        return {}
    return {"test_opened": store.note_test_look(**about)}


def _is_receipt_for(receipt: Path, run_id: str, seed: int, file: Path) -> bool:
    """Whether a stopped run left this seed whole. A copied or cut file has no matching receipt."""
    try:
        said = json.loads(receipt.read_text(encoding="utf-8"))
        return said == {"run": run_id, "seed": seed, "sha256": sha256_file(file)}
    except (OSError, ValueError):
        return False


def _seed(folder: Path, seed: int) -> dict[str, np.ndarray]:
    with np.load(folder / f"seed-{seed}.npz") as z:
        return {k: z[k] for k in ("embedding", "next_season")}


def _in_frame_of(store: Store, parent: str, data: Dataset, e: np.ndarray) -> np.ndarray:
    """The new map turned to lie on its parent's, so anything drawn on the old one still reads the same.

    The parent may itself lie on an older one, so a line of retrained maps keeps one frame.
    """
    old_data, maps = load(store, store.record("runs", parent)["dataset"]), store.arrays("runs", parent, "embedding.npz")
    old = maps.get("in_parent_frame", maps["embedding"])
    at = {k: i for i, k in enumerate(old_data.keys())}
    both = [(i, at[k]) for i, k in enumerate(data.keys()) if k in at]
    if not both or old.shape[1] > e.shape[1]:
        raise StoreError(f"{parent} shares no rows with the new data, or has a wider map")
    new_rows, old_rows = np.array(both).T
    wide, target = align.pad(e, old)
    return (wide @ align.turn(wide[new_rows], target[old_rows])).astype(np.float32)


def free_answers(data: Dataset) -> dict[str, np.ndarray]:
    """What anyone can look up without a model."""
    free = {"raw_statistics": data.x}
    if data.fixed_facts:
        free["fixed_facts"] = data.x[:, data.fixed_facts]
    return free


def _report(data: Dataset, seeds: list[np.ndarray], whole: np.ndarray, split: int) -> dict[str, Any]:
    return {
        "seeds": [measure.summary(measure.ranks(e, data, split)) for e in seeds],
        "together": measure.summary(measure.ranks(whole, data, split)),
        **{name: measure.summary(measure.ranks(x, data, split)) for name, x in free_answers(data).items()},
    }


def _foresight(data: Dataset, guesses: list[np.ndarray], split: int) -> dict[str, float]:
    """Mean error predicting next season, beside simply repeating this season."""
    q = measure.queries(data, split)
    after, cols = data.next_row()[q], data.targets
    known = (data.mask[after][:, cols] * data.mask[q][:, cols]) > 0
    truth = data.x[after][:, cols]

    def error(guess: np.ndarray) -> float:
        return round(float(np.abs(guess - truth)[known].mean()), 4)

    return {"model": round(float(np.mean([error(g[q]) for g in guesses])), 4), "repeat_last": error(data.x[q][:, cols])}


def add(
    store: Store,
    name: str,
    path: Path,
    dataset_id: str,
    note: str,
    trained_through: int | None = None,
    seeds_averaged: int = 1,
) -> str:
    """Bring in an embedding trained elsewhere. Rows are matched by player and season.

    `trained_through` is the last season (by start year) its training saw, or None when nobody knows.
    `seeds_averaged` is how many trainings the map averages: one alone scores worse by luck more often.
    """
    data, about = load(store, dataset_id), store.record("datasets", dataset_id)
    with np.load(path, allow_pickle=False) as z:
        if not {"emb", "E"} & set(z.files):
            raise StoreError(f"{path.name} holds no embedding named emb or E")
        e = z["emb" if "emb" in z.files else "E"]
        if "player_id" in z.files:
            keys = [(int(p), int(str(s)[:4])) for p, s in zip(z["player_id"], z["season"], strict=True)]
        elif "row_keys" in about:
            keys = [tuple(about["row_keys"][str(i)]) for i in z["row_id"]]
        else:
            raise StoreError(f"{path.name} does not say which player and season each row is")
    at = {k: i for i, k in enumerate(keys)}
    if len(at) != len(keys):
        raise StoreError(f"{path.name} has two rows for one player and season")
    if missing := [k for k in data.keys() if k not in at]:
        raise StoreError(f"{path.name} has no row for {len(missing)} of {len(data.player_id)} rows of {dataset_id}")
    e = np.asarray(e, np.float32)[[at[k] for k in data.keys()]]
    if not np.isfinite(e).all():
        raise StoreError(f"{path.name} holds values that are not numbers")
    if seeds_averaged < 1:
        raise StoreError("a map comes from at least one training")
    record = {
        "dataset": dataset_id,
        "seeds": [],
        "seeds_averaged": seeds_averaged,
        "origin": f"{path.name}: {note}",
        "device": "",
        "parent": None,
    }
    record |= {"trained_through": trained_through, "validation": _report(data, [], e, VAL)}
    run_id = (
        f"{name}-{fingerprint([dataset_id, trained_through, seeds_averaged, hashlib.sha256(e.tobytes()).hexdigest()])}"
    )
    if run_id not in store.names("runs"):
        store.save("runs", run_id, record, {"embedding.npz": {"embedding": e}})
        if len(asked := measure.queries(data, VAL)):
            _count_test_look(store, _answers(data, asked), added=run_id)
    return run_id


def whole_map(store: Store, run_id: str) -> np.ndarray:
    return store.arrays("runs", run_id, "embedding.npz")["embedding"]


def seed_maps(store: Store, run_id: str) -> list[np.ndarray]:
    """Every seed's own map. None are known of a run that was trained elsewhere."""
    return [store.arrays("runs", run_id, f"seed-{s}.npz")["embedding"] for s in store.record("runs", run_id)["seeds"]]


def shared(store: Store, a: str, b: str) -> tuple[Dataset, np.ndarray, np.ndarray]:
    """The rows both runs know: a's dataset, and for each shared row its place in a and in b.

    The dataset is split by the later of the two, so neither run trained on what is held out.
    """
    da, db = (load(store, store.record("runs", r)["dataset"]) for r in (a, b))
    at = {k: i for i, k in enumerate(db.keys())}
    both = [(i, at[k]) for i, k in enumerate(da.keys()) if k in at]
    if not both:
        raise StoreError(f"{a} and {b} have no player and season in common")
    ia, ib = np.array(both).T
    return replace(da, train_through=max(da.train_through, db.train_through)), ia, ib


def compare(store: Store, a: str, b: str, *, final: bool = False) -> dict[str, Any]:
    """How far apart two maps are, fitted on training seasons and measured on validation ones."""
    data, ia, ib = shared(store, a, b)
    split = TEST if final else VAL
    fit, held = np.flatnonzero(data.split[ia] == TRAIN), np.flatnonzero(data.split[ia] == split)
    if min(len(fit), len(held)) <= 2 * align.NEIGHBOURS:
        raise StoreError("too few shared rows to compare: both early and late seasons are needed")
    # Every use of a map looks at directions only, so lengths are left out here too.
    ours, theirs = ([measure.unit(e[i]) for e in seed_maps(store, r)] for r, i in ((a, ia), (b, ib)))
    whole = [measure.unit(whole_map(store, r)[i]) for r, i in ((a, ia), (b, ib))]
    far = align.procrustes(*whole, fit, held)[1]
    rows = ia[held]
    result = {
        "a": a,
        "b": b,
        "shared_rows": len(ia),
        "measured_on": len(held),
        "split": "test" if final else "validation",
        **align.compare(ours or whole[:1], theirs or whole[1:], fit, held),
        "by_season": {
            str(s): round(float(far[data.season_start[rows] == s].mean()), 4)
            for s in np.unique(data.season_start[rows])
        },
        "moved_most": [
            {
                "name": str(data.name[rows[i]]),
                "season_start": int(data.season_start[rows[i]]),
                "by": round(float(far[i]), 3),
            }
            for i in np.argsort(-far)[:15]
        ],
    }
    folder = store.root / "comparisons"
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / f"{a}--{b}{'--final' if final else ''}.json", result, indent=1)
    return result | _count_test_look(store, data.season_start[rows], a=a, b=b, compared=True)


def judge(store: Store, a: str, b: str | None, *, final: bool = False) -> dict[str, Any]:
    """Is run a better than run b, or than the best free answer when b is None?

    The averaged map of each, which is what would be used, answers the same questions: same
    players, same seasons, same candidates. What their seeds alone could do widens the interval.
    """
    split = TEST if final else VAL
    if b is None:
        data = load(store, store.record("runs", a)["dataset"])
        name, opponent = max(
            free_answers(data).items(), key=lambda f: measure.scores(measure.ranks(f[1], data, split))["mrr"].sum()
        )
        ours, seeds = whole_map(store, a), [seed_maps(store, a)]
    else:
        data, ia, ib = shared(store, a, b)
        _same_questions(store, data, a, b, split)
        data, name = data.only(ia), b
        ours, opponent = whole_map(store, a)[ia], whole_map(store, b)[ib]
        seeds = [[e[i] for e in seed_maps(store, r)] for r, i in ((a, ia), (b, ib))]
    asked = measure.queries(data, split)
    if not len(asked):
        raise StoreError("this dataset has no player with two seasons in the years being judged")

    def rank(maps: Iterable[np.ndarray]) -> list[np.ndarray]:
        return [measure.ranks(e, data, split) for e in maps]

    one, other = (measure.scores(r) for r in rank((ours, opponent)))
    runs = [a] if b is None else [a, b]
    averaged = [len(s) or store.record("runs", r).get("seeds_averaged", 1) for r, s in zip(runs, seeds, strict=True)]
    ranked = [rank(s) for s in seeds]
    by_luck = {k: measure.luck(ranked, averaged, k) for k in one}
    gap = measure.difference(one, other, data.player_id[asked], {k: v or 0.0 for k, v in by_luck.items()})
    main = gap[measure.MAIN]
    verdict = "BETTER" if main["low"] > 0 else "WORSE" if main["high"] < 0 else "NOT PROVEN"
    unfair, doubts = _doubts(store, data, a, b, split)
    if by_luck[measure.MAIN] is not None:
        doubts += [
            f"{r} kept no seeds, so its luck is taken to be like the other's; an average of several trainings usually beats one"
            for r, s in zip(runs, seeds, strict=True)
            if not s
        ]
    else:
        doubts.append("nobody kept the seeds, so how much of this is luck is unknown")
        verdict = "NOT PROVEN"
    if unfair:
        verdict = "NOT COMPARABLE"
    out = {"a": a, "b": name, "split": "test" if final else "validation", "questions": len(asked)}
    out |= {"difference": gap, "verdict": verdict, "doubts": unfair + doubts}
    return out | _count_test_look(store, _answers(data, asked), a=a, b=b, verdict=verdict)


def _doubts(store: Store, data: Dataset, a: str, b: str | None, split: int) -> tuple[list[str], list[str]]:
    """Why the numbers cannot be compared at all, and why they may not mean what they seem to."""
    last_unasked = data.train_through + (VAL_YEARS if split == TEST else 0)
    unfair, doubts, facts = [], [], {}
    for run in filter(None, (a, b)):
        about = store.record("runs", run)
        seen = about["trained_through"]
        if seen is None:
            unfair.append(f"nobody knows which seasons {run} was trained on")
        elif seen > last_unasked:
            unfair.append(f"{run} was trained on seasons it is asked about")
        facts[run] = bool(load(store, about["dataset"]).fixed_facts)
    if len(set(facts.values())) > 1:
        run = next(r for r, has in facts.items() if has)
        doubts.append(f"only {run} was given height, weight and draft slot, which nearly name a player")
    return unfair, doubts


def _same_questions(store: Store, split_like: Dataset, a: str, b: str, split: int) -> None:
    """Refuse two runs unless they hold the same players in every season that both cover and are asked about."""
    da, db = (load(store, store.record("runs", r)["dataset"]) for r in (a, b))
    years = np.intersect1d(da.season_start, db.season_start)
    judged = replace(split_like, player_id=years, season_start=years).split == split
    asked = np.union1d(years[judged], years[judged] - 1)
    sides = [{k for k in d.keys() if k[1] in asked} for d in (da, db)]
    if sides[0] != sides[1]:
        raise StoreError(f"{a} and {b} would be asked different questions; retrain one on the other's dataset")

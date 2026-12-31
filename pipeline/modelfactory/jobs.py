"""What the command line does: train, retrain, bring in, compare, judge."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
from artifact_io import atomic_savez, atomic_write_json, env_versions, git_state
from seasons import TRAIN_LAST_START_YEAR, VAL_LAST_START_YEAR

from modelfactory import align, measure
from modelfactory.dataset import TEST, TRAIN, VAL, Dataset, load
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
    """Changes when anything that shapes a trained model does."""
    digest = hashlib.sha256()
    for name in ("trainer.py", "dataset.py", "align.py"):
        digest.update((HERE / name).read_bytes().replace(b"\r\n", b"\n"))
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
        if (folder / f"seed-{seed}.npz").exists():
            continue
        atomic_savez(folder / f"seed-{seed}.npz", **fit(data, recipe, seed, device))
        print(f"  seed {seed} done", flush=True)
    each = [_seed(folder, seed) for seed in seeds]
    whole = align.average([s["embedding"] for s in each])
    arrays = {"embedding": whole}
    if parent:
        arrays["in_parent_frame"] = _in_frame_of(store, parent, data, whole)
    about |= {"recipe_name": recipe_name, "git": git_state(HERE), "origin": "trained here"}
    about["trained_through"] = TRAIN_LAST_START_YEAR
    about["validation"] = _report(data, [s["embedding"] for s in each], whole, VAL)
    if recipe.next_season:
        about["validation"]["next_season"] = _foresight(data, [s["next_season"] for s in each], VAL)
    store.save("runs", run_id, about, {"embedding.npz": arrays})
    return run_id


def _seed(folder: Path, seed: int) -> dict[str, np.ndarray]:
    with np.load(folder / f"seed-{seed}.npz") as z:
        return {k: z[k] for k in ("embedding", "next_season")}


def _in_frame_of(store: Store, parent: str, data: Dataset, e: np.ndarray) -> np.ndarray:
    """The new map turned to lie on its parent's, so anything drawn on the old one still reads the same."""
    old_data, old = load(store, store.record("runs", parent)["dataset"]), whole_map(store, parent)
    at = {k: i for i, k in enumerate(_keys(old_data))}
    both = [(i, at[k]) for i, k in enumerate(_keys(data)) if k in at]
    if not both or old.shape[1] > e.shape[1]:
        raise StoreError(f"{parent} shares no rows with the new data, or has a wider map")
    new_rows, old_rows = np.array(both).T
    wide, target = align.pad(e, old)
    return (wide @ align.turn(wide[new_rows], target[old_rows])).astype(np.float32)


def _keys(data: Dataset) -> list[tuple[int, int]]:
    return list(zip(data.player_id.tolist(), data.season_start.tolist(), strict=True))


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


def add(store: Store, name: str, path: Path, dataset_id: str, note: str, trained_through: int | None = None) -> str:
    """Bring in an embedding trained elsewhere. Rows are matched by player and season.

    `trained_through` is the last season (by start year) its training saw, or None when nobody knows.
    """
    data, about = load(store, dataset_id), store.record("datasets", dataset_id)
    with np.load(path, allow_pickle=False) as z:
        e = z["emb"] if "emb" in z.files else z["E"]
        if "player_id" in z.files:
            keys = [(int(p), int(str(s)[:4])) for p, s in zip(z["player_id"], z["season"], strict=True)]
        elif "row_keys" in about:
            keys = [tuple(about["row_keys"][str(i)]) for i in z["row_id"]]
        else:
            raise StoreError(f"{path.name} does not say which player and season each row is")
    at = {k: i for i, k in enumerate(keys)}
    if missing := [k for k in _keys(data) if k not in at]:
        raise StoreError(f"{path.name} has no row for {len(missing)} of {len(data.player_id)} rows of {dataset_id}")
    e = np.asarray(e, np.float32)[[at[k] for k in _keys(data)]]
    if not np.isfinite(e).all():
        raise StoreError(f"{path.name} holds values that are not numbers")
    record = {"dataset": dataset_id, "seeds": [], "origin": f"{path.name}: {note}", "device": "", "parent": None}
    record |= {"trained_through": trained_through, "validation": _report(data, [], e, VAL)}
    run_id = f"{name}-{fingerprint([dataset_id, hashlib.sha256(e.tobytes()).hexdigest()])}"
    store.save("runs", run_id, record, {"embedding.npz": {"embedding": e}})
    return run_id


def whole_map(store: Store, run_id: str) -> np.ndarray:
    return store.arrays("runs", run_id, "embedding.npz")["embedding"]


def seed_maps(store: Store, run_id: str) -> list[np.ndarray]:
    """Every seed's own map, or the only one there is."""
    seeds = store.record("runs", run_id)["seeds"]
    return [store.arrays("runs", run_id, f"seed-{s}.npz")["embedding"] for s in seeds] or [whole_map(store, run_id)]


def shared(store: Store, a: str, b: str) -> tuple[Dataset, np.ndarray, np.ndarray]:
    """The rows both runs know: a's dataset, and for each shared row its place in a and in b."""
    da, db = (load(store, store.record("runs", r)["dataset"]) for r in (a, b))
    at = {k: i for i, k in enumerate(_keys(db))}
    both = [(i, at[k]) for i, k in enumerate(_keys(da)) if k in at]
    if not both:
        raise StoreError(f"{a} and {b} have no player and season in common")
    ia, ib = np.array(both).T
    return da, ia, ib


def compare(store: Store, a: str, b: str) -> dict[str, Any]:
    data, ia, ib = shared(store, a, b)
    fit, held = np.flatnonzero(data.split[ia] == TRAIN), np.flatnonzero(data.split[ia] != TRAIN)
    if min(len(fit), len(held)) <= 2 * align.NEIGHBOURS:
        raise StoreError("too few shared rows to compare: both early and late seasons are needed")
    ours, theirs = ([e[i] for e in seed_maps(store, r)] for r, i in ((a, ia), (b, ib)))
    far = align.procrustes(whole_map(store, a)[ia], whole_map(store, b)[ib], fit, held)[1]
    rows = ia[held]
    result = {
        "a": a,
        "b": b,
        "shared_rows": len(ia),
        "measured_on": len(held),
        **align.compare(ours, theirs, fit, held),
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
    atomic_write_json(folder / f"{a}--{b}.json", result, indent=1)
    return result


def judge(store: Store, a: str, b: str | None, *, final: bool = False) -> dict[str, Any]:
    """Is run a better than run b, or than the best free answer when b is None?

    Both answer the same questions: same players, same seasons, same candidates.
    """
    split = TEST if final else VAL
    data = load(store, store.record("runs", a)["dataset"])
    ours = [measure.ranks(e, data, split) for e in seed_maps(store, a)]
    name, doubts = b, _doubts(store, a, b, split)
    if b is None:
        free = {n: measure.ranks(x, data, split) for n, x in free_answers(data).items()}
        name = max(free, key=lambda n: measure.scores(free[n])[measure.MAIN].sum())
        theirs = [free[name]]
    else:
        other = load(store, store.record("runs", b)["dataset"])
        if _questions(data, split) != _questions(other, split):
            raise StoreError(f"{a} and {b} would be asked different questions; retrain one on the other's dataset")
        theirs = [measure.ranks(e, other, split) for e in seed_maps(store, b)]
    if not len(ours[0]):
        raise StoreError("this dataset has no player with two seasons in the years being judged")
    gap = measure.difference(
        measure.mean_scores(ours), measure.mean_scores(theirs), data.player_id[measure.queries(data, split)]
    )
    main = gap[measure.MAIN]
    verdict = "BETTER" if main["low"] > 0 else "WORSE" if main["high"] < 0 else "NOT PROVEN"
    if any("trained on" in d for d in doubts):
        verdict = "NOT COMPARABLE"
    out = {"a": a, "b": name, "split": "test" if final else "validation", "questions": len(ours[0])}
    out |= {"difference": gap, "verdict": verdict, "doubts": doubts}
    if final:
        out["test_opened"] = store.note_test_look(a=a, b=b, verdict=verdict)
    return out


def _doubts(store: Store, a: str, b: str | None, split: int) -> list[str]:
    """Reasons the numbers may not mean what they seem to."""
    first_asked = {VAL: TRAIN_LAST_START_YEAR, TEST: VAL_LAST_START_YEAR}[split] + 1
    doubts, facts = [], {}
    for run in filter(None, (a, b)):
        about = store.record("runs", run)
        seen = about["trained_through"]
        if seen is None:
            doubts.append(f"nobody knows which seasons {run} was trained on")
        elif seen >= first_asked:
            doubts.append(f"{run} was trained on seasons it is asked about")
        facts[run] = bool(load(store, about["dataset"]).fixed_facts)
    if len(set(facts.values())) > 1:
        run = next(r for r, has in facts.items() if has)
        doubts.append(f"only {run} was given height, weight and draft slot, which nearly name a player")
    return doubts


def _questions(data: Dataset, split: int) -> set[tuple[int, int]]:
    """Every row that takes part: the seasons asked about and the seasons searched."""
    years = np.unique(data.season_start[measure.queries(data, split)])
    part = np.isin(data.season_start, np.union1d(years, years + 1))
    return {k for k, yes in zip(_keys(data), part, strict=True) if yes}

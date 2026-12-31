"""The model factory: frozen datasets, runs, the Procrustes comparison and the verdict.

Players here are made up to exercise the rules, in a temporary folder. The
trainer runs for a few steps on the processor; no test needs a graphics card.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import model_factory  # noqa: E402
from datafactory.contracts import BOX  # noqa: E402
from datafactory.lake import Lake  # noqa: E402
from modelfactory import align, dataset, jobs, measure  # noqa: E402
from modelfactory.dataset import TEST, TRAIN, VAL  # noqa: E402
from modelfactory.store import Store, StoreError  # noqa: E402

PLAYERS, SEASONS = 40, range(2017, 2026)
TINY = {"epochs": 2, "width": 16, "heads": 2, "layers": 1, "out": 8, "next_season": 1.0, "style": 0.1, "spread": 0.1}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "models")


def freeze(store: Store, seed: int = 0, noise: float = 0.3, players: int = PLAYERS, seasons=SEASONS) -> str:
    rng = np.random.default_rng(seed)
    nature = np.random.default_rng(99).normal(size=(players, 6))
    keys = [(p + 1, s) for p in range(players) for s in seasons]
    x = np.array([nature[p - 1] for p, _ in keys]) + rng.normal(size=(len(keys), 6)) * noise
    mask = np.ones_like(x)
    mask[0, 0] = 0
    return dataset.freeze(
        store,
        "made-up",
        keys=keys,
        x=x,
        mask=mask,
        label=[p % 3 for p, _ in keys],
        name=[f"Player {p}" for p, _ in keys],
        features=list("abcdef"),
        targets=["a", "c"],
        about={},
    )


def random_turn(size: int, seed: int = 0) -> np.ndarray:
    return np.linalg.qr(np.random.default_rng(seed).normal(size=(size, size)))[0]


# --- datasets -------------------------------------------------------------------


def test_a_dataset_is_named_by_its_content(store):
    assert freeze(store) == freeze(store) != freeze(store, seed=1)


def test_the_split_follows_the_season_and_the_next_row_is_a_year_later(store):
    data = dataset.load(store, freeze(store))
    of = dict(zip(data.season_start.tolist(), data.split.tolist(), strict=True))
    assert (of[2021], of[2022], of[2023], of[2024]) == (TRAIN, VAL, VAL, TEST)
    after = data.next_row()
    asked = after >= 0
    assert (data.player_id[after[asked]] == data.player_id[asked]).all()
    assert (data.season_start[after[asked]] == data.season_start[asked] + 1).all()
    assert set(data.season_start[~asked]) == {2025}


def test_a_value_nobody_measured_is_zero_whatever_was_there(store):
    data = dataset.load(store, freeze(store))
    assert data.mask[0, 0] == 0 == data.x[0, 0]


@pytest.mark.parametrize(("keys", "x"), [([(1, 2020), (1, 2020)], [[1.0], [2.0]]), ([(1, 2020)], [[np.nan]])])
def test_repeated_rows_and_values_that_are_not_numbers_are_refused(store, keys, x):
    n = len(keys)
    with pytest.raises(StoreError):
        dataset.freeze(
            store, "bad", keys=keys, x=np.array(x), mask=np.ones((n, 1)), label=[0] * n, name=[""] * n,
            features=["a"], targets=["a"], about={},
        )  # fmt: skip


def test_the_lake_gives_only_finished_seasons_known_before_the_date(store, tmp_path):
    lake = Lake(tmp_path / "lake")

    def total(who: dict, season: str, games: int, known_at: str) -> dict:
        return {
            **who,
            "season": season,
            "season_type": "regular",
            "games": games,
            **dict.fromkeys(BOX, 5),
            "known_at": known_at,
        }

    for season, games, known_at in (("2024-25", 82, "2025-04-13"), ("2025-26", 30, "2025-12-30")):
        players = [
            {**total({"player_id": p}, season, games, known_at), "seconds": 60_000 + p, "started": 0} for p in (1, 2)
        ]
        players.append({**players[0], "player_id": 3, "seconds": 60})
        teams = [{**total({"team_id": 1610612760}, season, games, known_at), "wins": 1, "opp_pts": 1}]
        box = [{"game_id": f"00{season[2:4]}", "player_id": 1, "name": "One", "game_date": known_at}]
        tables = {"player_season_totals": players, "team_season_totals": teams, "player_games": box}
        lake.publish("s", season, tables, {"code": "", "parents": {}})
    data = dataset.load(store, dataset.from_lake(store, lake, "2026-01-01"))
    assert list(zip(data.player_id.tolist(), data.season_start.tolist(), strict=True)) == [(1, 2024), (2, 2024)]
    with pytest.raises(StoreError, match="no finished season"):
        dataset.from_lake(store, lake, "2025-04-13")


# --- measures -------------------------------------------------------------------


def test_ranks_match_a_plain_count(store):
    data = dataset.load(store, freeze(store, noise=2.0))
    e, after = measure.unit(data.x), data.next_row()
    expected = []
    for i in measure.queries(data, VAL):
        pool = np.flatnonzero(data.season_start == data.season_start[i] + 1)
        close = {j: float(e[i] @ e[j]) for j in pool}
        expected.append(sum(v > close[after[i]] for v in close.values()))
    assert measure.ranks(data.x, data, VAL).tolist() == expected
    assert len(set(expected)) > 3


def test_a_collapsed_embedding_scores_nothing(store):
    data = dataset.load(store, freeze(store))
    assert (measure.ranks(np.ones_like(data.x), data, VAL) == PLAYERS - 1).all()


def test_the_interval_covers_no_difference_when_there_is_none():
    rng = np.random.default_rng(3)
    player = np.repeat(np.arange(60), 2)
    ours, theirs = ({"mrr": rng.random(120)} for _ in range(2))
    gap = measure.difference(ours, theirs, player)["mrr"]
    assert gap["low"] < 0 < gap["high"]
    better = measure.difference({"mrr": theirs["mrr"] + 0.2}, theirs, player)["mrr"]
    assert better == {"by": 0.2, "low": 0.2, "high": 0.2}


# --- comparing maps ---------------------------------------------------------------


@pytest.fixture
def cloud():
    return np.random.default_rng(1).normal(size=(200, 5)) * [3, 2, 1, 1, 0.5]


FIT, HELD = np.arange(120), np.arange(120, 200)


def test_a_turned_mirrored_moved_and_resized_map_is_the_same_map(cloud):
    other = 2.5 * cloud @ random_turn(5) + 7
    assert align.procrustes(cloud, other, FIT, HELD)[0] == pytest.approx(0, abs=1e-12)
    assert align.cka(cloud, other) == pytest.approx(1)
    assert align.shared_neighbours(cloud, cloud @ random_turn(5)) == 1


def test_it_agrees_with_scipy_when_nothing_is_held_back(cloud):
    spatial = pytest.importorskip("scipy.spatial")
    other = cloud @ random_turn(5) + np.random.default_rng(2).normal(size=cloud.shape)
    every = np.arange(200)
    assert align.procrustes(cloud, other, every, every)[0] == pytest.approx(spatial.procrustes(other, cloud)[2])


def test_unrelated_maps_are_as_far_apart_as_chance(cloud):
    other = np.random.default_rng(5).normal(size=(200, 5))
    found = align.compare([cloud], [other], FIT, HELD)
    assert found["between"]["procrustes"] > 0.9
    assert found["chance"]["procrustes"] > 0.9
    assert found["seeds"] is None


def test_maps_of_different_widths_can_be_compared(cloud):
    wide = np.pad(cloud, ((0, 0), (0, 3))) @ random_turn(8)
    assert align.procrustes(cloud, wide, FIT, HELD)[0] == pytest.approx(0, abs=1e-12)


def test_the_row_that_moved_is_the_one_named(cloud):
    other = cloud @ random_turn(5)
    other[150] += 9
    assert np.argmax(align.procrustes(cloud, other, FIT, HELD)[1]) == 30


def test_seeds_are_averaged_after_turning_not_before(cloud):
    seeds = [measure.unit(cloud @ random_turn(5, s)) for s in range(4)]
    middle = align.average(seeds)
    assert align.procrustes(middle, seeds[2], FIT, HELD)[0] == pytest.approx(0, abs=1e-6)


# --- runs -------------------------------------------------------------------------


def test_a_run_keeps_its_seeds_and_can_be_loaded_again(store):
    from modelfactory.trainer import Recipe, encode, restore

    made = freeze(store)
    run = jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    about, data = store.record("runs", run), dataset.load(store, made)
    assert set(about["files"]) == {"embedding.npz", "seed-0.npz", "seed-1.npz"}
    assert "test" not in json.dumps(about["validation"])
    saved = store.arrays("runs", run, "seed-1.npz")
    again = encode(restore(saved, data, Recipe.read(TINY)), data, "cpu")
    np.testing.assert_allclose(again["embedding"], saved["embedding"], atol=1e-5)


def test_the_same_command_gives_the_same_run_and_finishes_a_stopped_one(store, monkeypatch):
    from modelfactory import trainer

    made, fit, ran = freeze(store), trainer.fit, []

    def stop_at_seed_1(data, recipe, seed, device):
        ran.append(seed)
        if seed == 1 and ran.count(1) == 1:
            raise KeyboardInterrupt
        return fit(data, recipe, seed, device)

    monkeypatch.setattr(trainer, "fit", stop_at_seed_1)
    with pytest.raises(KeyboardInterrupt):
        jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    assert store.names("runs") == []
    assert len(store.unfinished("runs")) == 1
    run = jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    assert ran == [0, 1, 1]
    assert jobs.train(store, "tiny", TINY, made, [1, 0], "cpu") == run
    assert ran == [0, 1, 1]


def test_later_seasons_never_reach_training(store):
    """Changing every row after the training years must leave the trained network alone."""
    from modelfactory.trainer import Recipe, fit

    data = dataset.load(store, freeze(store))
    late = data.split != TRAIN
    changed = dataset.Dataset(**{**vars(data), "x": np.where(late[:, None], 99, data.x).astype(np.float32)})
    a, b = (fit(d, Recipe.read(TINY), 0, "cpu") for d in (data, changed))
    assert all(np.array_equal(a[k], b[k]) for k in a if k.startswith("net."))
    assert not np.array_equal(a["embedding"][late], b["embedding"][late])


def test_a_retrained_map_is_turned_to_lie_on_its_parent(store):
    old = jobs.train(store, "tiny", TINY, freeze(store, seasons=range(2017, 2025)), [0, 1], "cpu")
    new = jobs.train(store, "tiny", TINY, freeze(store, seed=4), [0, 1], "cpu", parent=old)
    maps = store.arrays("runs", new, "embedding.npz")
    _, i, j = jobs.shared(store, new, old)
    target = jobs.whole_map(store, old)[j]
    before, after = (np.linalg.norm(maps[k][i] - target) for k in ("embedding", "in_parent_frame"))
    assert after < before
    assert store.record("runs", new)["parent"] == old


def test_training_needs_two_seeds_and_a_recipe_it_understands(store):
    made = freeze(store)
    with pytest.raises(StoreError, match="two seeds"):
        jobs.train(store, "tiny", TINY, made, [0, 0], "cpu")
    with pytest.raises(ValueError, match="colour"):
        jobs.train(store, "tiny", {**TINY, "colour": 1}, made, [0, 1], "cpu")
    with pytest.raises(ValueError, match="heads"):
        jobs.train(store, "tiny", {**TINY, "heads": 3}, made, [0, 1], "cpu")


def test_a_busy_graphics_card_is_refused(monkeypatch):
    class Answer:
        stdout = "6454\n"

    monkeypatch.setattr(jobs.subprocess, "run", lambda *a, **k: Answer)
    with pytest.raises(StoreError, match="in use"):
        jobs.card_is_free()


# --- bringing in, judging, the command line -----------------------------------------


def bring_in(store: Store, tmp_path: Path, made: str, e: np.ndarray, name: str, through: int | None = 2021) -> str:
    data = dataset.load(store, made)
    back = np.arange(len(e))[::-1]  # another order, so only the keys can match rows
    seasons = [f"{s}-xx" for s in data.season_start[back]]
    np.savez(tmp_path / "e.npz", E=e[back], player_id=data.player_id[back], season=seasons)
    return jobs.add(store, name, tmp_path / "e.npz", made, "a test", through)


def test_rows_from_elsewhere_are_matched_by_player_and_season(store, tmp_path):
    made = freeze(store)
    x = dataset.load(store, made).x
    np.testing.assert_array_equal(jobs.whole_map(store, bring_in(store, tmp_path, made, x, "same")), x)


def test_a_file_that_lacks_a_row_is_refused(store, tmp_path):
    made = freeze(store)
    np.savez(tmp_path / "short.npz", E=np.ones((1, 4)), player_id=[1], season=["2017-18"])
    with pytest.raises(StoreError, match="no row for"):
        jobs.add(store, "short", tmp_path / "short.npz", made, "")


def test_the_verdict_needs_an_interval_clear_of_zero(store, tmp_path):
    made = freeze(store, noise=1.5)
    data = dataset.load(store, made)
    truth = np.eye(PLAYERS)[data.player_id - 1]
    best = bring_in(store, tmp_path, made, truth, "best")
    raw = bring_in(store, tmp_path, made, data.x @ random_turn(6).astype(np.float32), "raw")
    assert jobs.judge(store, best, raw)["verdict"] == "BETTER"
    assert jobs.judge(store, raw, best)["verdict"] == "WORSE"
    assert jobs.judge(store, raw, None)["verdict"] == "NOT PROVEN"


@pytest.mark.parametrize(("through", "verdict"), [(2021, "BETTER"), (2022, "NOT COMPARABLE"), (None, "NOT COMPARABLE")])
def test_a_run_that_may_have_seen_the_answers_is_not_ranked(store, tmp_path, through, verdict):
    made = freeze(store, noise=1.5)
    data = dataset.load(store, made)
    best = bring_in(store, tmp_path, made, np.eye(PLAYERS)[data.player_id - 1], "best", through)
    assert jobs.judge(store, best, None)["verdict"] == verdict


def test_height_and_draft_slot_are_the_answer_to_beat(store):
    keys = [(p, s) for p in range(1, 41) for s in range(2020, 2025)]
    rng = np.random.default_rng(0)
    height = rng.normal(size=41)
    x = np.array([[rng.normal(), height[p], height[-p]] for p, _ in keys])
    made = dataset.freeze(
        store, "facts", keys=keys, x=x, mask=np.ones_like(x), label=[-1] * len(keys), name=[""] * len(keys),
        features=["PTS", "PLAYER_HEIGHT_INCHES", "DRAFT_NUMBER"], targets=["PTS"], about={},
    )  # fmt: skip
    run = jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    found = jobs.judge(store, run, None)
    assert (found["b"], found["verdict"]) == ("fixed_facts", "WORSE")


def test_runs_asked_different_questions_are_not_ranked(store):
    a = jobs.train(store, "tiny", TINY, freeze(store), [0, 1], "cpu")
    b = jobs.train(store, "tiny", TINY, freeze(store, players=PLAYERS - 1), [0, 1], "cpu")
    with pytest.raises(StoreError, match="different questions"):
        jobs.judge(store, a, b)
    assert jobs.compare(store, a, b)["seeds"]


def test_opening_the_test_split_is_counted(store, tmp_path):
    made = freeze(store)
    run = bring_in(store, tmp_path, made, dataset.load(store, made).x, "raw")
    assert "test_opened" not in jobs.judge(store, run, None)
    assert [jobs.judge(store, run, None, final=True)["test_opened"] for _ in range(2)] == [1, 2]


def test_an_edited_file_is_noticed(store, tmp_path, capsys):
    made = freeze(store)
    run = bring_in(store, tmp_path, made, dataset.load(store, made).x, "raw")
    where = ["--store", str(store.root)]
    assert model_factory.main([*where, "verify"]) == 0
    np.savez(store.folder("runs", run) / "embedding.npz", embedding=np.ones((1, 1)))
    assert model_factory.main([*where, "verify"]) == 1
    assert model_factory.main([*where, "judge", run]) == 4
    assert "does not match its record" in capsys.readouterr().out


def test_the_whole_line_from_the_command_line(store, capsys):
    where, old, new = ["--store", str(store.root)], freeze(store), freeze(store, seed=1)

    def last_run() -> str:
        return next(line for line in capsys.readouterr().out.splitlines() if line.startswith("smoke-"))

    assert model_factory.main([*where, "train", "smoke", old, "--seeds", "0", "1"]) == 0
    a = last_run()
    assert model_factory.main([*where, "retrain", a, new]) == 0
    b = last_run()
    assert model_factory.main([*where, "retrain", a, old]) == 4
    assert model_factory.main([*where, "compare", a, b]) == 0
    assert "seeds of one run" in capsys.readouterr().out
    assert (store.root / "comparisons" / f"{a}--{b}.json").exists()
    assert model_factory.main([*where, "judge", a, b]) in (0, 1)
    assert model_factory.main([*where, "board"]) == 0
    assert model_factory.main([*where, "train", "no-such-recipe", old]) == 4
    with pytest.raises(SystemExit) as stop:
        model_factory.main([*where, "paint"])
    assert stop.value.code == 5

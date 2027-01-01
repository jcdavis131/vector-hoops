"""The model factory: frozen datasets, runs, the Procrustes comparison and the verdict.

Players here are made up to exercise the rules, in a temporary folder. The
trainer runs for a few steps on the processor; no test needs a graphics card.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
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


def freeze(
    store: Store, seed: int = 0, noise: float = 0.3, players: int = PLAYERS, seasons=SEASONS, train_through=2021
) -> str:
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
        train_through=train_through,
    )


def random_turn(size: int, seed: int = 0) -> np.ndarray:
    return np.linalg.qr(np.random.default_rng(seed).normal(size=(size, size)))[0]


# --- datasets -------------------------------------------------------------------


def test_a_dataset_is_named_by_its_content(store):
    assert freeze(store) == freeze(store) != freeze(store, seed=1)


def test_the_name_covers_what_the_columns_mean(store):
    def named(features: list[str], targets: list[str], **more: int) -> str:
        x = np.eye(3)
        keys = [(p, 2020) for p in range(3)]
        return dataset.freeze(
            store, "m", keys=keys, x=x, mask=np.ones_like(x), label=[0] * 3, name=[""] * 3,
            features=features, targets=targets, about={}, **more,
        )  # fmt: skip

    names = [
        named(list("abc"), ["a"]),
        named(list("abd"), ["a"]),
        named(list("abc"), ["b"]),
        named(list("abc"), ["a"], train_through=2023),
    ]
    assert len(set(names)) == 4


def test_the_split_follows_the_season_and_the_next_row_is_a_year_later(store):
    data = dataset.load(store, freeze(store))
    of = dict(zip(data.season_start.tolist(), data.split.tolist(), strict=True))
    assert (of[2021], of[2022], of[2023], of[2024]) == (TRAIN, VAL, VAL, TEST)
    later = dataset.load(store, freeze(store, train_through=2023))
    assert set(later.season_start[later.split == VAL]) == {2024, 2025}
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

    def publish(season: str, games: int, last_game: str, built_at: str) -> None:
        who = {
            "season": season,
            "season_type": "regular",
            "games": games,
            **dict.fromkeys(BOX, 5),
            "known_at": last_game,
        }
        players = [{**who, "player_id": p, "seconds": 60_000 + p, "started": 0} for p in (1, 2)]
        players.append({**players[0], "player_id": 3, "seconds": 60})
        box = [{"game_id": f"00{season[2:4]}", "player_id": 1, "name": "One", "game_date": last_game}]
        tables = {"player_season_totals": players, "player_games": box}
        lake.publish("s", season, tables, {"code": "", "parents": {}, "built_at": built_at})

    publish("1998-99", 50, "1999-05-05", "2026-12-01T00:00:00Z")  # short, but over
    publish("2024-25", 82, "2025-04-13", "2025-04-14T00:00:00Z")  # built before the playoffs ended
    publish("2025-26", 62, "2026-03-01", "2026-12-01T00:00:00Z")

    def frozen(before: str) -> set[tuple[int, int]]:
        return set(dataset.load(store, dataset.from_lake(store, lake, before)).keys())

    assert frozen("2026-03-06") == {(1, 1998), (2, 1998)}
    assert frozen("2026-08-01") == {(1, 1998), (2, 1998), (1, 2025), (2, 2025)}
    with pytest.raises(StoreError, match="no finished season"):
        dataset.from_lake(store, lake, "1999-06-01")


# --- measures -------------------------------------------------------------------


def test_a_question_belongs_to_the_season_of_its_answer(store):
    data = dataset.load(store, freeze(store))
    assert set(data.season_start[measure.queries(data, VAL)]) == {2021, 2022}
    assert set(data.season_start[measure.queries(data, TEST)]) == {2023, 2024}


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


NO_LUCK = {"mrr": 0.0}


def test_the_interval_covers_no_difference_when_there_is_none():
    rng = np.random.default_rng(3)
    player = np.repeat(np.arange(60), 2)
    ours, theirs = ({"mrr": rng.random(120)} for _ in range(2))
    gap = measure.difference(ours, theirs, player, NO_LUCK)["mrr"]
    assert gap["low"] < 0 < gap["high"]
    better = {"mrr": theirs["mrr"] + 0.2}
    assert measure.difference(better, theirs, player, NO_LUCK)["mrr"] == {"by": 0.2, "low": 0.2, "high": 0.2}
    assert measure.difference(better, theirs, player, {"mrr": 0.3})["mrr"] == {"by": 0.2, "low": -0.1, "high": 0.5}


def test_ten_seasons_of_one_player_are_not_ten_players():
    each = np.random.default_rng(0).normal(size=30)
    width = [
        (lambda g: g["high"] - g["low"])(
            measure.difference({"mrr": np.repeat(each, 10)}, {"mrr": np.zeros(300)}, who, NO_LUCK)["mrr"]
        )
        for who in (np.repeat(np.arange(30), 10), np.arange(300))
    ]
    assert width[0] > 2.5 * width[1]


def test_luck_grows_with_the_gap_between_seeds():
    ranks = [np.array([0, 1]), np.array([1, 1]), np.array([0, 0])]  # mrr 0.75, 0.5, 1
    sd = 0.25
    assert measure.luck([ranks], [3], "mrr") == pytest.approx(4.30 * sd / 3**0.5)
    assert measure.luck([ranks, ranks], [3, 3], "mrr") == pytest.approx(2.78 * sd * (2 / 3) ** 0.5)
    assert measure.luck([ranks, []], [3, 3], "mrr") == pytest.approx(4.30 * sd * (2 / 3) ** 0.5)
    assert measure.luck([ranks, []], [3, 1], "mrr") == pytest.approx(4.30 * sd * (4 / 3) ** 0.5)
    assert measure.luck([[], []], [1, 1], "mrr") is None


def test_a_steady_run_does_not_hide_a_shaky_one():
    shaky, steady = [np.array([0, 1]), np.array([1, 1]), np.array([0, 0])], [np.array([0, 1])] * 10
    alone = measure.luck([shaky], [3], "mrr")
    assert measure.luck([shaky, steady], [3, 10], "mrr") == pytest.approx(alone)
    assert measure.luck([steady, steady], [10, 10], "mrr") == 0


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


def test_the_turn_is_never_fitted_on_the_rows_it_is_measured_on(cloud):
    other = cloud @ random_turn(5)
    other[HELD] = cloud[HELD] @ random_turn(5, 9)
    honest = align.procrustes(cloud, other, FIT, HELD)[0]
    assert honest > 2 * align.procrustes(cloud, other, HELD, HELD)[0] + 0.5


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


# --- goals ------------------------------------------------------------------------


def test_the_goals_match_a_count_by_hand():
    torch = pytest.importorskip("torch")
    from modelfactory import trainer

    now = torch.tensor([[1.0, 0], [0, 1], [1, 0]])
    later = torch.tensor([[1.0, 0], [0, 1], [0, 1]])
    # Rows 0 and 2 are one player, so neither is a wrong answer for the other.
    close = now @ later.T
    want = []
    for m in (close, close.T):
        for i, others in enumerate(([1], [0, 2], [1])):
            want.append(float(torch.logsumexp(m[i][[i, *others]], 0) - m[i][i]))
    found = trainer.find_next(now, later, torch.tensor([7, 8, 7]), 1.0)
    assert float(found) == pytest.approx(np.mean(want), abs=1e-6)

    e = torch.tensor([[1.0, 0], [1, 0], [0, 1]])
    apart, together = (float(trainer.same_style(e, torch.tensor(label), 1.0)) for label in ([0, 1, 0], [0, 0, 1]))
    assert together == pytest.approx(2 / 3 * np.log(1 + np.exp(-1)), abs=1e-6) and apart > together > 0
    assert float(trainer.same_style(e, torch.tensor([-1, -1, -1]), 1.0)) == 0

    guess, truth = torch.tensor([[0.0, 0]]), torch.tensor([[0.5, 9]])
    assert float(trainer.foresight(guess, truth, torch.tensor([[1.0, 0]]))) == pytest.approx(0.125)


def test_the_second_goal_learns_next_season_not_this_one(store):
    from modelfactory import trainer

    keys = [(p, s) for p in range(1, 61) for s in range(2019, 2023)]
    x = np.array([[1.0 if s % 2 else -1.0, 1.0] for _, s in keys])
    made = dataset.freeze(
        store, "flip", keys=keys, x=x, mask=np.ones_like(x), label=[-1] * len(keys), name=[""] * len(keys),
        features=["a", "b"], targets=["a"], about={},
    )  # fmt: skip
    data = dataset.load(store, made)
    recipe = trainer.Recipe.read({**TINY, "epochs": 80, "rate": 0.01, "dropout": 0.0, "style": 0, "next_season": 5.0})
    guess = trainer.fit(data, recipe, 0, "cpu")["next_season"][:, 0]
    assert (np.sign(guess) == -data.x[:, 0]).all()


def test_the_next_season_error_counts_what_was_measured_and_when(store):
    data = dataset.load(store, freeze(store))
    after, q = data.next_row(), measure.queries(data, VAL)
    perfect = np.zeros((len(after), 2))
    perfect[q] = data.x[after[q]][:, data.targets]
    found = jobs._foresight(data, [perfect], VAL)
    assert found["model"] == 0 < found["repeat_last"]
    data.mask[after[q[0]], 0] = 0
    perfect[q[0], 0] = 1e6
    assert jobs._foresight(data, [perfect], VAL)["model"] == 0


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


@pytest.mark.parametrize("harm", ["copied", "cut"])
def test_a_seed_that_is_not_its_own_is_trained_again(store, monkeypatch, harm):
    from modelfactory import trainer

    made, fit = freeze(store), trainer.fit

    def stop(data, recipe, seed, device):
        if seed == 1:
            raise KeyboardInterrupt
        return fit(data, recipe, seed, device)

    monkeypatch.setattr(trainer, "fit", stop)
    with pytest.raises(KeyboardInterrupt):
        jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    monkeypatch.setattr(trainer, "fit", fit)
    folder = store.folder("runs", store.unfinished("runs")[0])
    whole = (folder / "seed-0.npz").read_bytes()
    if harm == "copied":
        (folder / "seed-1.npz").write_bytes(whole)
        (folder / "seed-1.json").write_bytes((folder / "seed-0.json").read_bytes())
    else:
        (folder / "seed-0.npz").write_bytes(whole[:100])
    run = jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    a, b = jobs.seed_maps(store, run)
    assert not np.array_equal(a, b)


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
    third = jobs.train(store, "tiny", TINY, freeze(store, seed=5), [0, 1], "cpu", parent=new)
    grand = store.arrays("runs", third, "embedding.npz")
    on_child = grand["embedding"] @ align.turn(grand["embedding"].astype(float), maps["in_parent_frame"].astype(float))
    np.testing.assert_allclose(grand["in_parent_frame"], on_child, atol=1e-4)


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
    np.savez(tmp_path / "short.npz", E=np.ones((2, 4)), player_id=[1, 1], season=["2017-18"] * 2)
    with pytest.raises(StoreError, match="two rows"):
        jobs.add(store, "short", tmp_path / "short.npz", made, "")


def test_saying_more_about_a_run_makes_another_run(store, tmp_path):
    made = freeze(store)
    x = dataset.load(store, made).x
    unknown, known = (bring_in(store, tmp_path, made, x, "same", t) for t in (None, 2021))
    assert unknown != known
    assert store.record("runs", unknown)["trained_through"] is None
    with pytest.raises(StoreError, match="will not be replaced"):
        store.save("runs", known, {}, {})


def with_seeds(store: Store, made: str, maps: list[np.ndarray], name: str) -> str:
    """A finished run holding these maps as its seeds."""
    files = {f"seed-{i}.npz": {"embedding": np.asarray(e, np.float32)} for i, e in enumerate(maps)}
    files["embedding.npz"] = {"embedding": align.average(maps)}
    store.save("runs", name, {"dataset": made, "seeds": list(range(len(maps))), "trained_through": 2021}, files)
    return name


def test_the_verdict_needs_an_interval_clear_of_zero(store):
    made = freeze(store, noise=1.5)
    data = dataset.load(store, made)
    truth = np.eye(PLAYERS)[data.player_id - 1]
    best = with_seeds(store, made, [truth, truth], "best")
    raw = with_seeds(store, made, [data.x, data.x @ random_turn(6)], "raw")
    assert jobs.judge(store, best, raw)["verdict"] == "BETTER"
    assert jobs.judge(store, raw, best)["verdict"] == "WORSE"
    assert jobs.judge(store, raw, None)["verdict"] == "NOT PROVEN"
    assert jobs.judge(store, best, best)["difference"]["mrr"]["by"] == 0


def test_a_gap_that_seeds_alone_can_make_is_not_proven(store, monkeypatch):
    made = freeze(store, noise=1.5)
    data = dataset.load(store, made)
    truth = np.eye(PLAYERS)[data.player_id - 1]
    noise = np.random.default_rng(0).normal(size=truth.shape)
    shaky = with_seeds(store, made, [truth, truth, noise], "shaky")
    steady = with_seeds(store, made, [truth, truth], "steady")
    raw = with_seeds(store, made, [data.x, data.x], "raw")
    assert jobs.judge(store, steady, raw)["verdict"] == "BETTER"
    assert jobs.judge(store, shaky, raw)["verdict"] == "NOT PROVEN"
    monkeypatch.setattr(measure, "luck", lambda *a: 0.0)
    assert jobs.judge(store, shaky, raw)["verdict"] == "BETTER"  # so it was the seeds that stopped it


def test_a_run_ties_with_its_own_averaged_map(store, tmp_path):
    made = freeze(store, noise=1.0)
    run = jobs.train(store, "tiny", TINY, made, [0, 1], "cpu")
    found = jobs.judge(store, run, bring_in(store, tmp_path, made, jobs.whole_map(store, run), "copy"))
    assert (found["verdict"], found["difference"]["mrr"]["by"]) == ("NOT PROVEN", 0)
    assert "kept no seeds" in found["doubts"][0]


def test_two_runs_without_seeds_prove_nothing(store, tmp_path):
    made = freeze(store, noise=1.5)
    data = dataset.load(store, made)
    best = bring_in(store, tmp_path, made, np.eye(PLAYERS)[data.player_id - 1], "best")
    found = jobs.judge(store, best, bring_in(store, tmp_path, made, data.x, "raw"))
    assert found["verdict"] == "NOT PROVEN"
    assert "luck" in found["doubts"][0]


@pytest.mark.parametrize(("through", "verdict"), [(2021, "BETTER"), (2022, "NOT COMPARABLE"), (None, "NOT COMPARABLE")])
def test_a_run_that_may_have_seen_the_answers_is_not_ranked(store, tmp_path, through, verdict):
    made = freeze(store, noise=1.5)
    data = dataset.load(store, made)
    best = bring_in(store, tmp_path, made, np.eye(PLAYERS)[data.player_id - 1], "best", through)
    raw = with_seeds(store, made, [data.x, data.x], "raw")
    assert jobs.judge(store, best, raw)["verdict"] == verdict


def test_height_and_draft_slot_are_the_answer_to_beat(store):
    keys = [(p, s) for p in range(1, 41) for s in range(2020, 2025)]
    rng = np.random.default_rng(0)
    height = rng.normal(size=41)
    x = np.array([[rng.normal(), height[p], height[-p]] for p, _ in keys])
    made = dataset.freeze(
        store, "facts", keys=keys, x=x, mask=np.ones_like(x), label=[-1] * len(keys), name=[""] * len(keys),
        features=["PTS", "PLAYER_HEIGHT_INCHES", "DRAFT_NUMBER"], targets=["PTS"], about={},
    )  # fmt: skip
    run = with_seeds(store, made, [rng.normal(size=(len(x), 4)) for _ in range(4)], "guesses")
    found = jobs.judge(store, run, None)
    assert (found["b"], found["verdict"]) == ("fixed_facts", "WORSE")


def test_runs_asked_different_questions_are_not_ranked(store):
    a = jobs.train(store, "tiny", TINY, freeze(store), [0, 1], "cpu")
    b = jobs.train(store, "tiny", TINY, freeze(store, players=PLAYERS - 1), [0, 1], "cpu")
    with pytest.raises(StoreError, match="different questions"):
        jobs.judge(store, a, b)
    assert jobs.compare(store, a, b)["seeds"]


def test_a_retrained_model_is_judged_on_seasons_neither_has_seen(store, tmp_path):
    """New data moves the split along: the old run never saw those seasons either."""
    old = jobs.train(store, "tiny", TINY, freeze(store, seasons=range(2017, 2026)), [0, 1], "cpu")
    longer = freeze(store, seasons=range(2017, 2027), train_through=2023)
    shorter = freeze(store, seasons=range(2017, 2026), train_through=2023)
    for made in (longer, shorter):
        new = jobs.train(store, "tiny", TINY, made, [0, 1], "cpu", parent=old)
        if made == shorter:
            looks = store.root / "test-looks.jsonl"
            before = len(looks.read_text().splitlines())
            bring_in(store, tmp_path, made, dataset.load(store, made).x, "added")
            assert "test_opened" in jobs.compare(store, new, old)
            before += 2
            for pair in ((new, old), (old, new)):
                found = jobs.judge(store, *pair)
                assert found["questions"] == 2 * PLAYERS
                assert found["split"] == "validation"  # of the new data, but still the test seasons
                before += 1
                assert found["test_opened"] == before
            assert jobs.compare(store, new, old)["by_season"].keys() == {"2024", "2025"}


def test_training_needs_later_seasons_to_check_on(store):
    with pytest.raises(StoreError, match="to check the model on"):
        jobs.train(store, "tiny", TINY, freeze(store, train_through=2025), [0, 1], "cpu")


def test_an_old_record_is_named_and_hides_nothing(store, capsys):
    old, new = freeze(store), freeze(store, seed=1)
    path = store.folder("datasets", old) / "record.json"
    record = json.loads(path.read_text())
    del record["itself"]
    path.write_text(json.dumps(record))
    assert model_factory.main(["--store", str(store.root), "board"]) == 0
    said = capsys.readouterr().out
    assert "older version" in said
    assert f"dataset {new}" in said


def test_only_the_direction_of_a_row_counts(store, tmp_path):
    made = freeze(store)
    x = dataset.load(store, made).x
    stretch = np.random.default_rng(0).lognormal(0, 0.6, (len(x), 1)).astype(np.float32)
    a, b = bring_in(store, tmp_path, made, x, "a"), bring_in(store, tmp_path, made, x * stretch, "b")
    found = jobs.compare(store, a, b)
    assert found["between"]["procrustes"] == pytest.approx(0, abs=1e-4)
    assert found["split"] == "validation" and set(found["by_season"]) == {"2022", "2023"}


def test_opening_the_test_split_is_counted(store, tmp_path):
    made = freeze(store)
    run = bring_in(store, tmp_path, made, dataset.load(store, made).x, "raw")
    assert "test_opened" not in jobs.judge(store, run, None)
    assert [jobs.judge(store, run, None, final=True)["test_opened"] for _ in range(2)] == [1, 2]
    assert set(jobs.compare(store, run, run, final=True)["by_season"]) == {"2024", "2025"}
    assert jobs.judge(store, run, None, final=True)["test_opened"] == 4


def test_looks_made_at_the_same_moment_are_all_counted(store):
    store.root.mkdir(parents=True)
    with ThreadPoolExecutor(4) as pool:
        counts = list(pool.map(lambda i: store.note_test_look(i=i), range(40)))
    assert sorted(counts) == list(range(1, 41))


def test_an_edited_file_is_noticed(store, tmp_path, capsys):
    made = freeze(store)
    run = bring_in(store, tmp_path, made, dataset.load(store, made).x, "raw")
    where = ["--store", str(store.root)]
    assert model_factory.main([*where, "verify"]) == 0
    np.savez(store.folder("runs", run) / "embedding.npz", embedding=np.ones((1, 1)))
    assert model_factory.main([*where, "verify"]) == 1
    assert model_factory.main([*where, "judge", run]) == 4
    assert "does not match its record" in capsys.readouterr().out
    record = store.folder("runs", run) / "record.json"
    record.write_text(record.read_text().replace("a test", "a fact"))
    assert model_factory.main([*where, "judge", run]) == 4
    assert "changed after it was written" in capsys.readouterr().out


def test_a_crash_is_not_an_answer(store, monkeypatch, capsys):
    monkeypatch.setattr(jobs, "judge", lambda *a, **k: {}["gone"])
    assert model_factory.main(["--store", str(store.root), "judge", "x"]) == 3
    assert "KeyError" in capsys.readouterr().err


def test_reading_goes_on_while_another_job_trains(store):
    freeze(store)
    where = ["--store", str(store.root)]
    with store.only_me():
        assert model_factory.main([*where, "board"]) == model_factory.main([*where, "verify"]) == 0
        assert model_factory.main([*where, "train", "smoke", store.names("datasets")[0]]) == 4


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

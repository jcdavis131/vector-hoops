"""The data factory: contracts, storage, the web client, policy, the line, and each source's own logic.

No test opens a connection. Rows here are made up to exercise the rules; none
of them can reach a real lake, which is a temporary folder in every test.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import random
import re
import sys
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import data_factory  # noqa: E402
from datafactory import lake as lake_module  # noqa: E402
from datafactory import (  # noqa: E402
    net,
    scaffold,
    wikipedia,  # noqa: E402
)
from datafactory import source as source_module  # noqa: E402
from datafactory.compile import compile_lake  # noqa: E402
from datafactory.contracts import TABLES, Column, Table, check_rows  # noqa: E402
from datafactory.lake import Lake, LakeError  # noqa: E402
from datafactory.policy import NotAllowedError, Rule, load_policy  # noqa: E402
from datafactory.releases import (  # noqa: E402
    API,
    due,
    flag,
    game_dates,
    known_game,
    none_missing,
    number,
    season_csv,
    whole_game,
)
from datafactory.runner import (  # noqa: E402
    BROKEN,
    CHECK_FAILED,
    FETCH_FAILED,
    NOT_ALLOWED,
    OK,
    Outcome,
    code_version,
    current_season,
    newest_season,
    run_batch,
)
from datafactory.source import Check, Job, Source, load_sources, share_check  # noqa: E402
from datafactory.sources import (  # noqa: E402
    nba_box_scores,
    nba_on_off,
    nba_rosters,
    nba_rotations,
    nba_schedule,
    nba_shots,
    wikipedia_bios,
)
from datafactory.wikitext import plain  # noqa: E402
from ingest import BlockedError, FetchError  # noqa: E402

SEASON = "2025-26"
HOME, AWAY = 1610612760, 1610612745


def game(n: int = 1, date: str = "2025-10-21") -> dict:
    return {
        "game_id": f"00225{n:05}",
        "season": SEASON,
        "season_type": "regular",
        "game_date": date,
        "home_team_id": HOME,
        "away_team_id": AWAY,
        "home_pts": 125,
        "away_pts": 124,
    }


@pytest.fixture
def lake(tmp_path):
    return Lake(tmp_path / "lake")


def publish(lake: Lake, rows: list[dict], source: str = "s") -> dict:
    return lake.publish(source, SEASON, {"games": rows}, {"code": "old", "parents": {}})


def games_file(lake: Lake, manifest: dict) -> Path:
    return lake.manifest_path(manifest["source"], SEASON).with_suffix("") / manifest["tables"]["games"]["file"]


def rule(**kw) -> Rule:
    base = {"name": "s", "state": "pilot", "modality": "tabular", "why": "", "terms": "", "terms_url": "", "max_mb": 1}
    return Rule(**{**base, "batches": (SEASON,), **kw})


def games_source(rows, ok=True) -> Source:
    return Source("s", "S", ("games",), lambda job: {"games": rows}, lambda job, t: [Check("own check", ok, "")])


# --- contracts ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("column", "bad"),
    [
        (Column("int"), True),
        (Column("int"), 1.0),
        (Column("float"), float("nan")),
        (Column("date"), "2025-13-01"),
        (Column("date"), "20251021"),
        (Column("str"), ""),
        (Column("int", low=0), -1),
        (Column("int", high=5), 6),
        (Column("str", allowed=("a",)), "b"),
        (Column("str", pattern=r"00\d"), "001\n"),
        (Column("bool"), 1),
        (Column("int"), None),
    ],
)
def test_a_bad_value_is_refused(column, bad):
    assert column.problem(bad)


def test_an_optional_value_may_be_missing_but_not_wrong():
    assert Column("int", required=False).problem(None) is None
    assert Column("int", required=False).problem("7")


def test_rows_are_rejected_with_reasons_and_only_good_ones_kept():
    rows = [game(1), game(1), {**game(2), "home_pts": -4}, {**game(3), "extra": 1}]
    checked = check_rows(TABLES["games"], rows, {})
    assert [r["game_id"] for r in checked.good] == ["0022500001"]
    assert checked.duplicates == 1
    assert [r["why"] for r in checked.rejected] == [
        ["duplicate key"],
        ["home_pts: below 0"],
        ["extra: undeclared column"],
    ]


def test_a_reference_to_a_missing_parent_is_rejected():
    team = {"game_id": "0022500001", "team_id": HOME, "game_date": "2025-10-21", "is_home": True}
    row = {**team, **dict.fromkeys(nba_box_scores.THEIR_NAME, 1)}
    assert check_rows(TABLES["team_games"], [row], {"games.game_id": {"0022500001"}}).good
    assert check_rows(TABLES["team_games"], [row], {}).rejected[0]["why"] == ["game_id: not in games.game_id"]


def test_every_table_must_say_when_its_rows_were_known():
    for column in (Column("int"), Column("date", required=False)):
        with pytest.raises(ValueError, match="required date"):
            Table("t", "x", "x", ("a",), {"a": column}, known_at="a")


# --- storage ------------------------------------------------------------------


def test_the_same_rows_in_any_order_give_the_same_file(lake):
    rows = [game(n) for n in range(1, 6)]
    one, two = (publish(lake, some)["tables"]["games"] for some in (rows, rows[::-1]))
    assert one == two
    assert (one["known_from"], one["rows"]) == ("2025-10-21", 5)


def test_an_edited_clean_file_is_an_error_not_data(lake):
    path = games_file(lake, publish(lake, [game()]))
    path.write_text(path.read_text(encoding="utf-8").replace("125", "126"), encoding="utf-8")
    with pytest.raises(LakeError, match="does not match"):
        list(lake.rows("games"))
    path.unlink()
    with pytest.raises(LakeError, match="does not match"):
        list(lake.rows("games"))


def test_a_damaged_manifest_is_an_error_not_a_first_run(lake):
    publish(lake, [game(n) for n in range(1, 101)])
    path = lake.manifest_path("s", SEASON)
    path.write_text('{"tables": ', encoding="utf-8")
    assert run_batch(games_source([game()]), SEASON, lake, rule(), offline=True).code == BROKEN
    assert path.read_text(encoding="utf-8") == '{"tables": '


@pytest.mark.parametrize("fails_at", [1, 2, 3])
def test_a_crash_while_publishing_leaves_all_of_the_old_batch(lake, monkeypatch, fails_at):
    team = {"team_id": HOME, "season": SEASON, "abbreviation": "OKC", "name": "Old", "known_at": "2025-07-01"}
    lake.publish("s", SEASON, {"games": [game()], "team_seasons": [team]}, {})
    calls = []

    def crash(real):
        def write(*args, **kw):
            calls.append(1)
            if len(calls) == fails_at:
                raise PermissionError("held open")
            return real(*args, **kw)

        return write

    for name in ("atomic_write_bytes", "atomic_write_json"):
        monkeypatch.setattr(lake_module, name, crash(getattr(lake_module, name)))
    with pytest.raises(PermissionError):
        lake.publish("s", SEASON, {"games": [game(2)], "team_seasons": [{**team, "name": "New"}]}, {})
    assert [g["game_id"] for g in lake.rows("games")] == ["0022500001"]
    assert [t["name"] for t in lake.rows("team_seasons")] == ["Old"]


def test_old_files_go_once_new_ones_are_published(lake):
    old, new = (games_file(lake, publish(lake, [game(n)])) for n in (1, 2))
    assert (old.exists(), new.exists()) == (False, True)


def test_two_runs_cannot_write_at_once(lake):
    with lake.only_me(), pytest.raises(LakeError, match="another run"), Lake(lake.root).only_me():
        pass
    with lake.only_me():
        pass


def test_raw_files_stay_inside_the_lake(lake):
    with pytest.raises(ValueError, match="outside"):
        lake.raw_path("s", SEASON, "../../../../elsewhere.txt")


def test_a_receipt_only_counts_for_the_bytes_it_describes(lake):
    path = lake.raw_path("s", SEASON, "a.csv")
    lake.save_raw(path, b"abc", url="https://x")
    assert lake.receipt(path)["bytes"] == 3
    path.write_bytes(b"abd")
    assert lake.receipt(path) is None


def test_known_before_leaves_out_the_cutoff_day_itself(lake):
    with pytest.raises(LakeError, match="never been published"):
        lake.known_before("games", "2025-10-22")
    publish(lake, [game(1, "2025-10-21"), game(2, "2025-10-22")])
    assert [g["game_id"] for g in lake.known_before("games", "2025-10-22")] == ["0022500001"]
    with pytest.raises(ValueError):
        lake.known_before("games", "October")


# --- the web client -----------------------------------------------------------


class Reply(io.BytesIO):
    def __init__(self, body: bytes, length: int | None = None):
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body) if length is None else length)}


def http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://x/a", code, "no", headers, None)


def client(*answers, max_bytes=1000):
    """A client whose server gives these answers in turn, and the pauses it took."""
    waits: list[float] = []
    queue = list(answers)

    def opener(request, timeout):
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return net.Client(max_bytes, opener=opener, sleep=waits.append, clock=lambda: 0.0), waits


def test_a_refusal_is_final():
    c, _ = client(http_error(403), Reply(b"never"))
    with pytest.raises(BlockedError):
        c.get("https://x/a")
    assert c.requests == 1


def test_a_passing_fault_is_retried_and_the_server_says_how_long_to_wait():
    c, waits = client(http_error(429, "7"), http_error(500), Reply(b"ok"))
    assert c.get("https://x/a") == b"ok"
    assert 7.0 in waits


def test_a_wrong_address_is_not_retried():
    c, _ = client(http_error(404))
    with pytest.raises(FetchError, match="404"):
        c.get("https://x/a")
    assert c.requests == 1


def test_a_cut_off_download_is_retried_and_never_kept():
    c, _ = client(*[Reply(b"half", length=8) for _ in range(net.RETRIES)])
    with pytest.raises(FetchError, match="4 of 8"):
        c.get("https://x/a")


def test_the_size_limit_covers_the_whole_run():
    c, _ = client(Reply(b"x" * 600), Reply(b"x" * 600))
    c.get("https://x/a")
    with pytest.raises(FetchError, match="limit"):
        c.get("https://x/b")


def test_only_https_is_allowed():
    c, _ = client(Reply(b"x"))
    with pytest.raises(FetchError, match="https"):
        c.get("file:///etc/passwd")


def test_a_redirect_may_not_leave_https():
    handler = net._HttpsOnly()
    request = urllib.request.Request("https://x/a")
    with pytest.raises(FetchError, match="only https"):
        handler.redirect_request(request, None, 302, "", {}, "http://x/b")
    assert handler.redirect_request(request, None, 302, "", {}, "https://y/b").full_url == "https://y/b"


def test_a_host_is_given_time_between_requests():
    c, waits = client(Reply(b"a"), Reply(b"b"))
    c.get("https://x/a")
    c.get("https://x/b")
    assert waits == [0.0, net.PAUSE_S]


def test_the_client_never_poses_as_a_browser(monkeypatch):
    monkeypatch.delenv(net.CONTACT_ENV, raising=False)
    assert "Mozilla" not in net.user_agent()
    assert "@" not in net.user_agent()
    assert "https://hoops.dumbmodel.com" in net.user_agent()
    monkeypatch.setenv(net.CONTACT_ENV, "https://example.org/data")
    assert "https://example.org/data" in net.user_agent()


# --- policy -------------------------------------------------------------------


def test_policy_states_decide_what_may_run():
    assert rule().allow(SEASON) == 1_000_000
    with pytest.raises(NotAllowedError, match="needs approval"):
        rule().allow("2024-25")
    for state in ("planned", "blocked"):
        with pytest.raises(NotAllowedError):
            rule(state=state, why="terms").allow(SEASON)
    assert rule(state="approved", decided_by="owner", decided_on="2026-12-31").allow("2024-25")
    with pytest.raises(ValueError, match="by whom"):
        rule(state="approved")


def test_every_source_has_a_policy_entry_and_every_allowed_entry_has_a_source():
    sources, policy = load_sources(), load_policy()
    assert set(sources) <= set(policy)
    assert {n for n, r in policy.items() if r.state in ("pilot", "approved")} <= set(sources)
    for name, r in policy.items():
        assert r.modality in {t.modality for t in TABLES.values()}, name
        if r.state != "planned":
            assert r.terms, name
            assert r.terms_url.startswith("https://"), name
        for batch in r.batches:
            assert re.fullmatch(sources[name].batch_pattern, batch), name


def test_sources_run_after_the_ones_they_read():
    done: set[str] = set()
    for s in load_sources().values():
        assert set(s.needs) <= done, s.name
        done |= set(s.tables)
    a = Source("a", "", ("games",), None, None, needs=("stints",))
    b = Source("b", "", ("stints",), None, None, needs=("games",))
    with pytest.raises(ValueError, match="circle"):
        source_module._parents_first({"a": a, "b": b})


# --- the line -----------------------------------------------------------------


def test_a_good_batch_is_published_with_its_checks(lake):
    out = run_batch(games_source([game()]), SEASON, lake, rule(), offline=True)
    assert (out.code, out.published) == (OK, {"games": 1})
    manifest = lake.manifest("s", SEASON)
    assert (manifest["tables"]["games"]["rows"], manifest["code"]) == (1, code_version(games_source([])))
    assert all(c["ok"] for c in manifest["checks"])


@pytest.mark.parametrize(
    "bad",
    [
        games_source([game(1), game(2)], ok=False),
        games_source([]),
        games_source([game(1), {**game(2), "home_pts": None}]),
        games_source([game(1), game(1)]),
    ],
    ids=["own check fails", "empty", "too many rejected", "duplicates"],
)
def test_a_failed_batch_publishes_nothing_and_keeps_the_last_good_one(lake, bad):
    run_batch(games_source([game(9)]), SEASON, lake, rule(), offline=True)
    out = run_batch(bad, SEASON, lake, rule(), offline=True, accept_shrink=True)
    assert out.code == CHECK_FAILED
    assert [g["game_id"] for g in lake.rows("games")] == ["0022500009"]


def test_a_batch_that_shrinks_needs_a_person_to_say_so(lake):
    run_batch(games_source([game(n) for n in range(1, 101)]), SEASON, lake, rule(), offline=True)
    small = games_source([game(n) for n in range(1, 90)])
    assert run_batch(small, SEASON, lake, rule(), offline=True).code == CHECK_FAILED
    assert run_batch(small, SEASON, lake, rule(), offline=True, accept_shrink=True).code == OK


def test_a_source_without_permission_never_gets_to_fetch(lake):
    def parse(job):
        raise AssertionError("ran without permission")

    s = Source("s", "S", ("games",), parse, None)
    for r in (None, rule(state="blocked", why="terms"), rule(batches=())):
        assert run_batch(s, SEASON, lake, r).code == NOT_ALLOWED


def test_a_failed_fetch_is_reported_as_one(lake):
    s = Source("s", "S", ("games",), lambda job: job.fetch("a", "https://x/a"), None)
    assert run_batch(s, SEASON, lake, rule(), offline=True).code == FETCH_FAILED


def test_a_file_the_parser_cannot_read_fails_its_batch_and_not_the_run(lake):
    s = Source("s", "S", ("games",), lambda job: {"games": [{}["game_id"]]}, None)
    out = run_batch(s, SEASON, lake, rule(), offline=True)
    assert (out.code, out.published) == (BROKEN, {})
    assert "KeyError" in out.message


def test_a_season_before_the_first_is_refused_by_name(lake):
    s = Source("s", "S", ("games",), None, None, first_season="2015-16")
    out = run_batch(s, "2014-15", lake, rule(batches=("2014-15",)), offline=True)
    assert (out.code, out.message) == (NOT_ALLOWED, "s has nothing before 2015-16")
    out = run_batch(s, "2025-27", lake, rule(batches=("2025-27",)), offline=True)
    assert (out.code, out.message) == (NOT_ALLOWED, "there is no season 2025-27 yet")


def test_one_text_cannot_be_published_in_two_batches(lake):
    doc = {c: "x" for c in ("doc_id", "title", "text", "licence")} | {
        "url": "https://x/a",
        "chars": 90,
        "season": SEASON,
    }
    doc |= {"player_id": 7, "kind": "biography", "written_at": "2025-09-01", "known_at": "2025-09-30"}
    s = Source("s", "S", ("documents",), lambda job: {"documents": [doc]}, lambda job, t: [])
    allowed = rule(batches=("a", "b"))
    assert run_batch(s, "a", lake, allowed, offline=True).code == OK
    assert run_batch(s, "a", lake, allowed, offline=True).code == OK, "again in its own batch is fine"
    assert run_batch(s, "b", lake, allowed, offline=True).code == CHECK_FAILED


def test_a_saved_answer_is_not_used_for_another_question(lake):
    c, _ = client(Reply(b"one"), Reply(b"two"))
    job = Job(games_source([]), "all", lake, c)
    ask = [job.fetch("a", "https://x/a", {"q": q}) for q in (1, 1, 2)]
    assert (ask, c.requests) == ([b"one", b"one", b"two"], 2)


def test_a_refused_reply_is_not_kept_and_the_next_run_asks_again(lake):
    c, _ = client(Reply(b'{"error": {"code": "maxlag"}}'), Reply(b"{}"))
    job = Job(games_source([]), "all", lake, c)
    with pytest.raises(FetchError, match="maxlag"):
        job.fetch("a", "https://x/a", refuse=wikipedia.api_error)
    assert job.fetch("a", "https://x/a", refuse=wikipedia.api_error) == b"{}"


def test_a_download_with_the_wrong_checksum_leaves_the_good_file(lake):
    good = hashlib.sha256(b"good").hexdigest()
    c, _ = client(Reply(b"good"), Reply(b"garbage"))
    Job(games_source([]), SEASON, lake, c).fetch("a", "https://x/a", sha256=good)
    with pytest.raises(FetchError, match="checksum"):
        Job(games_source([]), SEASON, lake, c, refresh=True).fetch("a", "https://x/a", sha256=good)
    assert Job(games_source([]), SEASON, lake, None).fetch("a", "https://x/a", sha256=good) == b"good"


def test_old_answers_are_asked_for_again(lake):
    c, _ = client(Reply(b"one"), Reply(b"two"), Reply(b"three"))
    job = Job(games_source([]), "all", lake, c)
    ages = [job.fetch("a", "https://x/a", max_age_h=h) for h in (1, 1, -1)]
    assert ages == [b"one", b"one", b"two"]
    job.refresh = True
    assert job.fetch("a", "https://x/a", max_age_h=1) == b"three"


def test_a_missing_parent_is_named(lake):
    s = Source("s", "S", ("games",), None, None, needs=("stints",))
    job = Job(s, SEASON, lake, None)
    assert job.rows("stints", optional=True) == []
    with pytest.raises(FetchError, match="stints 2025-26 is not published yet"):
        job.rows("stints")


def test_rows_a_failed_run_rejects_are_kept_apart(lake):
    bad = {**game(2), "home_pts": -1}
    run_batch(games_source([game(n) for n in range(10, 210)] + [bad]), SEASON, lake, rule(), offline=True)
    kept = lake.manifest("s", SEASON)["set_aside"]["games"]
    run_batch(games_source([bad]), SEASON, lake, rule(), offline=True)
    assert lake.manifest("s", SEASON)["set_aside"]["games"] == kept
    assert "below 0" in (lake.root / "failed" / "s" / SEASON / "games.jsonl").read_text(encoding="utf-8")


def test_a_source_must_declare_what_it_reads(lake):
    with pytest.raises(ValueError, match="needs"):
        Job(games_source([]), SEASON, lake, None).rows("stints")


def test_nothing_to_compare_is_a_failed_check():
    assert not share_check("x", 0, 0, 0.5).ok


# --- release files ------------------------------------------------------------


def release_job(lake, body: bytes, digest: str):
    asset = {"name": "f_2026.csv", "digest": digest, "browser_download_url": "https://x/f"}
    listing = json.dumps({"assets": [asset]}).encode()
    c, _ = client(Reply(listing), Reply(body), Reply(listing), Reply(body))  # asked twice when they differ
    return Job(games_source([]), SEASON, lake, c)


def test_a_release_file_must_match_its_published_checksum(lake):
    body = b"a,b\n1,2\n"
    good = "sha256:" + hashlib.sha256(body).hexdigest()
    assert list(season_csv(release_job(lake, body, good), "t", "f_{year}.csv", ("a",))) == [{"a": "1", "b": "2"}]


@pytest.mark.parametrize("digest", ["sha256:" + "0" * 64, "", None])
def test_a_wrong_or_missing_checksum_is_refused(lake, digest):
    with pytest.raises(FetchError, match="checksum"):
        list(season_csv(release_job(lake, b"a\n1\n", digest), "t", "f_{year}.csv", ("a",)))
    assert API.startswith("https://")


def test_a_renamed_column_is_an_error_not_a_column_of_blanks(lake):
    body = b"a\n1\n"
    with pytest.raises(FetchError, match="no column"):
        season_csv(release_job(lake, body, "sha256:" + hashlib.sha256(body).hexdigest()), "t", "f_{year}.csv", ("b",))


def test_text_becomes_numbers_without_guessing():
    assert [number(t) for t in ("12", "12.0", "0.5", "", None)] == [12, 12, 0.5, None, None]
    assert (flag("true"), flag("FALSE")) == (True, False)
    with pytest.raises(ValueError):
        number("n/a")
    with pytest.raises(ValueError):
        flag("yes")


@pytest.mark.parametrize(("over", "expected"), [(False, {1, 2}), (True, {1, 2, 3})])
def test_the_newest_games_of_a_running_season_may_still_be_on_their_way(lake, monkeypatch, over, expected):
    publish(lake, [game(1, "2025-12-01"), game(2, "2025-12-23"), game(3, "2025-12-30")])
    monkeypatch.setattr("datafactory.releases.is_final", lambda season: over)
    source = Source("child", "C", ("team_seasons",), lambda job: {}, lambda job, t: [], needs=("games",))
    assert due(Job(source, SEASON, lake, None)) == {f"002250000{i}" for i in expected}


def on_off_rows(game_id: str, players: range) -> list[dict]:
    margin = {"minutes_on": 24.0, "minutes_off": 24.0, "pts_on": 60, "pts_off": 65, "opp_pts_on": 60}
    return [{"game_id": game_id, "player_id": p, "team_id": HOME, **margin} for p in players]


def test_a_recent_game_may_be_missing_from_on_off_but_never_half_there(lake, monkeypatch):
    late, old = game(2, "2025-12-30"), game(1, "2025-12-01")
    box = [
        {"game_id": g["game_id"], "player_id": p, "seconds": 1440, "plus_minus": 0}
        for g in (old, late)
        for p in range(10)
    ]
    job = Job(nba_on_off.SOURCE, SEASON, lake, None)
    monkeypatch.setattr(job, "rows", lambda table: {"games": [old, late], "player_games": box}[table])
    monkeypatch.setattr("datafactory.releases.is_final", lambda season: False)

    def here(late_players: int) -> bool:
        rows = on_off_rows(old["game_id"], range(10)) + on_off_rows(late["game_id"], range(late_players))
        checks = nba_on_off.checks(job, {"on_off_games": rows})
        return next(c.ok for c in checks if c.name == "players who played are here")

    assert (here(0), here(5), here(10)) == (True, False, True)


@pytest.mark.parametrize(
    ("overdue", "newest", "asked", "ok"),
    [
        (15, "2025-12-30", "2025-12-31", True),
        (16, "2025-12-30", "2025-12-31", False),
        (0, "2026-04-25", "2026-05-20", False),  # stopped in the playoffs, whose later rounds nobody lists ahead
        (0, "2026-06-13", "2026-07-20", True),  # the season is played out
        (0, "2026-05-28", "2026-07-20", False),
        (0, "2026-02-12", "2026-02-19", True),  # the all-star break
    ],
)
def test_a_schedule_that_stops_being_updated_is_noticed(lake, monkeypatch, overdue, newest, asked, ok):
    monkeypatch.setattr("datafactory.sources.nba_schedule.is_final", lambda season: False)
    listing = {"file": f"{nba_schedule.RELEASE}.json", "fetched_at": f"{asked}T00:00:00Z"}
    job = Job(nba_schedule.SOURCE, SEASON, lake, None, inputs=[listing])
    job.skipped[nba_schedule.OVERDUE] = overdue
    checks = nba_schedule.checks(job, {"games": [game(date=newest)], "team_seasons": []})
    assert next(c.ok for c in checks if c.name == "results keep coming") is ok


def test_a_result_is_overdue_a_week_after_its_game(lake, monkeypatch):
    names = {
        f"{s}_team_{k}": v
        for s, i in (("home", HOME), ("away", AWAY))
        for k, v in {"id": i, "abbreviation": "A", "name": "B"}.items()
    }
    rows = [
        {**names, "game_id": "0022500001", "game_date": day, "home_pts": "", "away_pts": ""}
        for day in ("2025-12-20", "2025-12-29")
    ]
    monkeypatch.setattr(nba_schedule, "season_csv", lambda *a: rows)
    job = Job(
        nba_schedule.SOURCE,
        SEASON,
        lake,
        None,
        inputs=[{"file": f"{nba_schedule.RELEASE}.json", "fetched_at": "2025-12-31T00:00:00Z"}],
    )
    nba_schedule.parse(job)
    assert dict(job.skipped) == {nba_schedule.OVERDUE: 1, "not played yet": 1}


def test_a_nightly_job_moves_to_the_new_season_in_november():
    assert current_season(dt.date(2027, 10, 31)) == "2026-27"
    assert current_season(dt.date(2027, 11, 1)) == "2027-28"
    assert current_season(dt.date(2028, 1, 1)) == "2027-28"


def test_a_new_season_opens_in_september():
    assert newest_season(dt.date(2026, 8, 31)) == "2025-26"
    assert newest_season(dt.date(2026, 9, 1)) == "2026-27"


def test_one_season_runs_with_what_belongs_to_no_season(tmp_path, monkeypatch, capsys):
    ran = []
    policy = {"s": rule(batches=("2025-26", "2026-27")), "ids": rule(name="ids", batches=("all",))}
    sources = {n: Source(n, n, ("games",), None, None, batch_pattern=".*") for n in policy}
    monkeypatch.setattr(data_factory, "load_policy", lambda: policy)
    monkeypatch.setattr(data_factory, "load_sources", lambda: sources)
    monkeypatch.setattr(data_factory, "run_batch", lambda s, b, *a, **k: ran.append((s.name, b)) or Outcome(s.name, b))
    assert data_factory.main(["--lake", str(tmp_path), "run", "--season", "2026-27"]) == 0
    assert ran == [("s", "2026-27"), ("ids", "all")]
    ran.clear()
    monkeypatch.setattr(data_factory, "current_season", lambda: "2025-26")
    assert data_factory.main(["--lake", str(tmp_path), "run", "--season", "current"]) == 0
    assert ran == [("s", "2025-26"), ("ids", "all")]
    assert data_factory.main(["--lake", str(tmp_path), "run", "--season", "1999-00"]) == NOT_ALLOWED


def test_an_approved_source_may_backfill_an_older_season(tmp_path, monkeypatch):
    # Cameron, 2027-01-01: train on all allowed data. Approval opens older
    # seasons for run --season; a pilot stays on its listed batches, and a
    # source never runs before its first season.
    ran = []
    policy = {
        "s": rule(state="approved", decided_by="Cameron", decided_on="2027-01-01", batches=("2026-27",)),
        "late": rule(
            name="late", state="approved", decided_by="Cameron", decided_on="2027-01-01", batches=("2026-27",)
        ),
        "ids": rule(name="ids", batches=("all",)),
    }
    sources = {
        "s": Source("s", "s", ("games",), None, None),
        "late": Source("late", "late", ("games",), None, None, first_season="2015-16"),
        "ids": Source("ids", "ids", ("games",), None, None, batch_pattern="all"),
    }
    monkeypatch.setattr(data_factory, "load_policy", lambda: policy)
    monkeypatch.setattr(data_factory, "load_sources", lambda: sources)
    monkeypatch.setattr(data_factory, "run_batch", lambda s, b, *a, **k: ran.append((s.name, b)) or Outcome(s.name, b))
    assert data_factory.main(["--lake", str(tmp_path), "run", "--season", "2010-11"]) == 0
    assert ran == [("s", "2010-11"), ("ids", "all")]  # late starts 2015-16, so it is left out


def test_only_a_recent_game_may_wait_for_its_result(lake, monkeypatch):
    late = [
        {"game_id": f"002250000{n}", "season": SEASON, "game_date": day, "known_at": "2025-12-31"}
        for n, day in ((8, "2025-12-29"), (9, "2025-12-01"))
    ]
    lake.publish("s", SEASON, {"games": [game(1, "2025-12-28")], "unplayed_games": late}, {"code": "", "parents": {}})
    job = Job(nba_on_off.SOURCE, SEASON, lake, None)
    monkeypatch.setattr("datafactory.releases.is_final", lambda season: False)
    games, _, waiting = game_dates(job)
    assert waiting == {"0022500008"}
    assert known_game(job, games, waiting, "0022500001")
    assert not known_game(job, games, waiting, "0022500008")
    assert job.skipped == {"game ahead of the schedule's results": 1}
    for lost in ("0022500009", "0022500007", "0072500009"):  # its rows are rejected by the contract
        assert known_game(job, games, waiting, lost)
    monkeypatch.setattr("datafactory.releases.is_final", lambda season: True)
    for lost in ("0022500009", "0022500008"):  # listed without a result is no excuse either
        with pytest.raises(ValueError, match=lost):
            known_game(job, games, waiting, lost)


def test_the_list_of_unplayed_games_may_run_empty(lake):
    left = {"game_id": "0022500009", "season": SEASON, "game_date": "2025-12-30", "known_at": "2025-12-31"}
    for rows in ([left], []):
        source = Source(
            "s", "S", ("unplayed_games",), lambda job, rows=rows: {"unplayed_games": rows}, lambda job, t: []
        )
        assert run_batch(source, SEASON, lake, rule()).code == OK


def test_an_old_game_that_is_missing_is_named(lake, monkeypatch):
    publish(lake, [game(1, "2025-12-01"), game(2, "2025-12-02"), game(3, "2025-12-30")])
    monkeypatch.setattr("datafactory.releases.is_final", lambda season: False)
    source = Source("child", "C", ("team_seasons",), lambda job: {}, lambda job, t: [], needs=("games",))
    job = Job(source, SEASON, lake, None)
    assert none_missing(job, {"0022500001", "0022500002"}).ok
    gone = none_missing(job, {"0022500001"})
    assert not gone.ok
    assert "0022500002" in gone.detail
    assert none_missing(job, {"0022500001"}, few=1).ok


def test_a_recent_game_waits_until_both_box_files_have_it(lake, monkeypatch):
    games = [game(1, "2025-12-01"), game(2, "2025-12-30"), game(3, "2025-12-30")]
    ids = [g["game_id"] for g in games]
    stats = dict.fromkeys(nba_box_scores.THEIR_NAME.values(), "1") | {"minutes": "10:00", "team_id": str(HOME)}
    person = {"person_id": "1", "first_name": "A", "family_name": "B", "position": "", "plus_minus_points": "0"}
    files = {
        "nba_stats_player_boxscores": [{**stats, **person, "game_id": i} for i in ids[1:]],
        "nba_stats_team_boxscores": [{**stats, "side": "home", "game_id": i} for i in ids[:2]],
    }
    monkeypatch.setattr(nba_box_scores, "season_csv", lambda job, tag, name, columns: files[tag])
    monkeypatch.setattr("datafactory.releases.is_final", lambda season: False)
    job = Job(nba_box_scores.SOURCE, SEASON, lake, None)
    monkeypatch.setattr(job, "rows", lambda table: games if table == "games" else [])
    tables = nba_box_scores.parse(job)
    assert [r["game_id"] for r in tables["player_games"]] == ids[1:2]
    assert [r["game_id"] for r in tables["team_games"]] == ids[:2]  # an old game with half a box stays, and fails
    assert not next(c for c in nba_box_scores.checks(job, tables) if c.name == "games that are due are here").ok


def test_a_file_replaced_after_its_listing_is_asked_for_again(lake):
    new, name = b"a\n1\n", "x_2026.csv"

    def listing(body: bytes) -> bytes:
        asset = {
            "name": name,
            "digest": "sha256:" + hashlib.sha256(body).hexdigest(),
            "browser_download_url": "https://x.y/f",
        }
        return json.dumps({"assets": [asset]}).encode()

    answers = (listing(b"old"), new, listing(new), new)
    web, _ = client(*map(Reply, answers), max_bytes=10_000)
    job = Job(games_source([]), SEASON, lake, web)
    assert [r["a"] for r in season_csv(job, "t", "x_{year}.csv", ("a",))] == ["1"]


def test_what_was_built_on_a_changed_table_is_built_again(tmp_path, monkeypatch, capsys):
    ran = []
    lake = Lake(tmp_path)
    policy = {"ids": rule(name="ids", batches=("all",)), "bios": rule(name="bios", batches=("2025-26",))}
    sources = {n: Source(n, n, ("games",), None, None, batch_pattern=".*") for n in policy}
    lake.publish("ids", "all", {"games": [game(1)]}, {"code": "c", "parents": {}})
    lake.publish("bios", "2025-26", {"games": [game(2)]}, {"code": "c", "parents": {"ids/all/games": "before"}})

    def run_batch(source, batch, *a, offline=False, **k):
        ran.append((source.name, batch, offline))
        return Outcome(source.name, batch)

    monkeypatch.setattr(data_factory, "code_version", lambda s: "c")
    monkeypatch.setattr(data_factory, "load_policy", lambda: {**policy, "new": rule(name="new", batches=("2026-27",))})
    monkeypatch.setattr(
        data_factory, "load_sources", lambda: {**sources, "new": Source("new", "n", ("games",), None, None)}
    )
    monkeypatch.setattr(data_factory, "run_batch", run_batch)
    assert data_factory.main(["--lake", str(tmp_path), "run", "--season", "2026-27"]) == 0
    assert ran == [("ids", "all", False), ("new", "2026-27", False), ("bios", "2025-26", True)]


def test_a_whole_game_is_48_minutes_plus_overtimes():
    assert whole_game(14_400, 0)
    assert whole_game(14_400 + 3_000, 0)
    assert not whole_game(14_400 - 1_500, 15)
    assert not whole_game(14_400 + 700, 15)


# --- each source's own logic --------------------------------------------------


def test_box_score_and_roster_formats():
    assert nba_box_scores.clock_seconds("45:15") == 2715
    assert nba_rosters.acquired_on("Traded from LAC on 02/04/26") == "2026-02-04"
    assert nba_rosters.acquired_on("Draft Rights Trade") == nba_rosters.acquired_on(None) == ""
    assert (nba_rosters.inches("6-11"), nba_rosters.inches("")) == (83, None)
    assert nba_rosters.birth_date("JUN 30, 2003") == "2003-06-30"


def fake_team_game(rng: random.Random):
    """Seven players over 48 minutes with random swaps, and the margin at every moment."""
    margin = [0]
    for _ in range(2880):
        margin.append(margin[-1] + rng.choice((-2, 0, 0, 0, 0, 3)))
    on, bench = {p: 0 for p in range(1, 6)}, [6, 7]
    stints = []

    def leave(player, t):
        start = on.pop(player)
        stints.append((player, start, t))

    for t in sorted(rng.sample(range(1, 2880), 12)):
        out = rng.choice(sorted(on))
        leave(out, t)
        on[bench.pop(0)] = t
        bench.append(out)
    for player in list(on):
        leave(player, 2880)
    rows = [
        {
            "game_id": "0022500001",
            "team_id": HOME,
            "game_date": "2025-10-21",
            "player_id": p,
            "start_s": float(s),
            "end_s": float(e),
            "margin": margin[e] - margin[s],
        }
        for p, s, e in stints
    ]
    return rows, margin


def test_pairings_match_a_second_by_second_count():
    for seed in range(40):
        rng = random.Random(seed)
        stints, margin = fake_team_game(rng)
        rng.shuffle(stints)
        solved = nba_rotations.running_margin(stints)
        assert all(margin[int(t)] == m for t, m in solved.items())
        on = {p: [False] * 2880 for p in {s["player_id"] for s in stints}}
        for s in stints:
            for t in range(int(s["start_s"]), int(s["end_s"])):
                on[s["player_id"]][t] = True
        for row in nba_rotations.pair_rows(stints, solved):
            a, b = on[row["player_a"]], on[row["player_b"]]
            for cell, want in (
                ("both", (True, True)),
                ("a_only", (True, False)),
                ("b_only", (False, True)),
                ("neither", (False, False)),
            ):
                when = [t for t in range(2880) if (a[t], b[t]) == want]
                assert row[f"seconds_{cell}"] == len(when)
                assert row[f"margin_{cell}"] == sum(margin[t + 1] - margin[t] for t in when)


def test_contradicting_stints_keep_their_times_and_lose_their_margins():
    stints, _ = fake_team_game(random.Random(1))
    stints[0]["margin"] += 1
    assert nba_rotations.running_margin(stints) is None
    rows = list(nba_rotations.pair_rows(stints, None))
    assert all(r["margin_both"] is None and r["seconds_both"] >= 0 for r in rows)


def test_wikitext_becomes_sentences():
    page = (
        "{{Infobox|a={{b|c}}}}<!-- x -->'''Al Horford''' ({{lang|es|x}}; born June 3, 1986) is a [[Dominican]] "
        "[[Center (basketball)|center]].<ref name=a>no</ref><ref name=b/>\n[[File:a.jpg|thumb|with [[link]]]]\n"
        "== Early life ==\n* He was born.\n{| class=x\n| cell\n|}\n==References==\n{{reflist}} tail"
    )
    assert plain(page) == "Al Horford (x; born June 3, 1986) is a Dominican center.\nEarly life\nHe was born."


def test_a_section_of_numbers_goes_and_the_life_story_after_it_stays():
    page = "A.\n== Career statistics ==\nB\n=== NBA ===\nC\n==Personal life==\nD\n==References==\nE"
    assert plain(page) == "A.\nPersonal life\nD"


@pytest.mark.parametrize(
    ("template", "words"),
    [
        ("{{height|ft=6|in=2}}", "6 ft 2 in"),
        ("{{convert|5|ft|11|in|m|2}}", "5 ft 11 in"),
        ("{{cvt|223|lb}}", "223 lb"),
        ("{{nbay|2019}}", "2019\N{EN DASH}20"),
        ("{{nbay|1999|end}}", "2000"),
        ("{{NBA Year|1985|app=season}}", "1985\N{EN DASH}86 season"),
        ("{{NBA Finals Year|1959}}", "1959"),
        ("{{Win\N{EN DASH}loss record|w=67|l=15}}", "67\N{EN DASH}15"),
        ("{{winpct|40|42|record=y}}", "40\N{EN DASH}42"),
        ("{{winpct|16|1}}", ".941"),
        ("{{winpct|82|0}}", "1.000"),
        ("{{frac|5|1|2}}", "5 1/2"),
        ("{{frac|3|4}}", "3/4"),
        ("{{convert|23+3/4|ft}}", "23+3/4 ft"),
        ("{{as of|2025|7|lc=y}}", "as of July 2025"),
        ("{{nowrap|1=two words}}", "two words"),
        ("< 5 and y >", "< 5 and y >"),
        ("{{nowrap|[[Page|two words]]}}", "two words"),
        ("{{ill|Florian|de}}", "Florian"),
        ("{{citation needed|date=July 2025}}", ""),
    ],
)
def test_a_template_inside_a_sentence_keeps_its_words(template, words):
    assert plain(f"a {template} b") == " ".join(f"a {words} b".split())


def test_biographies_ask_for_the_page_as_it_was_and_refuse_later_text(lake, monkeypatch):
    asked = []
    revision = {"revid": 5, "timestamp": "2025-09-01T00:00:00Z", "slots": {"main": {"content": "x" * 90}}}
    reply = {
        "query": {"pages": [{"title": "Al Horford", "revisions": [revision]}], "rightsinfo": {"text": "CC BY-SA 4.0"}}
    }

    class FakeJob(Job):
        def rows(self, table, batch=None):
            return {
                "team_seasons": [{"team_id": HOME, "abbreviation": "OKC"}],
                "player_games": [
                    {"player_id": p, "team_id": t, "name": n, "game_date": d, "game_id": d}
                    for p, t, n, d in (
                        (7, HOME, "Al Horford", "2025-10-21"),
                        (8, HOME, "Moved Here", "2026-02-07"),
                        (8, AWAY, "Moved Here", "2025-10-21"),
                    )
                ],
                "entity_links": [{"player_id": 7, "system": "enwiki", "external_id": "Al Horford"}],
            }[table]

        def fetch(self, name, url, params=None, **kw):
            asked.append(params)
            return json.dumps(reply).encode()

    job = FakeJob(wikipedia_bios.SOURCE, f"{SEASON}.OKC", lake, None)
    (row,) = wikipedia_bios.parse(job)["documents"]
    assert (asked[0]["rvstart"], asked[0]["rvdir"]) == ("2025-09-30T23:59:59Z", "older")
    assert (row["written_at"], row["known_at"], row["player_id"]) == ("2025-09-01", "2025-09-30", 7)
    late = [{**row, "written_at": "2025-10-05"}]
    failed = {c.name for c in wikipedia_bios.checks(job, {"documents": late}) if not c.ok}
    assert "nothing written after the cut-off date" in failed
    assert wikipedia_bios.first_played_for(job) == {7: "Al Horford"}, "one who moved here belongs to his first team"
    with pytest.raises(FetchError, match="has not started"):
        wikipedia_bios.parse(FakeJob(wikipedia_bios.SOURCE, "2098-99.OKC", lake, None))


def test_a_surname_is_not_a_suffix_and_may_be_the_only_name():
    names = ("Nene", "Tim Hardaway Jr.", "Karl-Anthony Towns", "Luc Mbah a Moute")
    assert [wikipedia_bios.surname(n) for n in names] == ["nene", "hardaway", "towns", "moute"]


def test_margins_must_agree_with_the_box_score():
    stints, _ = fake_team_game(random.Random(2))
    box = {}
    for s in stints:
        key = (s["game_id"], s["player_id"])
        box[key] = box.get(key, 0) + s["margin"]
    assert nba_rotations.matches_box(stints, box)
    assert nba_rotations.matches_box(stints, {}), "a game without a box score has nothing to disagree with"
    assert not nba_rotations.matches_box(stints, {**box, (stints[0]["game_id"], 1): box[stints[0]["game_id"], 1] + 1})


def test_a_shot_knows_whether_its_ten_players_were_on_court():
    on_court = {p: [(HOME if p < 7 else AWAY, 0.0, 720.0)] for p in (1, 2, 3, 4, 5, 7, 8, 9, 10, 11)}
    on_court[6] = [(HOME, 720.0, 1440.0)]
    shot = {"team_id": HOME, "player_id": 1, "period": 1, "clock_s": 300.0}
    shot |= {f"off_{i}": i for i in range(1, 6)} | {f"def_{i}": i + 6 for i in range(1, 6)}
    assert nba_shots.lineup_ok(shot, on_court) is True
    assert nba_shots.lineup_ok({**shot, "off_5": 6}, on_court) is False, "he came on later"
    assert nba_shots.lineup_ok({**shot, "off_5": 6, "clock_s": 0.5}, on_court) is True, "swapped within the second"
    assert nba_shots.lineup_ok({**shot, "player_id": 7}, on_court) is False, "the shooter defends"
    assert nba_shots.lineup_ok({**shot, "off_5": None}, on_court) is False
    assert nba_shots.lineup_ok(shot, {}) is None
    assert [nba_shots.game_second(*at) for at in ((1, 720), (4, 0), (5, 300), (6, 0))] == [0, 2880, 2880, 3480]


# --- command line -------------------------------------------------------------


def test_the_command_line_reports_what_happened_in_its_exit_code(tmp_path, capsys):
    folder = ["--lake", str(tmp_path)]
    assert data_factory.main([*folder, "board"]) == OK
    assert data_factory.main([*folder, "run", "nba_schedule", SEASON, "--offline"]) == FETCH_FAILED
    # Approved sources may backfill older seasons (2027-01-01), but never
    # before a source began: rotations start in 2015-16.
    assert data_factory.main([*folder, "run", "nba_rotations", "2010-11"]) == NOT_ALLOWED
    assert "has nothing before 2015-16" in capsys.readouterr().out
    for wrong in (["run", "nba_schedule", "lately"], ["run", "nope"], ["run", "--bogus"]):
        with pytest.raises(SystemExit) as stop:
            data_factory.main([*folder, *wrong])
        assert stop.value.code == data_factory.USAGE
    with Lake(tmp_path).only_me():
        assert data_factory.main([*folder, "compile"]) == BROKEN


def test_a_batch_waits_when_its_parent_fails(tmp_path, capsys):
    assert data_factory.main(["--lake", str(tmp_path), "run", "--offline"]) == FETCH_FAILED
    assert "nba_box_scores 2025-26  not run, because nba_schedule 2025-26 did not pass" in capsys.readouterr().out
    (record,) = (tmp_path / "runs").glob("*.json")
    run = json.loads(record.read_text(encoding="utf-8"))
    assert len(run["planned"]) == len(run["outcomes"]) > 10
    assert run["finished_at"]


def test_verify_names_damage_and_whatever_is_out_of_date(tmp_path, capsys):
    lake, verify = Lake(tmp_path), ["--lake", str(tmp_path), "verify"]
    about = {"code": code_version(load_sources()["nba_schedule"]), "parents": {}}
    manifest = lake.publish("nba_schedule", SEASON, {"games": [game()]}, about)
    assert data_factory.main(verify) == OK
    child = {"code": code_version(load_sources()["nba_shots"]), "parents": {f"nba_schedule/{SEASON}/games": "before"}}
    lake.publish("nba_shots", SEASON, {"games": [game(2)]}, child)
    assert data_factory.main(verify) == CHECK_FAILED
    assert "games changed since" in capsys.readouterr().out
    lake.publish("nba_shots", SEASON, {"games": [game(2)]}, {**child, "code": "old"})
    assert data_factory.main(verify) == CHECK_FAILED
    assert "code changed since" in capsys.readouterr().out
    games_file(lake, manifest).unlink()
    assert data_factory.main(verify) == CHECK_FAILED
    assert "does not match its manifest" in capsys.readouterr().out


def test_compile_counts_what_is_known_of_each_team(lake, capsys):
    publish(lake, [game(1), game(2)])
    assert compile_lake(lake) == 0
    teams = [json.loads(x) for x in (lake.root / "compiled" / "teams.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(t["team_id"], t["rows"]["games"]) for t in teams] == [(AWAY, 2), (HOME, 2)]


def test_a_new_source_starts_out_not_allowed(tmp_path):
    policy = tmp_path / "policy.json"
    (tmp_path / "sources").mkdir()
    policy.write_text('{"readme": "r", "sources": {}}', encoding="utf-8")
    scaffold.new_source("my_source", policy)
    assert load_policy(policy)["my_source"].state == "planned"
    compile((tmp_path / "sources" / "my_source.py").read_text(encoding="utf-8"), "my_source.py", "exec")
    with pytest.raises(SystemExit):
        scaffold.new_source("my_source", policy)
    with pytest.raises(SystemExit):
        scaffold.new_source("../x", policy)

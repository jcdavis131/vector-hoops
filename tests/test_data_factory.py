"""The data factory: contracts, storage, the web client, policy, the line, and each source's own logic.

No test opens a connection. Rows here are made up to exercise the rules; none
of them can reach a real lake, which is a temporary folder in every test.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import re
import sys
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import data_factory  # noqa: E402
from datafactory import net, scaffold  # noqa: E402
from datafactory import source as source_module
from datafactory.compile import compile_lake  # noqa: E402
from datafactory.contracts import TABLES, Column, Table, check_rows  # noqa: E402
from datafactory.lake import Lake  # noqa: E402
from datafactory.policy import NotAllowedError, Rule, load_policy  # noqa: E402
from datafactory.releases import API, flag, number, season_csv, whole_game  # noqa: E402
from datafactory.runner import CHECK_FAILED, FETCH_FAILED, NOT_ALLOWED, OK, run_batch  # noqa: E402
from datafactory.source import Check, Job, Source, load_sources, share_check  # noqa: E402
from datafactory.sources import nba_box_scores, nba_rosters, nba_rotations, wikipedia_bios  # noqa: E402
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


def test_every_table_says_when_its_rows_were_known_or_why_not():
    for table in TABLES.values():
        assert bool(table.known_at) != bool(table.timeless)
        if table.known_at:
            assert table.columns[table.known_at].type == "date"
            assert table.columns[table.known_at].required
    with pytest.raises(ValueError, match="known_at"):
        Table("t", "x", "x", ("a",), {"a": Column("int")})


# --- storage ------------------------------------------------------------------


def test_the_same_rows_in_any_order_give_the_same_file(lake):
    rows = [game(n) for n in range(1, 6)]
    one = lake.publish(TABLES["games"], "s", SEASON, rows, {})
    two = lake.publish(TABLES["games"], "s", SEASON, rows[::-1], {})
    assert one["sha256"] == two["sha256"]
    assert (one["known_from"], one["rows"]) == ("2025-10-21", 5)


def test_an_edited_clean_file_is_an_error_not_data(lake):
    lake.publish(TABLES["games"], "s", SEASON, [game()], {})
    path = lake.clean_path("games", "s", SEASON)
    path.write_text(path.read_text(encoding="utf-8").replace("125", "126"), encoding="utf-8")
    with pytest.raises(RuntimeError, match="does not match"):
        list(lake.rows("games"))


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
    lake.publish(TABLES["games"], "s", SEASON, [game(1, "2025-10-21"), game(2, "2025-10-22")], {})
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


def test_the_client_never_poses_as_a_browser(monkeypatch):
    monkeypatch.delenv(net.CONTACT_ENV, raising=False)
    assert "Mozilla" not in net.user_agent()
    assert "@" not in net.user_agent()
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
    manifest = lake.manifest("games", "s", SEASON)
    assert manifest["rows"] == 1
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


def test_a_source_must_declare_what_it_reads(lake):
    with pytest.raises(ValueError, match="needs"):
        Job(games_source([]), SEASON, lake, None).rows("stints")


def test_nothing_to_compare_is_a_failed_check():
    assert not share_check("x", 0, 0, 0.5).ok


# --- release files ------------------------------------------------------------


def release_job(lake, body: bytes, digest: str):
    asset = {"name": "f_2026.csv", "digest": digest, "browser_download_url": "https://x/f"}
    c, _ = client(Reply(json.dumps({"assets": [asset]}).encode()), Reply(body))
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


def test_a_whole_game_is_48_minutes_plus_overtimes():
    assert whole_game(14_400, 0)
    assert whole_game(14_400 + 3_000, 0)
    assert not whole_game(14_400 - 1_500, 15)
    assert not whole_game(14_400 + 700, 15)


# --- each source's own logic --------------------------------------------------


def test_box_score_and_roster_formats():
    assert nba_box_scores.clock_seconds("45:15") == 2715
    assert nba_box_scores.clock_seconds("") == 0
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
    assert plain(page) == "Al Horford (born June 3, 1986) is a Dominican center.\nEarly life\nHe was born."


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
                    {"player_id": 7, "team_id": HOME, "name": "Al Horford"},
                    {"player_id": 8, "team_id": AWAY, "name": "B C"},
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
    with pytest.raises(FetchError, match="has not started"):
        wikipedia_bios.parse(FakeJob(wikipedia_bios.SOURCE, "2098-99.OKC", lake, None))


# --- command line -------------------------------------------------------------


def test_the_command_line_reports_what_happened_in_its_exit_code(tmp_path, capsys):
    folder = ["--lake", str(tmp_path)]
    assert data_factory.main([*folder, "board"]) == OK
    assert data_factory.main([*folder, "run", "nba_schedule", SEASON, "--offline"]) == FETCH_FAILED
    assert data_factory.main([*folder, "run", "nba_schedule", "1996-97"]) == NOT_ALLOWED
    assert "needs approval" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        data_factory.main([*folder, "run", "nba_schedule", "lately"])
    Lake(tmp_path).publish(TABLES["games"], "nba_schedule", SEASON, [game()], {"code": "old"})
    assert data_factory.main([*folder, "verify"]) == OK
    Lake(tmp_path).clean_path("games", "nba_schedule", SEASON).write_text("{}\n", encoding="utf-8")
    assert data_factory.main([*folder, "verify"]) == CHECK_FAILED


def test_compile_counts_what_is_known_of_each_team(lake, capsys):
    lake.publish(TABLES["games"], "s", SEASON, [game(1), game(2)], {})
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

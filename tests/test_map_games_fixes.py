"""Lane B map/games fixes (flagged after PR #215): contract regressions.

- game_vectors.json was reported 404; it is served from public/ (Vercel
  serves public/ at the root), so the mirror must exist, match root, parse,
  and its counts must match its arrays.
- Era Crossed candidates are other-decade twins, most of them pre-2024
  (4,506 of 5,252 shipped options); the page must not claim they are
  "modern" or that anchors are "past stars".
- Forecast Lab (the playable Model Lab) must not strand the page on
  "Loading" if its engine (window.VHArcade) failed to initialise, and must
  validate the pool shape before starting.
- ESPN 403/429: site-nav negative-caches a blocked scoreboard instead of
  re-fetching on every navigation; replay pauses polling.
- Map Hunt encore (PR #215) stays, and a garbage ?day= falls back to today
  instead of a NaN encore offset.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(p):
    return (ROOT / p).read_text()


def test_game_vectors_served_mirror_exists_and_matches():
    root = ROOT / "assets" / "game_vectors.json"
    served = ROOT / "public" / "assets" / "game_vectors.json"
    assert served.is_file(), "public/assets/game_vectors.json missing: /assets/game_vectors.json would 404"
    assert served.read_bytes() == root.read_bytes(), "served game_vectors.json drifted from root"
    doc = json.loads(served.read_text())
    assert doc["counts"]["past"] == len(doc["past"]) > 0
    assert doc["counts"]["modern"] == len(doc["modern"]) > 0


def test_era_crossed_does_not_claim_modern_candidates():
    page = read("play/era-crossed.html")
    js = read("assets/inline-era-crossed.js")
    for text in (page, js):
        assert "modern candidate" not in text
        assert "modern twin" not in text
        assert "past star" not in text
    assert "another era" in page
    # The data really is mostly pre-2024, which is why the copy matters.
    rounds = []
    for f in sorted((ROOT / "assets" / "era-crossed-games").glob("g*.json")):
        rounds += json.loads(f.read_text())["rounds"]
    options = [o for r in rounds for o in r["o"]]
    assert sum(int(o["s"][:4]) < 2024 for o in options) > len(options) // 2


def test_forecast_lab_init_failure_is_honest_not_loading_forever():
    js = read("assets/forecast-lab.js")
    assert "if (!A) return;" not in js, "silent init return strands the page on Loading"
    assert "game engine failed to load" in js
    assert "Array.isArray(players)" in js


def test_espn_403_guard_negative_cache_and_replay_pause():
    nav = read("assets/site-nav.js")
    assert "o.err === 403 || o.err === 429" in nav
    assert "600000" in nav, "403/429 must pause longer than the 90s success cache"
    assert "err: (e && e.status) || 0" in nav
    replay = read("assets/replay.js")
    assert "err.status === 403 || err.status === 429" in replay
    assert "polling is paused" in replay
    # The non-OK guards PR #215 added must stay (verify, don't duplicate).
    assert "if (!r.ok)" in nav and "if (!r.ok)" in replay


def test_map_hunt_encore_kept_and_invalid_day_falls_back():
    js = read("assets/map-hunt.js")
    assert "Encore cycling" in js
    assert "encore puzzle from" in js
    assert "garbage ?day= plays today" in js
    assert "toISOString().slice(0, 10) !== state.day" in js


def test_era_builder_check_reads_game_count_from_the_script():
    # GAME_COUNT moved to assets/inline-era-crossed.js in the CSP extraction;
    # build_era_crossed.py --check read the HTML and always failed (None).
    assert 'PAGE = ROOT / "assets" / "inline-era-crossed.js"' in read("scripts/build_era_crossed.py")
    assert "var GAME_COUNT=131" in read("assets/inline-era-crossed.js")

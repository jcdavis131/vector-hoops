"""Cluster namespace contract: bare `c` must never join across clusterings.

Four K=8 clusterings share the same 12,966 rows and their integer ids
collide (game14 vs mtnn64 agree on 1,596 rows). The lite assets once
carried a previous clustering's `c` while consumers labelled it with
game-archetype names — wrong for 6,849 rows. These tests lock:
lite `c` == game14 everywhere, registry names == shipped names, and no
stale pre-rebuild archetype names in the live label arrays.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

# Phase 0 clusters_manifest.json member counts (game14.k8.0..7).
GAME14_COUNTS = [1690, 1532, 1735, 2091, 1914, 2035, 1004, 965]
STALE = ["LowVol", "Glass+Rim", "low shot volume", "Low Impact", "Offensive glass, low", "quiet elsewhere"]


def load(name):
    return json.loads((ASSETS / name).read_text(encoding="utf-8"))


def test_lite_c_is_game14_everywhere():
    vec = load("vectors.json")
    players = vec["players"]
    counts = [0] * 8
    for p in players:
        counts[p["c"]] += 1
    assert counts == GAME14_COUNTS
    for name in [
        "vectors_lite.json",
        "vectors_search_lite.json",
        "vectors_search_lite_pos.json",
        "vectors_map_lite.json",
    ]:
        doc = load(name)
        assert doc.get("clusterNamespace") == "game14.k8", name
        for j, row in enumerate(doc["players"]):
            assert row["c"] == players[row.get("i", j)]["c"], (name, j)
    doc = load("players_lite.json")
    assert doc.get("clusterNamespace") == "game14.k8"
    by_key = {(p["name"], p["season"]): p["c"] for p in players}
    for row in doc["players"]:
        assert row["c"] == by_key[(row["name"], row["season"])]


def test_assignments_namespaces_agree_with_vectors():
    vec = load("vectors.json")
    assigns = load("archetype_assignments.json")["assignments"]
    assert len(assigns) == len(vec["players"]) == 12966
    mtnn_names = {}
    for p, a in zip(vec["players"], assigns):
        assert a["gameCluster"] == p["c"]
        assert a["gameClusterName"] == vec["clusters"][p["c"]]
        mtnn_names.setdefault(a["mtnnGlobal"], a["mtnnGlobalName"])
        assert mtnn_names[a["mtnnGlobal"]] == a["mtnnGlobalName"]
    assert len(mtnn_names) == 8


def test_registry_names_match_shipped_data():
    src = (ASSETS / "cluster-ids.js").read_text(encoding="utf-8")
    vec = load("vectors.json")
    for name in vec["clusters"]:
        assert name in src, name
    assigns = load("archetype_assignments.json")["assignments"]
    for name in {a["mtnnGlobalName"] for a in assigns}:
        assert name in src, name


def test_no_stale_archetype_names_in_live_labels():
    for rel in [
        "assets/atlas-map.js",
        "assets/play-engine.js",
        "assets/past-modern-game.js",
        "assets/inline-twenty-questions.js",
        "assets/lemmino/player-court-skill-story.js",
        "scripts/build_twenty_questions.py",
    ]:
        text = (ROOT / rel).read_text(encoding="utf-8")
        for stale in STALE:
            assert stale not in text, (rel, stale)


def test_players_directory_filter_uses_namespaced_id():
    text = (ASSETS / "players-directory.js").read_text(encoding="utf-8")
    assert "'game14.k8.' + ci" in text
    assert re.search(r"var PAGE = 60;", text)  # interact perf: 60 rows, not 400

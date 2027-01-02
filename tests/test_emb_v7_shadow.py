"""BO challenger shadow contract: opt-in flag, fail-closed, champion intact.

The challenger bundle artifact still lives on nugatron (retrieved=false);
these tests pin the honesty invariants so flipping retrieved on requires
a sha-verified bundle, and pin root<->public mirror parity for every file
this change touches.
"""

import json
import pathlib

R = pathlib.Path(__file__).resolve().parents[1]

MIRRORED = [
    "assets/model-flag.js",
    "assets/emb_v7_manifest.json",
    "models/emb-bo.html",
    "index.html",
    "games.html",
    "players.html",
    "research.html",
    "draft-night.html",
    "sw.js",
]


def test_manifest_honest_bo():
    m = json.loads((R / "assets/emb_v7_manifest.json").read_text())
    assert m["model_id"] == "emb_bo_v8_candidate"
    assert m["status"] == "shadow" and m["promotion"] == "not_proven"
    assert m["rows"] == 12966 and m["dim"] == 64
    assert m["cluster_namespace"] == "v7.k8.*"
    assert m["flag"] == "v7shadow"
    assert m["eval"]["val"] == {"n": 776, "top1": 0.5361, "top5": 0.7758}
    assert m["eval"]["test"] == {"n": 397, "top1": 0.5592, "top5": 0.8136}
    # v5 comparison must stay labelled transductive / not comparable
    assert "transductive" in m["eval"]["v5_note"]
    assert "NOT held-out comparable" in m["eval"]["v5_note"]
    # flip only with sha-verified bundle retrieved into the repo
    assert m["artifact"]["retrieved"] is False
    assert m["artifact"]["sha256"].startswith("6e2ce915")


def test_flag_fail_closed():
    s = (R / "assets/model-flag.js").read_text()
    assert "v7shadow" in s and "champion" in s and "vh.model" in s
    assert "shadow unavailable" in s.lower()
    assert "m.rows !== 12966" in s and "m.dim !== 64" in s
    # lazy: manifest fetched only in shadow mode, never by default
    assert "if (mode() !== 'v7shadow') return Promise.resolve(null)" in s
    # shadow copy must never claim scoring/promotion
    assert "doesn’t change your score" in s
    assert "promotion not proven" in s


def test_model_card_honest():
    s = (R / "models/emb-bo.html").read_text()
    assert ".5361" in s and ".5592" in s
    assert "not proven" in s.lower()
    assert "in-sample" in s and "not held-out comparable" in s
    assert "champion v5 untouched" in s


def test_mirror_parity():
    for rel in MIRRORED:
        root = (R / rel).read_bytes()
        public = (R / "public" / rel).read_bytes()
        assert root == public, f"public mirror drift: {rel}"


def test_pages_include_resolver_once():
    pages = (
        "index.html",
        "games.html",
        "players.html",
        "research.html",
        "draft-night.html",
    )
    for page in pages:
        s = (R / page).read_text()
        assert s.count("/assets/model-flag.js?v=") == 1, page

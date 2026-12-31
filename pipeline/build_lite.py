#!/usr/bin/env python3
"""Re-derive the lite assets' bare `c` from vectors.json (game14 namespace).

Why this exists: vectors.json was rebuilt with a new 14-d K=8 clustering
(game14.k8.*, names in vectors.json["clusters"]), but the lite files kept
`c` from a previous clustering (lite.k8.*). Consumers (atlas-map, play)
label/colour/filter lite `c` with game-archetype names, so the join was
wrong for 6,849/12,966 rows (Phase 0 audit: lite vs game14 agree 6,117).

Contract after this script: in every file below, `c` is the game14.k8
index — identical to vectors.json players[i]["c"] and to
archetype_assignments.json assignments[i]["gameCluster"] — and the file
declares it as top-level "clusterNamespace": "game14.k8". Other
clusterings keep their own namespaced ids (mtnn64.k8.*, eraNative.*);
never join them on the bare integer. See assets/cluster-ids.js.

Only `c` (and the namespace stamp) changes; row order and every other
field are preserved byte-for-byte in value. Stdlib only.

Run: python3 pipeline/build_lite.py [--check]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
NAMESPACE = "game14.k8"
# Index-aligned lite files: row j (or row["i"]) is vectors.json players[i].
INDEXED = ["vectors_lite.json", "vectors_search_lite.json",
           "vectors_search_lite_pos.json", "vectors_map_lite.json"]
# Name/season-keyed lite file.
KEYED = ["players_lite.json"]


def load(name):
    with open(ASSETS / name, encoding="utf-8") as f:
        return json.load(f)


def main(check=False):
    vec = load("vectors.json")
    players = vec["players"]
    assert len(vec["clusters"]) == 8, vec["clusters"]
    by_key = {(p["name"], p["season"]): p["c"] for p in players}
    changed_total = 0
    for name in INDEXED + KEYED:
        doc = load(name)
        rows = doc["players"]
        changed = 0
        for j, row in enumerate(rows):
            if name in KEYED:
                want = by_key[(row["name"], row["season"])]
            else:
                want = players[row.get("i", j)]["c"]
            if row["c"] != want:
                row["c"] = want
                changed += 1
        stamped = doc.get("clusterNamespace") != NAMESPACE
        doc["clusterNamespace"] = NAMESPACE
        changed_total += changed
        print(f"{name}: {len(rows)} rows, {changed} c values re-derived"
              f"{' + namespace stamp' if stamped else ''}")
        if not check and (changed or stamped):
            with open(ASSETS / name, "w", encoding="utf-8") as f:
                json.dump(doc, f, separators=(",", ":"), ensure_ascii=False)
    if check and changed_total:
        print(f"CHECK FAILED: {changed_total} stale c values", file=sys.stderr)
        return 1
    print("OK — lite c is game14.k8 everywhere" if not changed_total
          else f"fixed {changed_total} stale c values")
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv))

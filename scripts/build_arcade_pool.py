"""Build assets/arcade_pool.json for the arcade cabinets (Draft Night,
Eigen Clash, Forecast Lab).

Real data only, derived from files already in the repo:
- current: 2026-27 ESPN preseason rosters (assets/current_rosters_2026_27.json,
  as_of 2026-09-29) matched to each player's latest charted season in
  assets/vectors.json (14 era-z per-100 stats, through 2025-26). Roster
  players with no charted season (mostly incoming rookies) are excluded and
  counted, never invented.
- alltime: one row per player from assets/game_vectors.json (past honors pool
  + modern pool), the season with the highest PLUS_MINUS z, position joined
  from vectors.json by name+season.
- forecast: 2026-27 per-game projections from assets/arc_priors_2026-27.json
  (arc-ridge-v1), current-pool players only.

    python3 scripts/build_arcade_pool.py
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POS = ["PG", "SG", "SF", "PF", "C"]
ROSTER_POS = {"G": 1, "F": 2, "C": 4}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", "", s)
    for suffix in (" jr", " iii", " ii", " iv"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s.strip()


def row(name, season, pos, v, x, y, team=None):
    r = {"n": name, "s": season, "p": POS[pos], "v": [round(z, 3) for z in v],
         "x": round(x, 4), "y": round(y, 4)}
    if team:
        r["t"] = team
    return r


def main() -> int:
    vectors = json.loads((ROOT / "assets/vectors.json").read_text())
    rosters = json.loads((ROOT / "assets/current_rosters_2026_27.json").read_text())
    game = json.loads((ROOT / "assets/game_vectors.json").read_text())
    priors = json.loads((ROOT / "assets/arc_priors_2026-27.json").read_text())

    latest: dict[str, dict] = {}
    by_name_season: dict[tuple[str, str], dict] = {}
    for p in vectors["players"]:
        by_name_season[(norm(p["name"]), p["season"])] = p
        k = norm(p["name"])
        if k not in latest or p["season"] > latest[k]["season"]:
            latest[k] = p

    current, excluded = [], 0
    for abbr, players in sorted(rosters["teams"].items()):
        for rp in players:
            q = latest.get(norm(rp["name"]))
            if q is None or q["season"] < "2022-23":
                excluded += 1
                continue
            pos = q["p"] if isinstance(q.get("p"), int) and 0 <= q["p"] < 5 \
                else ROSTER_POS.get(rp.get("position"), 2)
            current.append(row(rp["name"], q["season"], pos, q["v"], q["x"], q["y"], abbr))
    current.sort(key=lambda r: (r["t"], r["n"]))

    best: dict[str, dict] = {}
    for pool in ("past", "modern"):
        for g in game[pool]:
            k = norm(g["n"])
            if k not in best or g["v"][13] > best[k]["v"][13]:
                best[k] = g
    alltime = []
    for g in best.values():
        q = by_name_season.get((norm(g["n"]), g["s"]))
        pos = q["p"] if q and isinstance(q.get("p"), int) and 0 <= q["p"] < 5 else 2
        alltime.append(row(g["n"], g["s"], pos, g["v"], g["x"], g["y"]))
    alltime.sort(key=lambda r: r["n"])

    current_names = {norm(r["n"]) for r in current}
    forecast = []
    for prior in priors["priors"].values():
        if norm(prior["name"]) not in current_names:
            continue
        pg = prior["per_game"]
        forecast.append({"n": prior["name"], "pts": pg["pts"], "trb": pg["trb"],
                         "ast": pg["ast"], "stl": pg["stl"], "blk": pg["blk"],
                         "tp": pg["tp"], "last": prior["last_season"]})
    forecast.sort(key=lambda r: -r["pts"])

    out = {
        "built_from": "assets/vectors.json + assets/current_rosters_2026_27.json"
                      " + assets/game_vectors.json + assets/arc_priors_2026-27.json",
        "generator": "scripts/build_arcade_pool.py",
        "features": vectors["features"],
        "note": "14 era-z per-100 stats (z within season), NOT the 64-d MTNN embedding.",
        "current": {
            "label": "2026-27 rosters (ESPN preseason, as of 2026-09-29) x latest"
                     " charted season through 2025-26",
            "roster_as_of": rosters["as_of"],
            "excluded_no_charted_season": excluded,
            "players": current,
        },
        "alltime": {
            "label": "Honors + modern pools, one peak season per player"
                     " (highest plus-minus z)",
            "players": alltime,
        },
        "forecast": {
            "label": "2026-27 per-game projections, arc-ridge-v1"
                     " (calibrated on 2025-26); a model prior, not a promise",
            "forecaster": priors["forecaster"],
            "players": forecast,
        },
    }
    dest = ROOT / "assets/arcade_pool.json"
    dest.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    print(f"current={len(current)} excluded={excluded} alltime={len(alltime)}"
          f" forecast={len(forecast)} bytes={dest.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

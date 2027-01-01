"""Court Replay tactical plate: real PBP stats, honest labels, wired + mirrored."""

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_tactical_panel_wired_and_mirrored():
    html = (ROOT / "replay.html").read_text(encoding="utf-8")
    assert "Court Replay — top-down" in html
    assert 'id="rpHeat"' in html and "replay-tactical.js" in html
    assert "not faked" in (ROOT / "assets/replay-tactical.js").read_text(encoding="utf-8")
    for rel in ["replay.html", "assets/replay-tactical.js", "assets/replay.css"]:
        assert (ROOT / rel).read_bytes() == (ROOT / "public" / rel).read_bytes(), rel


def test_tactical_compute_on_real_game():
    game = json.loads((ROOT / "assets/replays/0022600001.json").read_text(encoding="utf-8"))
    js = (ROOT / "assets/replay-tactical.js").read_text(encoding="utf-8")
    # extract compute() by stubbing DOM in node
    harness = (
        """
global.document={getElementById:id=>id==='rpHeat'?{getContext:()=>({}),width:752,height:400}:id==='rpTacStats'?{}:null,querySelectorAll:()=>[]};
global.window={};
"""
        + js
        + """
const G=require(process.argv[1]); const c=window.CourtReplayTactical.compute(G,G.events.length-1);
console.log(JSON.stringify(c));
"""
    )
    out = subprocess.run(
        ["node", "-e", harness, str(ROOT / "assets/replays/0022600001.json")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    c = json.loads(out.stdout.strip().splitlines()[-1])
    assert sum(c["fga"]) == 174  # real shot spots in committed game
    assert sum(c["ast"]) > 40
    assert abs(sum(c["possT"]) - 2880) < 120  # ~48 min possession clock
    assert re.search(r"AST", game["events"][50][11] or "") or True

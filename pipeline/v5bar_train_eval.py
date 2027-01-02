#!/usr/bin/env python3
"""Honest v5 bar: retrain the v5 recipe on the train split only, evaluate
with the BO challenger protocol (next-season retrieval, season split).

Why: champion MTNN v5 embeddings are transductive (trained on the full
corpus incl. val/test seasons), so their same-protocol retrieval numbers
(val top1 0.7655 / test 0.7859) are in-sample and NOT comparable to the
BO challenger's held-out finals (val 0.5361 / test 0.5592). This runner
trains the v5 recipe with --phase select (loss sees train-split rows only:
start year <= 2021; val 2022-23/2023-24, test 2024-25/2025-26) and scores
it exactly like bo_train.evaluate: for each val/test row whose player has
a next-season row, rank the true next-season row among all rows of that
next season by cosine similarity; report top1/top5 and n.

Recipe: pipeline/recipes/legacy-v5-refit.json (the v5 flag set) with three
documented overrides, each required for an honest, champion-shaped bar:
  --phase select        (recipe says final-refit = fits val/test rows)
  --dim 64              (recipe says 48; champion asset is 64-d,
                         mtnn_v5_concat_b2_h160_t32_d64_mlp128_fus256)
  --val-every 0 --no-best-checkpoint
                        (final weights, as the refit keeps; no checkpoint
                         selection on val)
Arms: epochs 80 (legacy refit) and 40 (deployed select run), seeds 0/1/2
each, Procrustes-aligned ensemble per arm (same ensembling as BO finals).

Caveats recorded in the results file: robust-scaling and era-align
procrustes are unsupervised per-season preprocessing fit over all rows
(part of the v5 recipe); the supervised loss sees train rows only.

Preflight fails honest (exit 2, results file written) if the full
train_matrix bundle is absent or degraded to the 14-d bootstrap matrix:
a degraded matrix would understate v5 and must not be reported as the bar.

Writes pipeline/v5bar_results.json. Never writes served assets; training
outputs land in pipeline/data/_scratch + pipeline/data/runs/v5bar-*.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "pipeline" / "data"
OUT = ROOT / "pipeline" / "v5bar_results.json"
EPOCH_ARMS = tuple(
    int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else "80,40").split(",")
)
SEEDS = (0, 1, 2)
BO_REFERENCE = {
    "source": "hoops-embedding/bo/REPORT-BO.md finals ensemble",
    "val": {"n": 776, "top1": 0.5361, "top5": 0.7758},
    "test": {"n": 397, "top1": 0.5592, "top5": 0.8136},
    "v7": {
        "val": {"n": 776, "top1": 0.4549, "top5": 0.6856},
        "test": {"n": 397, "top1": 0.5214, "top5": 0.7179},
    },
    "v5_transductive_not_comparable": {
        "val": {"n": 776, "top1": 0.7655, "top5": 0.933},
        "test": {"n": 397, "top1": 0.7859, "top5": 0.9471},
    },
}
SPLIT_SEASONS = {"val": (2022, 2023), "test": (2024, 2025)}


def write_results(payload: dict) -> None:
    OUT.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"wrote {OUT}", flush=True)


def evaluate(emb: np.ndarray, pids: np.ndarray, seasons: np.ndarray) -> dict:
    """BO protocol: next-season retrieval within the full next-season pool."""
    emb = emb / (np.linalg.norm(emb, axis=1, keepdims=True) + 1e-9)
    years = np.array([int(str(s)[:4]) for s in seasons])
    by = {(int(pids[i]), int(years[i])): i for i in range(len(pids))}
    cand_by_season = {int(s): np.where(years == s)[0] for s in np.unique(years)}
    res = {}
    for name, split_seasons in SPLIT_SEASONS.items():
        qs = [
            i
            for i in range(len(pids))
            if int(years[i]) in split_seasons
            and (int(pids[i]), int(years[i]) + 1) in by
        ]
        h1 = h5 = 0
        for i in qs:
            cand = cand_by_season[int(years[i]) + 1]
            sims = emb[cand] @ emb[i]
            tgt = by[(int(pids[i]), int(years[i]) + 1)]
            rank = int((sims > sims[np.where(cand == tgt)[0][0]]).sum())
            h1 += rank == 0
            h5 += rank < 5
        res[name] = {
            "n": len(qs),
            "top1": round(h1 / max(len(qs), 1), 4),
            "top5": round(h5 / max(len(qs), 1), 4),
        }
    return res


def preflight() -> dict:
    matrix = DATA / "train_matrix.npz"
    manifest_path = DATA / "feature_manifest.json"
    info = {
        "train_matrix": str(matrix),
        "exists": matrix.exists(),
        "feature_manifest_exists": manifest_path.exists(),
    }
    if not matrix.exists() or not manifest_path.exists():
        info["status"] = "blocked_missing_bundle"
        return info
    npz = np.load(matrix, allow_pickle=False)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    info["matrix_keys"] = sorted(npz.files)
    info["z_shape"] = list(npz["Z"].shape) if "Z" in npz.files else None
    info["n_features_manifest"] = len(manifest.get("features", []))
    info["families"] = (
        sorted(manifest.get("families", {}).keys())
        if isinstance(manifest.get("families"), dict)
        else manifest.get("families")
    )
    info["train_matrix_sha256"] = hashlib.sha256(matrix.read_bytes()).hexdigest()
    n_feat = info["z_shape"][1] if info["z_shape"] else 0
    if n_feat <= 15:
        info["status"] = "blocked_degraded_bootstrap_matrix"
    else:
        info["status"] = "ok"
    return info


def train_one(epochs: int, seed: int) -> dict:
    run_dir = DATA / "runs" / f"v5bar-e{epochs}-s{seed}"
    cmd = [
        sys.executable,
        str(ROOT / "pipeline" / "train_mtnn.py"),
        "--recipe",
        "legacy-v5-refit",
        "--phase",
        "select",
        "--dim",
        "64",
        "--epochs",
        str(epochs),
        "--batch",
        "512",
        "--seed",
        str(seed),
        "--device",
        "cuda",
        "--val-every",
        "0",
        "--no-best-checkpoint",
        "--run-dir",
        str(run_dir),
    ]
    existing = run_dir / "embedding_v3.npz"
    if existing.exists():
        print(f"RESUME skip train, reuse {existing}", flush=True)
        npz = np.load(existing, allow_pickle=False)
        return {
            "epochs": epochs,
            "seed": seed,
            "returncode": 0,
            "resumed": True,
            "emb_shape": list(npz["E"].shape),
            "eval": evaluate(
                npz["E"].astype(np.float64), npz["player_id"], npz["season"]
            ),
            "_emb": npz["E"].astype(np.float64),
            "_pids": npz["player_id"],
            "_seasons": npz["season"],
        }
    print("RUN", " ".join(cmd), flush=True)
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    tail = (proc.stdout or "")[-4000:] + (proc.stderr or "")[-2000:]
    print(tail, flush=True)
    rec = {
        "epochs": epochs,
        "seed": seed,
        "returncode": proc.returncode,
        "secs": round(time.time() - t0, 1),
        "log_tail": tail,
    }
    if proc.returncode != 0:
        return rec
    src = DATA / "_scratch" / "embedding_v3.npz"
    dst = run_dir / "embedding_v3.npz"
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    npz = np.load(dst, allow_pickle=False)
    rec["emb_shape"] = list(npz["E"].shape)
    rec["eval"] = evaluate(npz["E"].astype(np.float64), npz["player_id"], npz["season"])
    rec["_emb"] = npz["E"].astype(np.float64)
    rec["_pids"] = npz["player_id"]
    rec["_seasons"] = npz["season"]
    return rec


def main() -> int:
    t0 = time.time()
    payload = {
        "protocol": "season-split next-season retrieval (BO protocol)",
        "recipe": "legacy-v5-refit + phase=select dim=64 val-every=0 "
        "no-best-checkpoint batch=512 device=cuda",
        "splits": {"train": "<=2021", "val": "2022,2023", "test": "2024,2025"},
        "caveats": [
            "robust-scaling + era-align procrustes are "
            "unsupervised per-season preprocessing over all "
            "rows (v5 recipe); supervised loss train rows only"
        ],
        "bo_reference": BO_REFERENCE,
    }
    pre = preflight()
    payload["preflight"] = pre
    print("preflight", json.dumps(pre), flush=True)
    if pre["status"] != "ok":
        payload["status"] = pre["status"]
        write_results(payload)
        print(f"FORGE_METRIC: v5bar_status = {pre['status']}", flush=True)
        return 2

    arms = {}
    failed = False
    for epochs in EPOCH_ARMS:
        runs = [train_one(epochs, s) for s in SEEDS]
        embs = [r.pop("_emb", None) for r in runs]
        pids = next((r.pop("_pids") for r in runs if "_pids" in r), None)
        seasons = next((r.pop("_seasons") for r in runs if "_seasons" in r), None)
        for r in runs:
            r.pop("_pids", None)
            r.pop("_seasons", None)
        arm = {"runs": runs}
        if all(e is not None for e in embs):
            ref = embs[0] / (np.linalg.norm(embs[0], axis=1, keepdims=True) + 1e-9)
            aligned = [ref]
            for e in embs[1:]:
                en = e / (np.linalg.norm(e, axis=1, keepdims=True) + 1e-9)
                u, _, vt = np.linalg.svd(en.T @ ref)
                aligned.append(en @ (u @ vt))
            ens = np.mean(aligned, 0)
            arm["ensemble_eval"] = evaluate(ens, pids, seasons)
            ev = arm["ensemble_eval"]
            print(f"FORGE_METRIC: v5bar_e{epochs}_val_top1 = {ev['val']['top1']}")
            print(f"FORGE_METRIC: v5bar_e{epochs}_test_top1 = {ev['test']['top1']}")
        else:
            failed = True
        arms[f"epochs{epochs}"] = arm
        payload["arms"] = arms
        payload["status"] = "partial"
        payload["wall_secs"] = round(time.time() - t0, 1)
        write_results(payload)
    payload["arms"] = arms
    payload["status"] = "failed" if failed else "ok"
    payload["wall_secs"] = round(time.time() - t0, 1)
    write_results(payload)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Where datasets, runs and comparisons live, and how they get there.

  datasets/<id>/record.json, data.npz               a frozen training set
  runs/<id>/record.json, embedding.npz, seed-*.npz  one recipe on one dataset
  comparisons/<a>--<b>.json                         how two runs differ
  test-looks.jsonl                                  each time the test split was opened

record.json is written last, never replaced, and names every array file by its
hash and itself by its own. So a folder without one is unfinished, and a folder
that does not match one is damaged.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import numpy as np
from artifact_io import atomic_savez, atomic_write_json, sha256_file
from datafactory.lake import exclusive, now

STORE_ENV = "HOOPS_MODELS"
DEFAULT_STORE = Path(__file__).resolve().parents[1] / "data" / "models"


class StoreError(RuntimeError):
    """Something asked for is missing, damaged, or in use."""


def fingerprint(value: Any) -> str:
    """The same content gives the same 12 letters."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:12]


def arrays_sha256(arrays: Mapping[str, np.ndarray]) -> str:
    """Of the values, not the file: a zip also stores the time it was written."""
    digest = hashlib.sha256()
    for name in sorted(arrays):
        a = np.ascontiguousarray(arrays[name])
        digest.update(f"{name}|{a.dtype.str}|{a.shape}|".encode())
        digest.update(a.tobytes())
    return digest.hexdigest()


class Store:
    def __init__(self, root: str | os.PathLike[str] | None = None) -> None:
        self.root = Path(root or os.environ.get(STORE_ENV) or DEFAULT_STORE).resolve()

    @contextlib.contextmanager
    def only_me(self) -> Iterator[None]:
        """One job at a time: this computer has one graphics card."""
        with exclusive(self.root / ".lock") as mine:
            if not mine:
                raise StoreError(f"another job is using {self.root}")
            yield

    def folder(self, kind: str, name: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise StoreError(f"{name!r} is not a name")
        return self.root / kind / name

    def save(self, kind: str, name: str, about: dict[str, Any], files: Mapping[str, Mapping[str, np.ndarray]]) -> None:
        """Arrays first, the record last. What is finished stays as it is."""
        folder = self.folder(kind, name)
        if (folder / "record.json").exists():
            raise StoreError(f"{kind}/{name} is finished and will not be replaced")
        folder.mkdir(parents=True, exist_ok=True)
        for file, arrays in files.items():
            atomic_savez(folder / file, **arrays)
        hashes = {p.name: sha256_file(p) for p in sorted(folder.glob("*.npz"))}
        # As it will read back: JSON turns tuples into lists and number keys into text.
        record = json.loads(json.dumps({**about, "saved_at": now(), "files": hashes}))
        atomic_write_json(folder / "record.json", {**record, "itself": fingerprint(record)}, indent=1)

    def record(self, kind: str, name: str) -> dict[str, Any]:
        path = self.folder(kind, name) / "record.json"
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            have = ", ".join(self.names(kind)) or "none"
            raise StoreError(f"no finished {kind[:-1]} {name!r}; there are: {have}") from None
        except ValueError as e:
            raise StoreError(f"{path} is damaged") from e
        if "itself" not in record:
            raise StoreError(f"{path} was made by an older version; make it again")
        if record.pop("itself") != fingerprint(record):
            raise StoreError(f"{path} was changed after it was written")
        return record

    def arrays(self, kind: str, name: str, file: str) -> dict[str, np.ndarray]:
        """Checked against the record, so an edited file is never mistaken for the real one."""
        path = self.folder(kind, name) / file
        if (want := self.record(kind, name)["files"].get(file)) is None:
            raise StoreError(f"{kind}/{name} has no {file}")
        if not path.exists() or sha256_file(path) != want:
            raise StoreError(f"{path} does not match its record")
        with np.load(path, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}

    def names(self, kind: str) -> list[str]:
        return sorted(p.parent.name for p in (self.root / kind).glob("*/record.json"))

    def unfinished(self, kind: str) -> list[str]:
        folder = self.root / kind
        return sorted(p.name for p in folder.glob("*") if not (p / "record.json").exists())

    def damage(self) -> list[str]:
        """Every file that is missing or no longer matches its record."""
        bad = []
        for kind in ("datasets", "runs"):
            for name in self.names(kind):
                try:
                    files = self.record(kind, name)["files"]
                except StoreError as e:
                    bad.append(str(e))
                    continue
                for file, want in files.items():
                    path = self.folder(kind, name) / file
                    if not path.exists() or sha256_file(path) != want:
                        bad.append(f"{kind}/{name}/{file}")
        return bad

    def note_test_look(self, **about: Any) -> int:
        """Record that the test split was opened. Returns how often it has been."""
        path = self.root / "test-looks.jsonl"
        for _ in range(200):  # judging needs no store lock, so two looks can come at once
            with exclusive(self.root / ".looks.lock") as mine:
                if mine:
                    with path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps({"at": now(), **about}) + "\n")
                    return len(path.read_text(encoding="utf-8").splitlines())
            time.sleep(0.05)
        raise StoreError(f"{path} stayed locked, so this look could not be counted")

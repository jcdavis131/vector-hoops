"""Where data lives on disk, and how it gets there.

  raw/<source>/<batch>/<file>        bytes exactly as received, with a receipt
  clean/<source>/<batch>.json        the manifest: what is published, and from what
  clean/<source>/<batch>/*.jsonl     its tables, and the rows it set aside
  failed/<source>/<batch>/*.jsonl    rows set aside by the last run, if that run failed
  runs/<run id>.json                 what each run did

The manifest names each file by its content. Publishing writes the new files
beside the old ones and then replaces the manifest in one step, so a reader sees
all of a batch's old tables or all of its new ones, whenever a run stops.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

from artifact_io import atomic_write_bytes, atomic_write_json, sha256_file

from datafactory.contracts import TABLES, Row

LAKE_ENV = "HOOPS_LAKE"
DEFAULT_LAKE = Path(__file__).resolve().parents[1] / "data" / "lake"


def now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class LakeError(RuntimeError):
    """Published data that is damaged, or a lake another run is using."""


def _lines(rows: Iterable[Row]) -> bytes:
    text = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
    return text.encode("utf-8")


def write_rows(path: Path, rows: Iterable[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, _lines(rows))


def _lock(fd: int) -> None:
    """Held until the file is closed, which the system does even when the program dies."""
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def exclusive(path: Path) -> Iterator[bool]:
    """True while no other program holds this file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as fh:
        fh.seek(0)
        try:
            _lock(fh.fileno())
        except OSError:
            mine = False
        else:
            mine = True
        yield mine


class Lake:
    def __init__(self, root: str | os.PathLike[str] | None = None) -> None:
        self.root = Path(root or os.environ.get(LAKE_ENV) or DEFAULT_LAKE).resolve()

    @contextlib.contextmanager
    def only_me(self) -> Iterator[None]:
        """One writer at a time."""
        with exclusive(self.root / ".lock") as mine:
            if not mine:
                raise LakeError(f"another run is using {self.root}")
            yield

    # raw ------------------------------------------------------------------

    def raw_path(self, source: str, batch: str, name: str) -> Path:
        path = (self.root / "raw" / source / batch / name).resolve()
        if not path.is_relative_to(self.root / "raw"):
            raise ValueError(f"{name!r} would be written outside the lake")
        return path

    def _receipt_path(self, path: Path) -> Path:
        return path.with_name(path.name + ".receipt.json")

    def save_raw(self, path: Path, data: bytes, *, url: str, **extra: Any) -> dict[str, Any]:
        """Data first, then the receipt: a crash between them reads as 'not fetched'."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self._receipt_path(path).unlink(missing_ok=True)
        atomic_write_bytes(path, data)
        receipt = {"url": url, "bytes": len(data), "sha256": sha256_file(path), "fetched_at": now(), **extra}
        atomic_write_json(self._receipt_path(path), receipt, indent=1)
        return receipt

    def receipt(self, path: Path) -> dict[str, Any] | None:
        """The receipt, or None when the file is absent or no longer the bytes it describes."""
        try:
            receipt = json.loads(self._receipt_path(path).read_text(encoding="utf-8"))
            return receipt if receipt["sha256"] == sha256_file(path) else None
        except (OSError, ValueError, KeyError):
            return None

    # clean ----------------------------------------------------------------

    def manifest_path(self, source: str, batch: str) -> Path:
        return self.root / "clean" / source / f"{batch}.json"

    def manifest(self, source: str, batch: str) -> dict[str, Any] | None:
        """None when never published. A damaged one is an error, or its data would pass for new."""
        path = self.manifest_path(source, batch)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except ValueError as e:
            raise LakeError(f"{path} is damaged; publish the batch again after deleting it") from e

    def manifests(self) -> list[dict[str, Any]]:
        paths = sorted((self.root / "clean").glob("*/*.json"))
        return [m for p in paths if (m := self.manifest(p.parent.name, p.stem))]

    def publish(
        self,
        source: str,
        batch: str,
        tables: Mapping[str, list[Row]],
        about: dict[str, Any],
        rejected: Mapping[str, list[Row]] | None = None,
    ) -> dict[str, Any]:
        """Rows are sorted by key, so the same rows always give the same file."""
        folder = self.manifest_path(source, batch).with_suffix("")
        folder.mkdir(parents=True, exist_ok=True)

        def write(name: str, rows: list[Row]) -> dict[str, Any]:
            data = _lines(rows)
            digest = hashlib.sha256(data).hexdigest()
            file = f"{name}-{digest[:16]}.jsonl"
            atomic_write_bytes(folder / file, data)
            return {"file": file, "rows": len(rows), "sha256": digest}

        entries = {}
        for name, rows in tables.items():
            table = TABLES[name]
            known = [r[table.known_at] for r in rows]
            entries[name] = {
                **write(name, sorted(rows, key=lambda r, key=table.key: tuple(r[k] for k in key))),
                "known_from": min(known, default=""),
                "known_to": max(known, default=""),
            }
        aside = {name: write(f"{name}.rejected", rows) for name, rows in (rejected or {}).items() if rows}
        manifest = {"source": source, "batch": batch, "tables": entries, "set_aside": aside, **about}
        atomic_write_json(self.manifest_path(source, batch), manifest, indent=1)
        current = {e["file"] for e in (*entries.values(), *aside.values())}
        for old in folder.iterdir():
            if old.name not in current:
                old.unlink()
        return manifest

    def set_aside(self, source: str, batch: str, rejected: Mapping[str, list[Row]]) -> None:
        """Keep what a failed run rejected, away from the published data."""
        folder = self.root / "failed" / source / batch
        for name in TABLES:
            (folder / f"{name}.jsonl").unlink(missing_ok=True)
        for name, rows in rejected.items():
            if rows:
                write_rows(folder / f"{name}.jsonl", rows)

    def published(self, table: str, source: str | None = None, batch: str | None = None) -> list[dict[str, Any]]:
        """The manifests that hold this table."""
        if table not in TABLES:
            raise KeyError(table)
        return [
            m
            for m in self.manifests()
            if table in m["tables"] and source in (None, m["source"]) and batch in (None, m["batch"])
        ]

    def rows(self, table: str, *, source: str | None = None, batch: str | None = None) -> Iterator[Row]:
        """Published rows. A file that is gone or no longer matches its manifest is an error, not data."""
        for m in self.published(table, source, batch):
            entry = m["tables"][table]
            path = self.manifest_path(m["source"], m["batch"]).with_suffix("") / entry["file"]
            if not path.exists() or sha256_file(path) != entry["sha256"]:
                raise LakeError(f"{path} does not match its manifest; publish it again")
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    yield json.loads(line)

    def known_before(self, table: str, cutoff: str) -> Iterator[Row]:
        """Rows public before the cutoff date: the only way training code should read a table.

        The cutoff day itself is excluded, because a game's own result carries
        the date it was played.
        """
        dt.date.fromisoformat(cutoff)
        if not self.published(table):
            raise LakeError(f"{table} has never been published here")
        column = TABLES[table].known_at
        return (r for r in self.rows(table) if r[column] < cutoff)

    def record_run(self, run: dict[str, Any]) -> Path:
        path = self.root / "runs" / f"{run['run_id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return atomic_write_json(path, run, indent=1)

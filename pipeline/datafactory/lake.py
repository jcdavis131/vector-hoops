"""Where data lives on disk, and how it gets there.

  raw/<source>/<batch>/<file>        bytes exactly as received, with a receipt
  clean/<table>/<source>/<batch>.jsonl   checked rows, sorted, with a manifest
  rejected/<table>/<source>/<batch>.jsonl  rows set aside, each with its reasons
  runs/<run id>.json                 what each run did

Clean files are only replaced by a batch that passed every gate, so a failed
run leaves the last good data in place.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from artifact_io import atomic_write_bytes, atomic_write_json, atomic_write_text, sha256_file

from datafactory.contracts import TABLES, Row, Table

LAKE_ENV = "HOOPS_LAKE"
DEFAULT_LAKE = Path(__file__).resolve().parents[1] / "data" / "lake"


def now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump(row: Row) -> str:
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"))


class Lake:
    def __init__(self, root: str | os.PathLike[str] | None = None) -> None:
        self.root = Path(root or os.environ.get(LAKE_ENV) or DEFAULT_LAKE).resolve()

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

    def clean_path(self, table: str, source: str, batch: str) -> Path:
        return self.root / "clean" / table / source / f"{batch}.jsonl"

    def manifest_path(self, table: str, source: str, batch: str) -> Path:
        return self.clean_path(table, source, batch).with_suffix(".manifest.json")

    def manifest(self, table: str, source: str, batch: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.manifest_path(table, source, batch).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def write_rows(self, path: Path, rows: Iterable[Row]) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, "".join(_dump(r) + "\n" for r in rows))
        return sha256_file(path)

    def publish(self, table: Table, source: str, batch: str, rows: list[Row], about: dict[str, Any]) -> dict[str, Any]:
        """Sorted by key, so the same rows always give the same file and hash."""
        rows = sorted(rows, key=lambda r: tuple(r[k] for k in table.key))
        path = self.clean_path(table.name, source, batch)
        digest = self.write_rows(path, rows)
        manifest = {"table": table.name, "source": source, "batch": batch, "rows": len(rows), "sha256": digest, **about}
        if table.known_at:
            manifest["known_from"] = min(r[table.known_at] for r in rows)
            manifest["known_to"] = max(r[table.known_at] for r in rows)
        atomic_write_json(self.manifest_path(table.name, source, batch), manifest, indent=1)
        return manifest

    def set_aside(self, table: str, source: str, batch: str, rejected: list[Row]) -> None:
        path = self.root / "rejected" / table / source / f"{batch}.jsonl"
        if rejected:
            self.write_rows(path, rejected)
        else:
            path.unlink(missing_ok=True)

    def manifests(self) -> list[dict[str, Any]]:
        found = sorted((self.root / "clean").glob("*/*/*.manifest.json"))
        return [json.loads(p.read_text(encoding="utf-8")) for p in found]

    def rows(self, table: str, *, source: str = "*", batch: str = "*") -> Iterator[Row]:
        """Published rows. A file that no longer matches its manifest is an error, not data."""
        if table not in TABLES:
            raise KeyError(table)
        for path in sorted((self.root / "clean" / table).glob(f"{source}/{batch}.jsonl")):
            manifest = self.manifest(table, path.parent.name, path.stem)
            if manifest is None or manifest["sha256"] != sha256_file(path):
                raise RuntimeError(f"{path} does not match its manifest; publish it again")
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    yield json.loads(line)

    def known_before(self, table: str, cutoff: str) -> Iterator[Row]:
        """Rows public before the cutoff date: the only way training code should read a table.

        The cutoff day itself is excluded, because a game's own result carries
        the date it was played.
        """
        dt.date.fromisoformat(cutoff)
        column = TABLES[table].known_at
        return (r for r in self.rows(table) if column is None or r[column] < cutoff)

    def record_run(self, run: dict[str, Any]) -> Path:
        path = self.root / "runs" / f"{run['run_id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return atomic_write_json(path, run, indent=1)

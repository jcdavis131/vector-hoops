"""Start a new source: a module to fill in, and a policy entry that does not allow it yet."""

from __future__ import annotations

import json
import re
from pathlib import Path

from artifact_io import atomic_write_text

from datafactory.policy import POLICY

MODULE = '''"""What one row is, where it comes from, and what it was compared with."""

from __future__ import annotations

from collections.abc import Mapping

from datafactory.contracts import Row
from datafactory.source import Check, Job, Source, share_check


def parse(job: Job) -> dict[str, list[Row]]:
    raise NotImplementedError("job.fetch(...) the files, then return {table: rows}")


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    raise NotImplementedError("compare with an independent source, e.g. share_check(...)")


# Tables are declared in contracts.py; list the ones this source fills and reads.
# One source fills a table, unless their keys can never meet.
SOURCE = Source("NAME", "NAME", ("MY_TABLE",), parse, checks, needs=("games",))
'''


def new_source(name: str, policy: Path = POLICY) -> int:
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", name):
        raise SystemExit("use lower-case letters, digits and _ for a source name")
    module = policy.with_name("sources") / f"{name}.py"
    doc = json.loads(policy.read_text(encoding="utf-8"))
    if module.exists():
        raise SystemExit(f"{module.name} already exists")
    atomic_write_text(module, MODULE.replace("NAME", name))
    if name not in doc["sources"]:
        doc["sources"][name] = {
            "state": "planned",
            "modality": "tabular",
            "why": "New; terms not read yet.",
            "terms": "",
            "terms_url": "",
        }
        rules = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in doc["sources"].items())
        atomic_write_text(policy, f'{{\n "readme": {json.dumps(doc["readme"])},\n "sources": {{\n{rules}\n }}\n}}\n')
    print(f"wrote {module}\nnext: read the source's terms, fill in policy.json, then the module and a test")
    return 0

"""Freely licensed player photos: who took them, under what licence, and where they are.

Only descriptions are collected. The licence belongs to each file, so a photo
whose licence is not on the contract's list is set aside. No picture is
downloaded and nothing here recognises faces: the player is known because
Wikidata names the file.
"""

from __future__ import annotations

import html
import json
import re
from collections import defaultdict
from collections.abc import Mapping
from typing import TYPE_CHECKING

from ingest import FetchError

from datafactory.source import Check, Job, Source, share_check

if TYPE_CHECKING:
    from datafactory.contracts import Row

URL = "https://commons.wikimedia.org/w/api.php"
PER_REQUEST = 50
FIELDS = "LicenseShortName|Artist|DateTimeOriginal|Restrictions"


def words(markup: str) -> str | None:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip() or None


def parse(job: Job) -> dict[str, list[Row]]:
    players = defaultdict(set)
    for r in job.rows("entity_links", "all"):
        if r["system"] == "commons_image":
            players[f"File:{r['external_id']}"].add(r["player_id"])
    titles, rows = sorted(players), []
    for start in range(0, len(titles), PER_REQUEST):
        params = {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "maxlag": 5,
            "prop": "imageinfo",
            "titles": "|".join(titles[start : start + PER_REQUEST]),
            "iiprop": "url|size|mime|sha1|timestamp|extmetadata",
            "iiextmetadatafilter": FIELDS,
        }
        reply = json.loads(job.fetch(f"files-{start // PER_REQUEST:03}.json", URL, params, max_age_h=24 * 30))
        if "error" in reply:
            raise FetchError(f"Commons: {reply['error'].get('code')}")
        renamed = {n["to"]: n["from"] for n in reply["query"].get("normalized", [])}
        for page in reply["query"]["pages"]:
            if not page.get("imageinfo"):
                job.skip("file is no longer on Commons")
                continue
            for player_id in players[renamed.get(page["title"], page["title"])]:
                rows.append(image_row(player_id, page["title"], page["imageinfo"][0]))
    return {"images": rows}


def image_row(player_id: int, title: str, info: dict) -> Row:
    about = {k: v["value"] for k, v in info.get("extmetadata", {}).items()}
    taken = re.match(r"\d{4}-\d{2}-\d{2}", str(about.get("DateTimeOriginal", "")))
    return {
        "image_id": f"commons:{info['sha1']}",
        "player_id": player_id,
        "title": title.removeprefix("File:"),
        "file_url": info["url"].partition("?")[0],
        "page_url": info["descriptionurl"],
        "width": info["width"],
        "height": info["height"],
        "mime": info["mime"],
        "sha1": info["sha1"],
        "licence": about.get("LicenseShortName"),
        "author": words(about.get("Artist", "")),
        "restrictions": words(about.get("Restrictions", "")),
        "taken_on": taken.group(0) if taken else None,
        "known_at": info["timestamp"][:10],
    }


def checks(job: Job, tables: Mapping[str, list[Row]]) -> list[Check]:
    images = tables["images"]
    needs_credit = [i for i in images if i["licence"].startswith("CC BY")]
    asked = {r["player_id"] for r in job.rows("entity_links", "all") if r["system"] == "commons_image"}
    return [
        share_check(
            "photos that need a credit have one", sum(bool(i["author"]) for i in needs_credit), len(needs_credit), 0.98
        ),
        share_check(
            "large enough to use (200 px)", sum(min(i["width"], i["height"]) >= 200 for i in images), len(images), 0.9
        ),
        share_check("linked photos were found", len({i["player_id"] for i in images}), len(asked), 0.85),
    ]


SOURCE = Source(
    "commons_images",
    "Freely licensed player photos",
    ("images",),
    parse,
    checks,
    needs=("entity_links",),
    batch_pattern="all",
)

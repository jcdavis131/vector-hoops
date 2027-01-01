"""One Wikipedia page as it read on a past date.

Today's page would leak the future: it lists what had not yet happened. So a
season's text is the last revision before 1 October, when the season begins.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import TYPE_CHECKING
from urllib.parse import quote

from ingest import FetchError

from datafactory.source import Check, share_check
from datafactory.wikitext import plain

if TYPE_CHECKING:
    from datafactory.contracts import Row
    from datafactory.source import Job

URL = "https://en.wikipedia.org/w/api.php"
MARKUP = ("{{", "}}", "[[", "]]", "<ref")
HOLE = re.compile(r"\b(at|by|from|in|is|of|the|to) [,.](\s|$)")  # a word was lost here


def cutoff(season: str) -> str:
    day = dt.date(int(season[:4]), 9, 30)
    if day >= dt.date.today():
        raise FetchError(f"{season} has not started, so its texts do not exist yet")
    return day.isoformat()


def api_error(data: bytes) -> str | None:
    """MediaWiki reports trouble, such as a server that is behind, inside a normal reply."""
    return json.loads(data).get("error", {}).get("code")


def page_before(job: Job, name: str, title: str, season: str, **params: object) -> Row | None:
    """The `documents` columns that come from the page, or None (and counted) if there was no page."""
    as_of = cutoff(season)
    query = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "maxlag": 5,
        "prop": "revisions",
        "titles": title,
        "rvprop": "ids|timestamp|content",
        "rvslots": "main",
        "rvlimit": 1,
        "rvdir": "older",
        "rvstart": f"{as_of}T23:59:59Z",
        "meta": "siteinfo",
        "siprop": "rightsinfo",
        **params,
    }
    reply = json.loads(job.fetch(name, URL, query, refuse=api_error))
    page = reply["query"]["pages"][0]
    if not page.get("revisions"):
        job.skip("page did not exist yet")
        return None
    revision = page["revisions"][0]
    source = revision["slots"]["main"]["content"]
    if source.lstrip().upper().startswith("#REDIRECT"):
        job.skip("page was only a redirect then")
        return None
    text = plain(source)
    return {
        "doc_id": f"enwiki:{revision['revid']}:{season}",
        "season": season,
        "title": page["title"],
        "text": text,
        "chars": len(text),
        "url": f"https://en.wikipedia.org/w/index.php?title={quote(page['title'])}&oldid={revision['revid']}",
        "licence": reply["query"]["rightsinfo"]["text"],
        "written_at": revision["timestamp"][:10],
        "known_at": as_of,
    }


def text_checks(docs: list[Row]) -> list[Check]:
    n = len(docs)
    return [
        share_check(
            "nothing written after the cut-off date", sum(d["written_at"] <= d["known_at"] for d in docs), n, 1.0
        ),
        share_check("text is about basketball", sum("basketball" in d["text"].lower() for d in docs), n, 0.98),
        share_check("no markup left", sum(not any(m in d["text"] for m in MARKUP) for d in docs), n, 0.98),
        share_check("no sentence lost a word", sum(not HOLE.search(d["text"]) for d in docs), n, 0.9),
    ]

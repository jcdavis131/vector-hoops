"""Turn a Wikipedia page's source into plain sentences."""

from __future__ import annotations

import html
import re

_INNER_TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
_INNER_TABLE = re.compile(r"\{\|(?:(?!\{\||\|\}).)*\|\}", re.S)
_INNER_LINK = re.compile(r"\[\[([^\[\]]*)\]\]")
_MEDIA = re.compile(r"\s*:?(file|image|category)\s*:", re.I)


def _link(match: re.Match[str]) -> str:
    """[[page|words]] is words, [[page]] is page, and a picture or category is nothing."""
    inside = match.group(1)
    return "" if _MEDIA.match(inside) else inside.rsplit("|", 1)[-1]


def _until_stable(pattern: re.Pattern[str], replace: object, text: str) -> str:
    """Nested markup is removed from the inside out."""
    while (shorter := pattern.sub(replace, text)) != text:  # type: ignore[arg-type]
        text = shorter
    return text


_TAIL = re.compile(
    r"^=+\s*(references|notes|see also|external links|further reading|career statistics)\s*=+\s*$", re.I | re.M
)


def plain(source: str) -> str:
    text = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S | re.I)
    text = _until_stable(_INNER_TEMPLATE, "", text)
    text = _until_stable(_INNER_TABLE, "", text)
    text = _until_stable(_INNER_LINK, _link, text)
    text = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"'{2,}", "", html.unescape(text)).replace("\xa0", " ")
    text = _TAIL.split(text, maxsplit=1)[0]
    text = re.sub(r"^=+\s*(.*?)\s*=+\s*$", r"\1", text, flags=re.M)
    text = re.sub(r"^[*#:;]+\s*", "", text, flags=re.M)
    text = re.sub(r"\(\s*[;,]\s*", "(", text)
    text = re.sub(r"\s*\(\s*\)", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()

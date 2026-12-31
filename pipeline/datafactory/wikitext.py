"""Turn a Wikipedia page's source into plain sentences."""

from __future__ import annotations

import html
import re

_TEMPLATE = re.compile(r"\{\{([^{}]*)\}\}")
_TABLE = re.compile(r"\{\|(?:(?!\{\||\|\}).)*\|\}", re.S)
_LINK = re.compile(r"\[\[([^\[\]]*)\]\]")
_MEDIA = re.compile(r"\s*:?(file|image|category)\s*:", re.I)
_HEADING = re.compile(r"(=+)\s*(.*?)\s*=+\s*")
_NUMBER = re.compile(r"[\d.,+/]+")
_NOT_PROSE = {"references", "notes", "see also", "external links", "further reading", "career statistics"}


def _link(match: re.Match[str]) -> str:
    """[[page|words]] is words, [[page]] is page, and a picture or category is nothing."""
    inside = match.group(1)
    return "" if _MEDIA.match(inside) else inside.rsplit("|", 1)[-1]


def _template(match: re.Match[str]) -> str:
    """The words of a template that stands inside a sentence. Any other template is nothing."""
    name, *parts = (part.strip() for part in match.group(1).split("|"))
    name = name.lower().replace("\N{EN DASH}", "-")
    named = {k.strip(): v.strip() for k, _, v in (p.partition("=") for p in parts if "=" in p)}
    given = [p for p in parts if "=" not in p]
    if name == "height":
        return " ".join(f"{named[unit]} {unit}" for unit in ("ft", "in", "m", "cm") if unit in named)
    if name in ("convert", "cvt"):  # 5|ft|11|in|m: the measures come first, then the unit to convert to
        words = []
        for amount, unit in zip(given[::2], given[1::2], strict=False):
            if not _NUMBER.fullmatch(amount):
                break
            words += [amount, unit]
        return " ".join(words)
    if name in ("win-loss record", "winning percentage", "winpct"):
        won, lost = (named.get("w"), named.get("l")) if "w" in named else (*given, "", "")[:2]
        if name == "win-loss record" or named.get("record"):
            return f"{won}\N{EN DASH}{lost}" if won and lost else ""
        if not (won or "").isdigit() or not (lost or "").isdigit() or int(won) + int(lost) == 0:
            return ""
        return f"{int(won) / (int(won) + int(lost)):.3f}".removeprefix("0")
    if name in ("frac", "fraction", "sfrac"):  # 5|1|2 is five and a half
        return {1: "1/{}", 2: "{}/{}", 3: "{} {}/{}"}.get(len(given), "").format(*given)
    if name in ("nbsp", "spaces"):
        return " "
    if name == "as of" and given:
        months = dict(
            enumerate(
                "January February March April May June July August September October November December".split(), 1
            )
        )
        month = months.get(int(given[1])) if len(given) > 1 and given[1].isdigit() else None
        return " ".join(filter(None, ("as of" if named.get("lc") else "As of", month, given[0])))
    if name in ("nbay", "nba year") and given and given[0].isdigit():
        start = int(given[0])
        shown = {"start": f"{start}", "end": f"{start + 1}"}
        years = shown.get(given[1] if len(given) > 1 else "", f"{start}\N{EN DASH}{(start + 1) % 100:02}")
        return f"{years} {named.get('app', '')}".strip()
    if name in ("nbafy", "nba finals year", "nasg", "nowrap", "nobr", "ill", "interlanguage link") or name.startswith(
        "lang-"
    ):
        return named.get("lt") or named.get("1") or (given[0] if given else "")
    if name == "lang":
        return given[1] if len(given) > 1 else ""
    return ""


def _until_stable(pattern: re.Pattern[str], replace: object, text: str) -> str:
    """Nested markup is removed from the inside out."""
    while (shorter := pattern.sub(replace, text)) != text:  # type: ignore[arg-type]
        text = shorter
    return text


def _prose(text: str) -> str:
    """Leave out reference lists and tables of numbers, up to the next heading of the same rank."""
    kept, leaving_out = [], 0
    for line in text.split("\n"):
        if heading := _HEADING.fullmatch(line):
            rank = len(heading.group(1))
            if leaving_out and rank > leaving_out:
                continue
            leaving_out = rank if heading.group(2).lower() in _NOT_PROSE else 0
            line = heading.group(2)
        if not leaving_out:
            kept.append(line)
    return "\n".join(kept)


def plain(source: str) -> str:
    text = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S | re.I)
    text = _until_stable(_LINK, _link, text)
    text = _until_stable(_TEMPLATE, _template, text)
    text = _until_stable(_TABLE, "", text)
    text = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", text)
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    text = re.sub(r"'{2,}", "", html.unescape(text)).replace("\xa0", " ")
    text = _prose(text)
    text = re.sub(r"^[*#:;]+\s*", "", text, flags=re.M)
    text = re.sub(r"\((?:\s*[;,])+\s*", "(", text)
    text = re.sub(r"(?:\s*[;,])+\s*\)", ")", text)
    text = re.sub(r"\s*\(\s*\)", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()

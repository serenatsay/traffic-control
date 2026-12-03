"""Cautious text measuring for the map, because Python cannot measure fonts."""

from __future__ import annotations

import re
from html import escape


def clean(text: str | None) -> str:
    """One line, with no hidden or direction-changing characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in text or "").split())


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def short(text: str, limit: int) -> str:
    return escape(clip(text, limit))


def width(text: str, size: float) -> float:
    """A cautious guess at how wide text is."""
    def em(c: str) -> float:
        if c in "…“”":
            return 0.9 if c == "…" else 0.5
        if not c.isascii():
            return 1.4
        return 1.0 if c in "mwMW@%" else 0.75 if c.isupper() else 0.35 if c in "fijlrt.,:;'!| " else 0.64
    return size * sum(map(em, text))


def fit(text: str, size: float, room: float = 600) -> str:
    if width(text, size) <= room:
        return text
    while text and width(text + "…", size) > room:
        text = text[:-1]
    return text.rstrip() + "…"


def line_count(text: str, size: float, room: float) -> int:
    """How many lines a browser needs at most, breaking at spaces, hyphens and slashes."""
    count, used = 1, 0.0
    for part in re.findall(r"[^\s/-]*[\s/-]?", text):
        need = width(part, size)
        if used + need > room and used:
            count, used = count + 1, 0.0
        # A part longer than a whole line is broken anywhere.
        while need > room:
            count, need = count + 1, need - room
        used += need
    return count

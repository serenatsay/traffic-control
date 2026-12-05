"""Cautious text measuring for the map, because Python cannot measure fonts."""

from __future__ import annotations

import re
from html import escape


def clean(text: str | None) -> str:
    """One line, with no hidden or direction-changing characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in text or "").split())


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def commit_counts(plane: dict) -> str:
    ahead, behind = plane.get("ahead"), plane.get("behind")
    if ahead is None or behind is None:
        return "Could not count its commits"
    new = "No new changes" if plane.get("nothing_to_add") else f"{ahead} new"
    parts = [*([new] if ahead else []), *([f"missing {behind} from main"] if behind else [])]
    return " \u00b7 ".join(parts) or "No new commits"


def count_line(plane: dict) -> str:
    """Commit counts, then its pull request if it has one."""
    counted = commit_counts(plane)
    return f"{counted} \u00b7 {pull_text(plane)}" if plane.get("pull") else counted


def pull_text(plane: dict) -> str:
    """Its pull request on GitHub, such as "PR #4 open", or nothing."""
    pull = plane.get("pull")
    return f"PR #{pull['number']} {pull['state']}" if pull else ""


def count_html(plane: dict) -> str:
    """count_line as HTML, with the pull request linked to GitHub."""
    pull = plane.get("pull")
    if not pull or not str(pull.get("url", "")).startswith("https://github.com/"):
        return escape(count_line(plane))
    words = escape(pull_text(plane))
    link = f'<a href="{escape(pull["url"])}" target="_blank" rel="noopener">{words}</a>'
    return f"{escape(commit_counts(plane))} \u00b7 {link}"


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


# Measured in the Mac's own font, rounded up.
GROUPS = {
    0.24: "ij",
    0.245: "l",
    0.25: "|",
    0.26: "I",
    0.275: " ",
    0.285: "·",
    0.29: "',.:;",
    0.295: "/\\",
    0.3: "!",
    0.355: "ft",
    0.375: "()[]{}",
    0.38: "r",
    0.455: "1",
    0.465: "*-",
    0.47: "\"",
    0.49: "`",
    0.505: "?s",
    0.515: "x",
    0.53: "Jz",
    0.535: "_kvy",
    0.545: "a",
    0.55: "c",
    0.56: "L",
    0.565: "Fe",
    0.575: "nu",
    0.58: "7ho",
    0.585: "E",
    0.595: "2",
    0.6: "gpq",
    0.605: "bd",
    0.61: "5",
    0.62: "03#$+<=>^~",
    0.625: "PT",
    0.63: "689S",
    0.635: "4",
    0.645: "RY",
    0.65: "BK",
    0.655: "Z",
    0.665: "AV",
    0.67: "X",
    0.705: "&C",
    0.72: "D",
    0.73: "U",
    0.735: "HN",
    0.74: "G",
    0.765: "OQw",
    0.86: "m",
    0.865: "M",
    0.91: "@",
    0.915: "%",
    0.96: "W",
}
LETTERS = {c: size for size, group in GROUPS.items() for c in group}


def letter(c: str) -> float:
    """How wide one letter is in a wrapped line."""
    if c in LETTERS:
        return LETTERS[c]
    return 1.0 if c < "\u0250" else 1.1 if "\u2e80" <= c <= "\ud7a3" else 1.4


def line_count(text: str, size: float, room: float) -> int:
    """How many lines a browser needs at most, breaking at spaces, and at hyphens before letters."""
    count, used = 1, 0.0
    for part in re.findall(r"[^\s-]*(?:-(?![^\W\d_])[^\s-]*)*[\s-]?", text):
        widths = [size * letter(c) for c in part]
        # A space at the end of a line hangs past it.
        need, hang = sum(widths), widths[-1] if part.endswith(" ") else 0.0
        if used + need - hang > room and used:
            count, used = count + 1, 0.0
        # A part longer than a whole line is broken anywhere, so up to one letter is lost on each.
        while need - hang > room:
            count, need = count + 1, need - (room - max(widths))
        used += need
    return count

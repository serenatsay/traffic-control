"""A step and its copy box, shared by everything that writes steps."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

CHAT, TERMINAL = "chat", "term"
MAIN, QUEUE, COMMIT, CHECK, DELETE = "main", "queue", "commit", "check", "delete"

LABELS = {CHAT: "Paste into that branch's chat", TERMINAL: "Terminal"}
SHAPES = {CHAT: "M20 4.5H4v12h4.5V20l4.5-3.5h7z", TERMINAL: "M5 7l5 5-5 5M12.5 17.5H19"}
SHEETS = (
    '<svg class="two" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="12" height="12" rx="2.5"/>'
    '<path d="M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5"/></svg>'
)
TICK = '<svg class="tick" viewBox="0 0 24 24" aria-hidden="true"><path pathLength="1" d="M4.5 12.5l5 5L19.5 7"/></svg>'


@dataclass(frozen=True)
class Box:
    """Text to copy, and where it goes."""

    kind: str
    text: str
    subject: str
    where: str = ""
    chat: str = ""  # The chat's name, when it is known.


@dataclass(frozen=True)
class Step:
    """One step. before and after are HTML (already escaped); box is plain text."""

    kind: str
    before: str
    box: Box | None = None
    after: str = ""
    folder: str = ""
    short: Box | None = None  # A shorter message for the map.
    shared: tuple[str, ...] = ()  # Later folders that use this step's message.


def where_to(box: Box) -> str:
    """The strip above the text."""
    if box.chat and not box.where:
        return f'<span class="where" title="{escape(box.chat)}">Paste into chat: <b>{escape(box.chat, quote=False)}</b></span>'
    return f'<span class="where">{escape(box.where or LABELS[box.kind], quote=False)}</span>'


def copy_box(box: Box, extra: str = "") -> str:
    """The strip and body used by both the map and the list."""
    # Each command line is its own block for the hanging indent; newlines stay in the text.
    rows = "".join(f'<span class="line">{escape(row)}</span>' for row in box.text.splitlines(keepends=True))
    what = "message" if box.kind == CHAT else "command"
    return (
        f'<div class="{" ".join(["code", box.kind, *extra.split()])}"><div class="bar">'
        f'<svg class="kind" viewBox="0 0 24 24" aria-hidden="true"><path d="{SHAPES[box.kind]}"/></svg>'
        f'{where_to(box)}<span class="hint" aria-hidden="true">Selected. Press ⌘C</span></div>'
        f'<div class="body"><pre>{rows}</pre><span class="pill" aria-hidden="true"></span><span class="said" aria-hidden="true">Copied</span>'
        f'<button type="button" class="copy" aria-label="{escape(f"Copy {what} for {box.subject}")}">{SHEETS}{TICK}</button></div></div>'
    )

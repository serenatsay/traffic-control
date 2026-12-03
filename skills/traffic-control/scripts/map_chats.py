"""The chat shown under a branch's name."""

from __future__ import annotations

from html import escape

from chat_links import APPS
from map_boxes import CHAT, SHAPES
from map_text import line_count

INDENT = 20  # The bubble and the gap after it.
TITLE_ROWS = 2


def primary(plane: dict) -> dict | None:
    """The newest linked chat, preferring ones that are not archived."""
    chats = plane.get("chats") or []
    return next((c for c in reversed(chats) if not c["archived"]), chats[-1] if chats else None)


def paste_title(plane: dict) -> str:
    """The chat to paste into, if there is one worth naming."""
    chat = primary(plane)
    return chat["title"] if chat and not chat["archived"] else ""


def words(plane: dict) -> tuple[str, str]:
    """The chat's name, or what stands in for it, and the small print after it."""
    chat = primary(plane)
    if not chat:
        return "", "Chat not linked"
    app, others = APPS[chat["app"]], len(plane["chats"]) - 1
    extras = [*(["archived"] if chat["archived"] else []), *([f"{others} more chat{'s' if others > 1 else ''}"] if others else [])]
    if chat["title"]:
        return chat["title"], " · ".join([app, *extras])
    return "", "\n".join([f"{app} chat (name not found)", *([" · ".join(extras)] if extras else [])])


def chat_line(plane: dict) -> str:
    title, small = words(plane)
    name = f'<span class="chat-name" title="{escape(title)}">{escape(title, quote=False)}</span>' if title else ""
    rest = "".join(f'<span class="chat-app">{row}</span>' for row in small.split("\n"))
    return (
        f'<span class="talk{"" if primary(plane) else " none"}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="{SHAPES[CHAT]}"/></svg>'
        f"<span>{name}{rest}</span></span>"
    )


def chat_height(plane: dict, room: float) -> int:
    """Pixels, at most, for chat_line."""
    title, small = words(plane)
    inner = room - INDENT
    titles = min(TITLE_ROWS, line_count(title, 13, inner)) if title else 0
    return 3 + 17 * (titles + sum(line_count(row, 12, inner) for row in small.split("\n")))

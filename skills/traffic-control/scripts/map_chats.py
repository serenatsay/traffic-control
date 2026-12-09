"""The chat shown under a branch's name."""

from __future__ import annotations

from html import escape

from chat_links import APPS
from map_boxes import CHAT, SHAPES
from map_text import clean, line_count

INDENT = 20  # The bubble and the gap after it.
TITLE_ROWS = 2
FOLDER = "M3 6.5h6l2 2.5h10v10.5H3z"
NO_BRANCH, NO_BRANCH_WORDS = "(no branch)", "Folder with no branch"


def primary(plane: dict) -> dict | None:
    """The newest chat, preferring ones that are not archived, then linked ones over ones found in the folder."""
    chats = sorted(plane.get("chats") or [], key=lambda chat: not chat.get("found"))
    return next((c for c in reversed(chats) if not c["archived"]), chats[-1] if chats else None)


def paste_title(plane: dict) -> str:
    """The chat to paste into, if there is one worth naming."""
    chat = primary(plane)
    return chat["title"] if chat and not chat["archived"] else ""


def named_by(plane: dict, title: str) -> bool:
    """Whether the branch's name on the map is already this chat title, so saying it again adds nothing."""
    return plane.get("name") in (clean(title), clean(f"{title} ({plane.get('branch')})"))


def words(plane: dict) -> tuple[str, str]:
    """The chat's name, or what stands in for it, and the small print after it."""
    chat = primary(plane)
    if not chat:
        return "", "Chat not linked"
    others = len(plane["chats"]) - 1
    where = ["in this folder"] if chat.get("found") else []
    extras = [*where, *(["archived"] if chat["archived"] else []), *([f"{others} more chat{'s' if others > 1 else ''}"] if others else [])]
    if chat["title"] and named_by(plane, chat["title"]):
        return "", " · ".join([f"{APPS[chat['app']]} chat", *extras])
    if chat["title"]:
        return chat["title"], " · ".join(extras)
    return "", "\n".join(["Chat name not found", *([" · ".join(extras)] if extras else [])])


def app_hint(chat: dict) -> str:
    """The chat's name and app, for hovering."""
    app = APPS[chat["app"]]
    return f"{chat['title']} ({app})" if chat["title"] else f"{app} chat"


def spot_line(plane: dict) -> str:
    """Only a folder on no branch needs a word about where it is."""
    if plane.get("branch") != NO_BRANCH:
        return ""
    return (
        f'<span class="talk spot"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="{FOLDER}"/></svg>'
        f'<span><span class="chat-app">{NO_BRANCH_WORDS}</span></span></span>'
    )


def spot_height(plane: dict, room: float) -> int:
    """Pixels, at most, for spot_line."""
    return 3 + 17 * line_count(NO_BRANCH_WORDS, 12, room - INDENT) if plane.get("branch") == NO_BRANCH else 0


def chat_line(plane: dict) -> str:
    title, small = words(plane)
    chat = primary(plane)
    hint = f' title="{escape(app_hint(chat))}"' if chat else ""
    name = f'<span class="chat-name"{hint}>{escape(title, quote=False)}</span>' if title else ""
    rest = "".join(
        f'<span class="chat-app"{"" if title or number else hint}>{row}</span>' for number, row in enumerate(small.split("\n")) if row
    )
    return (
        f'<span class="talk{"" if chat else " none"}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="{SHAPES[CHAT]}"/></svg>'
        f"<span>{name}{rest}</span></span>"
    )


def chat_height(plane: dict, room: float) -> int:
    """Pixels, at most, for chat_line."""
    title, small = words(plane)
    inner = room - INDENT
    titles = min(TITLE_ROWS, line_count(title, 13, inner)) if title else 0
    return 3 + 17 * (titles + sum(line_count(row, 12, inner) for row in small.split("\n") if row))

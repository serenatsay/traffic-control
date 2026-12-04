"""Finished branches to clean up, and branches that have no folder."""

from __future__ import annotations

from html import escape

from map_boxes import CHAT, SHAPES, Box, copy_box
from map_chats import FOLDER, app_hint, primary, words
from map_text import clean, count_line

BRANCH = "M7 4v16M7 14c0-5 10-2 10-8M17 6V4"
HIDDEN = "Its name has hidden characters"
# Invisible, though Python calls them printable. U+FFFD stands for bytes that could not be read.
BLANK = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, 0xFFFD, *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}


def exact(branch: str) -> bool:
    """Whether a branch can be copied just as it is shown."""
    return bool(branch) and all(c.isprintable() and c != " " and ord(c) not in BLANK for c in branch)


def groups(data: dict) -> tuple[list[dict], list[dict]]:
    """(ready to delete, finished but not ready), each branch once."""
    found = data.get("clean") or {}
    ready, held = {}, {i.get("branch") or f"?{n}": i for n, i in enumerate(found.get("held") or [])}
    for number, entry in enumerate(found.get("ready") or []):
        branch = entry.get("branch") or ""
        if branch in held:
            continue
        if exact(branch):
            ready.setdefault(branch, entry)
        else:
            held.setdefault(branch or f"!{number}", {**entry, "reason": HIDDEN})
    return list(ready.values()), list(held.values())


def on_map(data: dict) -> list[dict]:
    """The tasks to draw: finished ones listed in Clean up are left out."""
    listed = {entry.get("branch") for group in groups(data) for entry in group}
    return [p for p in data["planes"] if not (p["safe"] and p.get("branch") in listed)]


def label(entry: dict) -> str:
    return escape(clean(entry.get("name") or entry.get("branch")), quote=False)


def link(data: dict) -> str:
    """The line under the map."""
    number = sum(map(len, groups(data)))
    said = "1 finished branch is" if number == 1 else f"{number} finished branches are"
    return f'<p class="link">\U0001f9f9 {said} in <a href="#clean">Clean up</a> below.</p>' if number else ""


def small(shape: str, text: str, hint: str = "") -> str:
    title = f' title="{escape(hint)}"' if hint else ""
    return f'<small{title}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="{shape}"/></svg><span>{escape(text, quote=False)}</span></small>'


def chat_words(entry: dict) -> str:
    title, rest = words(entry)
    return " · ".join(part for part in (title, *rest.split("\n")) if part)


def tick_row(entry: dict) -> str:
    folder = entry.get("folder")
    chat = primary(entry)
    where = small(FOLDER, "Folder and branch", clean(folder)) if folder else small(BRANCH, "Branch only, no folder")
    return (
        f'<label class="ck"><input type="checkbox" hidden autocomplete="off" value="{escape(entry["branch"])}">'
        f'<span><b title="{escape(entry["branch"])}">{label(entry)}</b>{where}'
        f'{small(SHAPES[CHAT], chat_words(entry), app_hint(chat) if chat else "")}</span></label>'
    )


def lead(ready: int, target: str) -> str:
    place = escape(clean(target))
    if not ready:
        return "Nothing is ready to delete yet."
    if ready == 1:
        return f"1 finished branch looks ready to delete. Its work is already in {place} on GitHub."
    return f"{ready} finished branches look ready to delete. Their work is already in {place} on GitHub."


def held_list(held: list[dict]) -> str:
    if not held:
        return ""
    reasons = [escape(clean(entry.get("reason")), quote=False) for entry in held]
    rows = "".join(f"<li><b>{label(entry)}</b>{f'. {reason}' if reason else ''}</li>" for entry, reason in zip(held, reasons))
    return f'<details class="keep" id="keep"><summary>{len(held)} finished, but not ready to delete</summary><ul>{rows}</ul></details>'


def card(data: dict) -> str:
    """Ticks and the message they make. The boxes stay hidden until a script can use them."""
    ready, held = groups(data)
    if not ready and not held:
        return ""
    choose = '<label class="all" hidden><input type="checkbox" hidden autocomplete="off" id="all">Select all</label>' if ready else ""
    box = copy_box(Box(CHAT, "", "cleaning up", "Paste into any chat in this project"))
    body = (
        f'<div class="grid" role="group" aria-labelledby="clean-title">{"".join(map(tick_row, ready))}</div>'
        f'<div id="pick" hidden>{box}<p class="note">The chat checks each branch again and asks before deleting.</p></div>'
    ) if ready else ""
    return (
        '<section class="card" id="clean" aria-labelledby="clean-title">'
        f'<div class="chead"><h2 id="clean-title"><span aria-hidden="true">\U0001f9f9 </span>Clean up</h2>{choose}</div>'
        f'<p class="lead">{lead(len(ready), data["target"])}</p>{body}{held_list(held)}</section>'
    )


def loose(data: dict) -> str:
    """Branches that are not open in any folder."""
    rows = data.get("loose") or []
    if not rows:
        return ""
    items = "".join(
        f"<li><b>{label(row)}</b><br>{f'{escape(chat_words(row), quote=False)}<br>' if primary(row) else ''}{count_line(row)}</li>" for row in rows
    )
    title = "1 branch without a folder" if len(rows) == 1 else f"{len(rows)} branches without a folder"
    return (
        f'<details id="nofolder"><summary>{title}</summary>'
        f"<p>Saved branches that aren’t open in any folder on your Mac.</p><ul>{items}</ul></details>"
    )

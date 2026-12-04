"""Finished branches to clean up, and branches that have no folder."""

from __future__ import annotations

from html import escape
from pathlib import Path

from map_boxes import CHAT, SHAPES, Box, copy_box
from map_chats import FOLDER, app_hint, paste_title, primary, words
from map_text import clean, count_line

BRANCH = "M7 4v16M7 14c0-5 10-2 10-8M17 6V4"
HIDDEN = "Its name has hidden characters"
ASK = "Compare this branch with {target}, read-only, and confirm nothing is left to add. Do not change anything."
# The installed folder name is what people type, as in the Commands list.
SKILL = Path(__file__).resolve().parents[1].name
# Invisible, though Python calls them printable. U+FFFD stands for bytes that could not be read.
BLANK = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, 0xFFFD, *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}


def exact(branch: str) -> bool:
    """Whether a branch can be copied just as it is shown."""
    return bool(branch) and all(c.isprintable() and c != " " and ord(c) not in BLANK for c in branch)


def three(data: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """(ready to delete, finished but not ready, already in main as separate copies), each branch once.

    Held wins over check, and check over ready. A name that can't be copied exactly is held.
    """
    found = data.get("clean") or {}
    held = {i.get("branch") or f"?{n}": i for n, i in enumerate(found.get("held") or [])}
    check: dict = {}
    for number, entry in enumerate(found.get("check") or []):
        place(entry, f"!c{number}", check, held)
    ready: dict = {}
    for number, entry in enumerate(found.get("ready") or []):
        if (entry.get("branch") or "") not in check:
            place(entry, f"!{number}", ready, held)
    return list(ready.values()), list(held.values()), list(check.values())


def place(entry: dict, spare: str, into: dict, held: dict) -> None:
    """Add the entry to its group, or to held if its name has hidden characters. Changes into and held."""
    branch = entry.get("branch") or ""
    if branch in held:
        return
    if exact(branch):
        into.setdefault(branch, entry)
    else:
        held.setdefault(branch or spare, {**entry, "reason": HIDDEN})


def groups(data: dict) -> tuple[list[dict], list[dict]]:
    """(ready to delete, finished but not ready). See three() for the branches to check first."""
    ready, held, _ = three(data)
    return ready, held


def on_map(data: dict) -> list[dict]:
    """The tasks to draw: finished ones listed in Clean up are left out.

    Safe ones go whichever group they are in. Others go only if Clean up lists them to check first.
    """
    listed = {entry.get("branch") for group in three(data) for entry in group}
    copies = {entry.get("branch") for entry in (data.get("clean") or {}).get("check") or []}
    gone = lambda p: p.get("branch") in listed and (p["safe"] or p.get("branch") in copies)  # noqa: E731
    return [p for p in data["planes"] if not gone(p)]


def label(entry: dict) -> str:
    return escape(clean(entry.get("name") or entry.get("branch")), quote=False)


def link(data: dict) -> str:
    """The line under the map."""
    number = sum(map(len, three(data)))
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
        return f"1 finished branch looks ready to delete. Nothing in it is missing from {place} on GitHub."
    return f"{ready} finished branches look ready to delete. Nothing in them is missing from {place} on GitHub."


def held_list(held: list[dict]) -> str:
    if not held:
        return ""
    reasons = [escape(clean(entry.get("reason")), quote=False) for entry in held]
    rows = "".join(f"<li><b>{label(entry)}</b>{f'. {reason}' if reason else ''}</li>" for entry, reason in zip(held, reasons))
    return f'<details class="keep" id="keep"><summary>{len(held)} finished, but not ready to delete</summary><ul>{rows}</ul></details>'


def own_commits(entry: dict) -> str:
    ahead = entry.get("ahead")
    if not isinstance(ahead, int) or isinstance(ahead, bool):
        return "Could not count its commits"
    return "1 commit of its own" if ahead == 1 else f"{ahead} commits of its own"


def check_row(entry: dict, target: str) -> str:
    """One branch to confirm in its chat, then delete by name."""
    branch, chat = entry["branch"], primary(entry)
    ask = Box(CHAT, ASK.format(target=target), f"checking {branch}", chat=paste_title(entry))
    delete = Box(CHAT, f"/{SKILL} clean -- {branch}", f"deleting {branch}", "Paste into a chat in the main project folder")
    return (
        f'<li><b title="{escape(branch)}">{label(entry)}</b>'
        f'{small(SHAPES[CHAT], chat_words(entry), app_hint(chat) if chat else "")}{small(BRANCH, own_commits(entry))}'
        f'<p>1. Ask its chat to check:</p>{copy_box(ask)}<p>2. Then delete it by name:</p>{copy_box(delete)}</li>'
    )


def check_list(check: list[dict], target: str) -> str:
    if not check:
        return ""
    target = clean(target)
    rows = "".join(check_row(entry, target) for entry in check)
    name = escape(target, quote=False)
    return (
        f'<div class="check" id="check"><h3>Already in {name} as separate copies \u2014 check first</h3>'
        f'<p class="note">Their changes are in {name} as different commits, so deleting one needs a forced delete: '
        "Clean up lists it and asks before deleting, and it can be restored afterwards.</p>"
        f"<ul>{rows}</ul></div>"
    )


def card(data: dict) -> str:
    """Ticks and the message they make. The boxes stay hidden until a script can use them."""
    ready, held, check = three(data)
    if not ready and not held and not check:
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
        f'<p class="lead">{lead(len(ready), data["target"])}</p>{body}{check_list(check, data["target"])}{held_list(held)}</section>'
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

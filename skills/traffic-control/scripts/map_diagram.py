"""Draws the branch map: lines in SVG, words in HTML on top so they wrap and can be copied."""

from __future__ import annotations

from html import escape
from math import ceil

import next_actions
from map_boxes import MAIN, TERMINAL, Step, copy_box
from map_chats import chat_height, chat_line
from map_steps import build_steps, delete_number, map_box, message_owner, queued, waiting_on_main
from map_text import clean, clip, fit, line_count, width


def remote_sentence(data: dict) -> str:
    target = data["target"]
    if data["remote"] is None:
        return f"There is no GitHub copy of {target} to compare with."
    behind, ahead = data["remote"]
    if ahead and behind:
        return f"Your Mac and GitHub each have changes on {target} that the other doesn't."
    if ahead:
        return f"{ahead} commit(s) on your Mac are not on GitHub yet."
    if behind:
        return f"Your Mac's {target} is out of date: GitHub has {behind} newer commit(s)."
    return f"Your Mac's {target} matches GitHub (last time it checked)."


def status(plane: dict, target: str = "main", owner: str = "") -> tuple[str, str, str]:
    """Colour, icon and one plain sentence for a task."""
    target = clean(target)
    if plane["missing"]:
        return "#8a8f98", "\u2754", "Its folder is missing. It may have been moved or deleted"
    if plane["unsaved"]:
        return "#e09a00", *next_actions.uncommitted_status(plane, owner)
    if plane["safe"]:
        return "#0f8a8a", "\U0001f9f9", "Safe to delete: this work is already on GitHub"
    if plane.get("already_in_main"):
        return "#5b7cfa", "\U0001f4a4", f"Its commits are {next_actions.already_there(target)}"
    if plane["ahead"] is None:
        return "#8a8f98", "\u2754", f"Could not compare it with {target}"
    if not plane["ahead"]:
        return "#5b7cfa", "\U0001f4a4", "No new work to add"
    if plane["behind"]:
        extra = ". It also edits the same files as another task" if plane["overlaps"] else ""
        return "#7c5cd6", "\U0001f504", f"First, bring in the newest changes from {target}{extra}"
    if plane["overlaps"]:
        name, files = next(iter(plane["overlaps"].items()))
        more = len(files) - 1 + len(plane["overlaps"]) - 1
        return "#e4572e", "\u26a0\ufe0f", f"Edits {clean(files[0])}, and so does {clean(name)}" + (" (plus other overlaps)" if more else "")
    return "#2a9d6f", "\u2705", f"Ready to test, then add to {target}"


def upload_note(plane: dict, target: str) -> str:
    """How much of a task GitHub has (already escaped), or nothing."""
    done, total = plane.get("uploaded") or (0, 0)
    if not done:
        return ""
    if done == total:
        before, after = "Uploaded to GitHub, but not in ", " yet"
        room = 290 - width(before + after, 13)  # The box is 290 wide after the icon.
        return escape(before + fit(clean(target), 13, room) + after)
    return f"{done} of {total} commits uploaded to GitHub"


def dot(x: int, y: int, colour: str) -> str:
    return f'<circle cx="{x}" cy="{y}" r="8" fill="#fff" stroke="{colour}" stroke-width="5"/>'


def checked_text(live: dict) -> str:
    checked = live["checked"]
    return f"{checked:%b} {checked.day}, {checked:%H:%M}"


def compare_live(live: dict, target: str) -> tuple[str, list[str]]:
    """Colour and sentences for how the live commit compares with GitHub's target."""
    behind, ahead = live["behind"], live["ahead"]
    if behind is None or ahead is None:
        return "#e09a00", [f"Could not compare it with {target}."]
    parts = []
    if behind:
        parts.append(f"{behind} commit{'s' if behind != 1 else ''} on {target} {'are' if behind != 1 else 'is'} not live yet.")
    if ahead:
        parts.append(f"{ahead} live commit{'s' if ahead != 1 else ''} {'are' if ahead != 1 else 'is'} not in {target}.")
    if parts:
        return "#e09a00", parts
    return "#2a9d6f", [f"Same commit as {target} on GitHub."]


def live_text(live: dict, target: str) -> tuple[str, str, list[str]]:
    """Colour, headline and small-print sentences (plain text, not escaped yet)."""
    when = checked_text(live)
    sha = (live["sha"] or "")[:7]
    if live["state"] == "deploying":
        pending = (live["pending"] or "")[:7]
        if live["pending_waiting"]:
            headline = f"Deploy of {pending} is waiting to start" if pending else "A deploy is waiting to start"
        else:
            headline = f"Deploying {pending} now" if pending else "Deploying now"
        now = f"Verified live right now: {sha}." if sha else "The live commit is not verified."
        return "#5b7cfa", headline, [now, f"Checked {when}."]
    if live["state"] != "live" or not sha:
        reason = clean(live["reason"]) or "the live commit is unknown"
        rolled = ["It may have been rolled back or changed in Cloudflare."] if "does not match" in reason else []
        return "#8a8f98", f"Not verified: {reason}", [*rolled, "No commit shown.", f"Checked {when}."]
    colour, parts = compare_live(live, target)
    if live["failed"]:
        colour, parts = "#e09a00", [*parts, "The newest deploy failed."]
    host = clean(live["url"])
    headline, subject = f"Live: {sha}", clean(live["subject"])
    if subject:
        room = 600 - width(headline + " \u201c\u201d", 14)
        headline += f" \u201c{fit(subject, 14, room)}\u201d"
    return colour, headline, [f"Verified {when}.", *parts, *([host] if host else [])]


def live_row(live: dict, target: str) -> str:
    """The row above the map: what the live site is running."""
    colour, headline, parts = live_text(live, clean(target if len(target) <= 14 else target[:13] + "\u2026"))
    rows = [""]
    for part in parts:
        joined = f"{rows[-1]} {part}".strip()
        rows = [*rows[:-1], joined] if not rows[-1] or width(joined, 13) <= 600 else [*rows, part]
    # A fourth row would touch the GitHub line below.
    rows = [*rows[:2], " ".join(rows[2:])] if len(rows) > 3 else rows
    dash = ' stroke-dasharray="4 10"' if colour == "#8a8f98" else ""
    return (
        f'<g id="site" data-checked="{escape(checked_text(live))}"><text x="20" y="-25" font-weight="700">Live site</text>'
        f'<path d="M190 -30H330" stroke="{colour}" stroke-width="6" stroke-linecap="round"{dash}/>'
        + dot(200, -30, colour) + dot(320, -30, colour)
        + f'<text x="340" y="-34" font-size="14" font-weight="700">{escape(fit(headline, 14))}</text>'
        + "".join(f'<text x="340" y="{18 * i - 14}" font-size="13" style="fill:#5d7287">{escape(fit(row, 13))}</text>' for i, row in enumerate(rows))
        + "</g>"
    )


# Words over the drawing stay the same size while the drawing shrinks to its narrowest
# width, so every height below is worked out for that width.
WIDE, NARROWEST = 960, 912
SCALE = NARROWEST / WIDE
NAVY, GREY = "#17324d", "#9aa9b8"
NAME_X, STATUS_X, UNDER_X = 400, 605, 345
NAME_ROOM, STATUS_ROOM, UNDER_ROOM = 195, 345, 605
FIRST_ROW, ROW_STEP, ROW_GAP, LAST_GAP = 180, 124, 40, 84
MESSAGE_ROOM = 220  # Text under a task wraps at this many pixels at every size, so its height is known.


def units(pixels: float) -> int:
    """Screen pixels as drawing units, for the narrowest drawing."""
    return ceil(pixels / SCALE)


def count_line(plane: dict) -> str:
    ahead, behind = plane["ahead"], plane["behind"]
    if ahead is None or behind is None:
        return "Could not count its commits"
    parts = [*([f"{ahead} new"] if ahead else []), *([f"missing {behind} from main"] if behind else [])]
    return " \u00b7 ".join(parts) or "No new commits"


def name_height(plane: dict) -> int:
    rows = line_count(plane["name"], 15.8, NAME_ROOM * SCALE)
    counts = line_count(count_line(plane), 13, NAME_ROOM * SCALE)
    return units(19 * rows + chat_height(plane, NAME_ROOM * SCALE) + 3 + 18 * counts)


def status_height(plane: dict, target: str, has_link: bool, owner: str = "") -> int:
    room = STATUS_ROOM * SCALE - 51  # Padding, icon and the gap after it.
    rows = line_count(status(plane, target, owner)[2], 14, room - (54 if has_link else 0))
    note = upload_note(plane, target)
    notes = line_count(note, 12.5, room - 24 - (54 if has_link else 0)) if note else 0
    return units(max(46, 18 + 19 * rows + (3 + 17 * notes if notes else 0)))


def box_height(text: str, kind: str, room: float) -> int:
    inner = room * SCALE - 115 if kind == TERMINAL else MESSAGE_ROOM  # Borders, padding and the copy button's space.
    if kind == TERMINAL:
        rows = sum(ceil((len(line.encode()) + 3) / (inner / 7.9 - 3)) for line in text.splitlines())
        return units(64 + 21 * rows)
    return units(58 + 21 * line_count(text, 14, inner))


def place(x: float, y: float, top: float, height: float) -> str:
    """Where an overlay starts, as shares of the drawing (whose top may be above 0)."""
    return f"left:{x / WIDE * 100:.3f}%;top:{(y - top) / height * 100:.3f}%"


def label(y: int, target: str, place_name: str) -> str:
    """A line's name at the left; a long target gets a row of its own."""
    whole, room = f"{target} {place_name}", 162
    if width(whole, 15) <= room:
        return f'<text x="20" y="{y}" font-weight="700">{escape(whole)}</text>'
    return (
        f'<text x="20" y="{y - 9}" font-weight="700">{escape(fit(target, 15, room))}</text>'
        f'<text x="20" y="{y + 9}" font-weight="700">{place_name}</text>'
    )


def trunk(data: dict) -> str:
    """GitHub's copy, then the local main line."""
    target = clean(data["target"])
    sentence = fit(remote_sentence({**data, "target": clip(target, 14)}), 13)
    return (
        label(45, target, "on GitHub")
        + f'<path d="M190 40H330" stroke="{GREY}" stroke-width="6" stroke-linecap="round"/>' + dot(200, 40, GREY) + dot(320, 40, GREY)
        + f'<path d="M320 52V98" stroke="{GREY}" stroke-width="3" stroke-dasharray="4 6"/>'
        + f'<text x="345" y="45" font-size="13" style="fill:#5d7287">{escape(sentence)}</text>'
        + label(115, target, "on your Mac")
        + f'<path d="M190 110H920l-14 -10m14 10l-14 10" fill="none" stroke="{NAVY}" stroke-width="6" stroke-linecap="round"/>'
        + dot(200, 110, NAVY) + dot(260, 110, NAVY) + dot(320, 110, NAVY)
    )


def under_main(data: dict, steps: list[Step]) -> tuple[str, int]:
    """Words below the main line, and where they end."""
    start, height, parts = 126, 0, []
    if data["base"] != data["target"]:
        note = f"Your Mac's copy is old, so tasks below are compared with GitHub's {clip(data['target'], 14)}."
        parts.append(f"<p>{escape(note, quote=False)}</p>")
        height += units(4 + 20 * line_count(note, 13, UNDER_ROOM * SCALE))
    for step in steps:
        if step.kind == MAIN and step.box:
            parts.append(f"{copy_box(step.box, 'on-map')}<p>{step.after}</p>")
            height += units(10 + 24) + box_height(step.box.text, step.box.kind, UNDER_ROOM)
    return "".join(parts), start + height if parts else 110


def row_tops(planes: list[dict], steps: list[Step], target: str, start: int) -> tuple[list[int], int]:
    """Each row's centre, and the drawing's height, so that nothing can touch."""
    centres: list[int] = []
    below = 0
    for plane in planes:
        pill = status_height(plane, target, delete_number(steps, plane) is not None, message_owner(steps, plane))
        half = ceil(max(name_height(plane), pill, 34) / 2)
        if centres:
            y = max(centres[-1] + ROW_STEP, centres[-1] + below + ROW_GAP + half)
        else:
            y = max(FIRST_ROW, start + 20 + half)
        box = map_box(steps, plane)
        message = units(10) + box_height(box.text, box.kind, STATUS_ROOM) if box else 0
        below = max(half, ceil(pill / 2) + message)
        centres = [*centres, y]
    height = centres[-1] + max(LAST_GAP, below + 30) if centres else max(190, start + 30)
    return centres, height


def marker(y: int, number: int, colour: str, filled: bool) -> str:
    """The numbered circle at the left of a row."""
    if not number:
        fill, ink, edge = "#dbe3ec", "#5d7287", ""
    elif filled:
        fill, ink, edge = colour, "#fff", ""
    else:
        fill, ink, edge = "#fff", colour, f' stroke="{colour}" stroke-width="2"'
    return (
        f'<circle cx="160" cy="{y}" r="{16 if edge else 17}" fill="{fill}"{edge}/>'
        f'<text x="160" y="{y + 6}" text-anchor="middle" font-weight="700" style="fill:{ink}">{number or chr(0x2013)}</text>'
    )


def row_words(plane: dict, steps: list[Step], target: str, number: int, spot: tuple[float, float, float]) -> str:
    """The name, chat, counts, advice and message of one row, in reading order."""
    name = clean(plane["name"])
    colour, icon, sentence = status(plane, target, message_owner(steps, plane))
    turn = f'<span class="vh">Number {number} in the order: </span>' if number else ""
    note = upload_note(plane, target)
    small = f"<small><span>\u2601\ufe0f</span><span>{note}</span></small>" if note else ""
    number_of_step = delete_number(steps, plane)
    how = f'<a class="how" href="#step-{number_of_step}" aria-label="{escape("How to delete " + name)}">How</a>' if number_of_step else ""
    box = map_box(steps, plane)
    hint = f"{name}: {clean(plane['folder'])}"
    return (
        f'<div class="name" style="{place(NAME_X, *spot)}" title="{escape(hint)}">'
        f'{turn}<b>{escape(name)}</b>{chat_line(plane)}<span class="counts">{count_line(plane)}</span></div>'
        f'<div class="side" style="{place(STATUS_X, *spot)}"><div class="st" style="--c:{colour}22">'
        f'<span class="ico" aria-hidden="true">{icon}</span><span class="say">{escape(sentence, quote=False)}{small}</span>{how}</div>'
        f'{copy_box(box, "on-map") if box else ""}</div>'
    )


def diagram(data: dict, steps: list[Step] | None = None) -> str:
    target, live = data["target"], data.get("live")
    steps = build_steps(data) if steps is None else steps
    queue = queued(data)
    waiting = [p for p in data["planes"] if all(p is not q for q in queue)]
    planes = [*queue, *waiting]
    words, start = under_main(data, steps)
    centres, height = row_tops(planes, steps, target, start)
    top, tall = (-70, height + 70) if live else (0, height)
    out = [f'<div class="mapin"><svg viewBox="0 {top} {WIDE} {tall}" role="img" aria-label="Branch map">']
    if live:
        out.append(live_row(live, target))
    out.append(trunk(data))
    # Longest drop first so earlier branches are painted on top of later trunks.
    for plane, y in reversed(list(zip(planes, centres))):
        out.append(f'<path d="M230 110V{y - 24}q0 24 24 24H380" fill="none" stroke="{status(plane, target)[0]}" stroke-width="6" stroke-linecap="round"/>')
    overlay = [f'<div class="main-words" style="{place(UNDER_X, 126, top, tall)}">{words}</div>'] if words else []
    for index, (plane, y) in enumerate(zip(planes, centres)):
        colour = status(plane, target)[0]
        number = index + 1 if index < len(queue) else 0
        out.extend(dot(290 + 30 * step, y, colour) for step in range(min(plane["ahead"] or 0, 4)))
        out.append(marker(y, number, colour, index == 0 and not waiting_on_main(steps)))
        overlay.append(row_words(plane, steps, target, number, (y, top, tall)))
    return "".join([*out, "</svg>", *overlay, "</div>"])

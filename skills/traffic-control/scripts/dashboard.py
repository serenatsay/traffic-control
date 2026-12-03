"""Read-only, one-page branch map of a project's worktrees."""

from __future__ import annotations

import json
import shlex
import subprocess
import textwrap
from datetime import datetime
from html import escape
from pathlib import Path

import next_actions
from next_actions import clean


def run(path: Path, *args: str, stdin: str | None = None) -> str:
    """Return Git output, or an empty string if Git cannot answer."""
    result = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.quotePath=false", "-C", str(path), *args],
        input=stdin, capture_output=True, text=True, errors="replace", timeout=60, check=False,
    )
    return result.stdout.rstrip("\n") if result.returncode == 0 else ""


def lines(path: Path, *args: str) -> list[str]:
    return [line for line in run(path, *args).splitlines() if line]


def names(path: Path, *args: str) -> list[str]:
    """File names exactly as they are, even with quotes or line breaks in them."""
    return [name for name in run(path, *args, "-z").split("\0") if name]


def collect(root: Path, tasks: dict, trees: list[dict], target: str) -> dict:
    by_branch = {task["branch"]: task for task in tasks.values()}
    remote = run(root, "rev-list", "--left-right", "--count", f"origin/{target}...{target}").split()
    # A local main that is only behind would count GitHub's commits as each task's own.
    stale = len(remote) == 2 and int(remote[0]) > 0 and int(remote[1]) == 0
    base = f"origin/{target}" if stale else target
    planes = []
    for tree in trees:
        folder = Path(tree["worktree"])
        branch = tree.get("branch", "").removeprefix("refs/heads/")
        if "bare" in tree:
            continue
        exists = folder.is_dir()
        unsaved, deleted = set(), set()
        if exists:
            unsaved.update(names(folder, "diff", "--name-only", "HEAD"))
            unsaved.update(names(folder, "ls-files", "--others", "--exclude-standard"))
            deleted.update(names(folder, "diff", "--name-only", "--diff-filter=D", "HEAD"))
        head = tree.get("HEAD", "")
        counts = run(root, "rev-list", "--left-right", "--count", f"{base}...{head}").split()
        behind, ahead = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (None, None)
        committed = set(names(root, "diff", "--name-only", f"{base}...{head}"))
        # "-" marks a commit whose same change is already in base under another commit.
        cherry = lines(root, "cherry", base, head) if ahead else []
        task = by_branch.get(branch, {})
        summary = task.get("handoff") or "; ".join(
            lines(root, "log", "--no-merges", "--format=%s", "-2", f"{base}..{head}")
        ) or "No new commits"
        # Safe only if the branch really had its own commits (a new, empty branch did
        # not), GitHub's main holds all of them, and nothing is waiting in the folder.
        worked = any(
            entry.startswith("commit") for entry in lines(root, "reflog", "show", "--format=%gs", f"refs/heads/{branch}")
        ) if branch else False
        on_github = len(remote) == 2 and bool(run(root, "branch", "-r", "--list", f"origin/{target}", "--contains", head))
        safe = exists and tree is not trees[0] and branch != target and not unsaved and worked and on_github
        planes.append({
            "name": task.get("title") or branch or "detached",
            "branch": branch or "(no branch)",
            "folder": str(folder),
            "agent": ", ".join(task.get("agents", [])) or "not tracked",
            "ahead": ahead, "behind": behind, "missing": not exists,
            "head": head, "pending": unsaved, "deleted": deleted,
            "already_in_main": bool(cherry) and all(line.startswith("- ") for line in cherry),
            "unsaved": len(unsaved), "files": sorted(committed | unsaved),
            "is_main": branch == target,
            "summary": " ".join(summary.split()), "safe": safe,
        })
    flying = [p for p in planes if not p["is_main"]]
    next_actions.mark_copies(flying)
    next_actions.mark_committed(flying, root, target, run)
    for plane in flying:
        plane["overlaps"] = {
            other["name"]: shared
            for other in flying
            if other is not plane and (shared := sorted(set(plane["files"]) & set(other["files"])))
        }
    # Suggested order: committed and saved work only, least overlap and smallest first.
    queue = sorted(
        (p for p in flying if p["ahead"] and not p["unsaved"] and not p["already_in_main"] and not p["missing"]),
        key=lambda p: (bool(p["behind"]), len(p["overlaps"]), len(p["files"]), p["name"]),
    )
    return {
        "base": base,
        "root": trees[0]["worktree"],
        "project": Path(trees[0]["worktree"]).name,
        "target": target,
        "remote": (int(remote[0]), int(remote[1])) if len(remote) == 2 else None,
        "planes": flying,
        "main": next((p for p in planes if p["is_main"]), None),
        "queue": [p["name"] for p in queue],
        "tree": run(root, "log", "--graph", "--oneline", "--decorate", "--branches", "--remotes", "-60"),
    }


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


def status(plane: dict) -> tuple[str, str, str]:
    """Colour, icon and one plain sentence for a task."""
    if plane["missing"]:
        return "#8a8f98", "\u2754", "Its folder is missing"
    if plane["unsaved"]:
        return "#e09a00", "\u270f\ufe0f", f"{next_actions.count(plane['unsaved'])} not committed yet" + (" (may be a copy)" if plane.get("copies") or plane.get("committed") else "")
    if plane["safe"]:
        return "#0f8a8a", "\U0001f9f9", "Safe to delete: this work is already on GitHub"
    if plane.get("already_in_main"):
        return "#5b7cfa", "\U0001f4a4", f"Its commits are {next_actions.ON_MAIN}"
    if plane["ahead"] is None:
        return "#8a8f98", "\u2754", "Could not compare it with main"
    if not plane["ahead"]:
        return "#5b7cfa", "\U0001f4a4", "No new work to add"
    if plane["behind"]:
        extra = ". It also edits the same files as another task" if plane["overlaps"] else ""
        return "#7c5cd6", "\U0001f504", f"First, bring in the newest changes from main{extra}"
    if plane["overlaps"]:
        name, files = next(iter(plane["overlaps"].items()))
        more = len(files) - 1 + len(plane["overlaps"]) - 1
        return "#e4572e", "\u26a0\ufe0f", f"Edits {files[0]}, and so does {name}" + (" (plus other overlaps)" if more else "")
    return "#2a9d6f", "\u2705", "Ready to test, then add to main"


def next_step(data: dict) -> str:
    target, remote, main = data["target"], data["remote"], data["main"]
    if remote and remote[0] and remote[1]:
        return f"Sort out {target}: your Mac and GitHub each have changes the other doesn't"
    if remote and remote[0]:
        return f"Update your Mac's {target} with the newest changes from GitHub"
    if main and main["unsaved"]:
        return f"Commit or set aside the changed files in your {target} folder"
    if data["queue"]:
        first = data["queue"][0]
        if any(p["name"] == first and p["behind"] for p in data["planes"]):
            return f'Bring the newest {target} into "{first}", test it, then add it to {target}'
        return f'Test "{first}", then add it to {target}'
    unsaved = next_actions.unsaved_headline(data["planes"])
    if unsaved:
        return unsaved
    if remote and remote[1]:
        return f"Push {target} to GitHub"
    copied = next((p for p in data["planes"] if p.get("already_in_main") and not p["safe"]), None)
    if copied:
        return f'Ask the chat for "{clean(copied["name"])}" to confirm nothing is left to add'
    return "Nothing waiting. Start something new"


def short(text: str, limit: int) -> str:
    return escape(text if len(text) <= limit else text[: limit - 1] + "\u2026")


def wrap(x: int, y: int, value: str, width: int, extra: str = "") -> str:
    """SVG text that continues on new lines instead of being cut off."""
    rows = textwrap.wrap(value, width) or [""]
    spans = "".join(f'<tspan x="{x}" y="{y + 18 * i}">{escape(row)}</tspan>' for i, row in enumerate(rows))
    return f"<text {extra}>{spans}</text>"


def dot(x: int, y: int, colour: str) -> str:
    return f'<circle cx="{x}" cy="{y}" r="8" fill="#fff" stroke="{colour}" stroke-width="5"/>'


def width(text: str, size: int) -> float:
    """A cautious guess at how wide SVG text is, because Python cannot measure it."""
    def em(c: str) -> float:
        if c in "\u2026\u201c\u201d":
            return 0.9 if c == "\u2026" else 0.5
        if not c.isascii():
            return 1.4
        return 1.0 if c in "mwMW@%" else 0.75 if c.isupper() else 0.35 if c in "fijlrt.,:;'!| " else 0.64
    return size * sum(map(em, text))


def fit(text: str, size: int, room: float = 600) -> str:
    if width(text, size) <= room:
        return text
    while text and width(text + "\u2026", size) > room:
        text = text[:-1]
    return text.rstrip() + "\u2026"


def pill_rows(text: str, size: int, limit: int, room: float = 295) -> list[str]:
    """Wrap by measured width, splitting long words, and shorten past the limit."""
    rows, row = [], ""
    for word in clean(text).split():
        if width(f"{row} {word}".strip(), size) <= room:
            row = f"{row} {word}".strip()
            continue
        if row:
            rows.append(row)
        row = ""
        for letter in word:
            if width(row + letter, size) > room:
                rows.append(row)
                row = ""
            row += letter
    rows.append(row)
    return rows if len(rows) <= limit else [*rows[:limit - 1], fit(f"{rows[limit - 1]}\u2026", size, room)]


def pill(plane: dict, y: int, target: str) -> str:
    """Status and action. At most 142 tall, so it ends before the next row's pill."""
    colour, icon, sentence = status(plane)
    facts = pill_rows(sentence, 14, 3)
    todo = pill_rows(next_actions.advice(plane, target), 14, 4)
    box = 17 * (len(facts) + len(todo)) + 23
    top = y - min(box // 2, 40)
    first = top + 25
    spans = "".join(f'<tspan x="645" y="{first + 17 * i}">{escape(row)}</tspan>' for i, row in enumerate([*facts, *todo]))
    return (
        f'<rect x="605" y="{top}" width="345" height="{box}" rx="20" fill="{colour}" fill-opacity=".13"/>'
        f'<text x="620" y="{first}" font-size="14">{icon}</text><text font-size="14">{spans}</text>'
    )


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
    checked = live["checked"]
    when = f"{checked:%b} {checked.day}, {checked:%H:%M}"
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
        headline += f" \u201c{fit(subject, 14, 600 - width(headline + ' \u201c\u201d', 14))}\u201d"
    return colour, headline, [f"Verified {when}.", *parts, *([host] if host else [])]


def live_row(live: dict, target: str) -> str:
    """The row above the map: what the live site is running."""
    colour, headline, parts = live_text(live, clean(target if len(target) <= 14 else target[:13] + "\u2026"))
    rows = [""]
    for part in parts:
        joined = f"{rows[-1]} {part}".strip()
        rows = [*rows[:-1], joined] if not rows[-1] or width(joined, 13) <= 600 else [*rows, part]
    dash = ' stroke-dasharray="4 10"' if colour == "#8a8f98" else ""
    return (
        '<text x="20" y="-25" font-weight="700">Live site</text>'
        f'<path d="M190 -30H330" stroke="{colour}" stroke-width="6" stroke-linecap="round"{dash}/>'
        + dot(200, -30, colour) + dot(320, -30, colour)
        + f'<text x="340" y="-34" font-size="14" font-weight="700">{escape(fit(headline, 14))}</text>'
        + "".join(f'<text x="340" y="{18 * i - 14}" font-size="13" style="fill:#5d7287">{escape(fit(row, 13))}</text>' for i, row in enumerate(rows))
    )


def diagram(data: dict) -> str:
    target = data["target"]
    order = {name: number for number, name in enumerate(data["queue"], 1)}
    planes = sorted(data["planes"], key=lambda p: order.get(p["name"], len(order) + 1))
    height = 190 + 150 * len(planes)
    navy, grey = "#17324d", "#9aa9b8"
    live = data.get("live")
    view = f"0 -70 960 {height + 70}" if live else f"0 0 960 {height}"
    out = [f'<svg viewBox="{view}" role="img" aria-label="Branch map">']
    if live:
        out.append(live_row(live, target))

    def text(x: int, y: int, value: str, extra: str = "") -> None:
        out.append(f'<text x="{x}" y="{y}" {extra}>{value}</text>')

    bold = 'font-weight="700"'
    # GitHub's copy, then the local main line.
    text(20, 45, f"{short(target, 14)} on GitHub", bold)
    out.append(f'<path d="M190 40H330" stroke="{grey}" stroke-width="6" stroke-linecap="round"/>')
    out.append(dot(200, 40, grey) + dot(320, 40, grey))
    out.append(f'<path d="M320 52V98" stroke="{grey}" stroke-width="3" stroke-dasharray="4 6"/>')
    text(340, 80, short(remote_sentence(data), 80), 'font-size="14"')
    text(20, 115, f"{short(target, 14)} on your Mac", bold)
    out.append(f'<path d="M190 110H920l-14 -10m14 10l-14 10" fill="none" stroke="{navy}" stroke-width="6" stroke-linecap="round"/>')
    out.append(dot(200, 110, navy) + dot(260, 110, navy) + dot(320, 110, navy))
    # Longest drop first so earlier branches are painted on top of later trunks.
    for index in reversed(range(len(planes))):
        plane = planes[index]
        colour, _, _ = status(plane)
        y = 180 + 150 * index
        out.append(f'<path d="M230 110V{y - 24}q0 24 24 24H380" fill="none" stroke="{colour}" stroke-width="6" stroke-linecap="round"/>')
    for index, plane in enumerate(planes):
        colour, _, _ = status(plane)
        y = 180 + 150 * index
        for step in range(min(plane["ahead"] or 0, 4)):
            out.append(dot(290 + 30 * step, y, colour))
        out.append(f'<g><title>{escape(plane["name"])}: {escape(plane["folder"])}</title>')
        name_rows = len(textwrap.wrap(plane["name"], 22)) or 1
        top = y - 4 - 9 * (name_rows - 1)
        out.append(wrap(400, top, plane["name"], 22, bold))
        number = order.get(plane["name"])
        out.append(f'<circle cx="160" cy="{y}" r="17" fill="{colour if number else "#dbe3ec"}"/>')
        text(160, y + 6, str(number or "\u2013"), f'text-anchor="middle" font-weight="700" style="fill:{"#fff" if number else "#5d7287"}"')
        text(400, top + 18 * name_rows + 4, f'{plane["ahead"]} new \u00b7 missing {plane["behind"]} from main' if plane["ahead"] is not None else "commits not counted", 'font-size="13" fill="#5d7287"')
        out.append(pill(plane, y, target))
        # Stay inside the name column: same width as the branch title, below the counts.
        about = textwrap.wrap(plane["summary"], 28, max_lines=4, placeholder="\u2026")
        spans = "".join(
            f'<tspan x="400" y="{top + 18 * name_rows + 24 + 17 * i}">{escape(row)}</tspan>' for i, row in enumerate(about)
        )
        out.append(f'<text font-size="12" style="fill:#42586e">{spans}</text>')
        out.append("</g>")
    if data["base"] != target:
        text(340, 135, f"Your Mac's copy is old, so tasks below are compared with GitHub's {short(target, 14)}.", 'font-size="13" fill="#5d7287"')
    out.append("</svg>")
    return "".join(out)


def instructions(data: dict) -> str:
    """A checklist built from this snapshot. Nothing here is run for the user."""
    target, remote, main = data["target"], data["remote"], data["main"]
    project = shlex.quote(data["root"])

    def code(command: str) -> str:
        return f"<pre>{escape(command)}</pre>"

    def say(message: str) -> str:
        return f"<p>Paste into that branch's chat:</p>{code(message)}"

    steps = []
    if remote and remote[0] and remote[1]:
        steps.append(f"<b>Sort out {escape(target)} first.</b> Your Mac and GitHub each have changes the other doesn't. Ask an agent to explain both before changing anything.")
    elif remote and remote[0]:
        if main:
            command = f"git -C {shlex.quote(main['folder'])} pull --ff-only"
        else:
            command = f"git -C {project} fetch origin {shlex.quote(target + ':' + target)}"
        steps.append(f"<b>Get the newest {escape(target)} from GitHub.</b> Run this in Terminal:{code(command)}If you see an error, stop and ask for help.")
    if main and main["unsaved"]:
        steps.append(f"<b>Commit or set aside</b> the {main['unsaved']} changed file(s) in your {escape(target)} folder.")
    planes = {p["name"]: p for p in data["planes"]}
    for position, name in enumerate(data["queue"]):
        plane = planes[name]
        later = " Finish the steps above and check the map again before starting this one." if position else ""
        text = f"<b>{escape(name)}</b>.{later}"
        if plane["behind"] or position:
            text += say(f"Merge the latest {target} into this branch, resolve any conflicts and run the tests.")
        else:
            text += say("Run the tests and tell me whether this branch is ready to merge.")
        if plane["overlaps"]:
            files = sorted({f for shared in plane["overlaps"].values() for f in shared})
            more = f" and {len(files) - 3} more" if len(files) > 3 else ""
            text += f"<p>Another task edits these files too, so check them carefully: {escape(', '.join(files[:3]))}{more}.</p>"
        text += f"<p>When the tests pass, add it to {escape(target)} (merge) and send it to GitHub (push). If you use pull requests, merge on GitHub, then get the newest {escape(target)} onto your Mac.</p>"
        steps.append(text)
    steps.extend(next_actions.steps(data))
    for plane in data["planes"]:
        if plane["safe"]:
            commands = f"git -C {project} worktree remove {shlex.quote(plane['folder'])}\ngit -C {project} branch -d {shlex.quote(plane['branch'])}"
            steps.append(f"<b>Optional: delete {escape(plane['name'])}.</b> First close its chats. Copy out any private settings files (such as .env), because deleting the folder removes them. Then run:{code(commands)}If you see an error, do not force it.")
    items = "".join(f"<li>{step}</li>" for step in steps) or "<li>Nothing to do right now.</li>"
    return f"<details open><summary>What to do, in order</summary><ol>{items}</ol></details>"


COMMANDS = [
    ('start "Name"', "Start a task in its own folder"),
    ('start "Name" --parallel', "Try the same task a second way"),
    ('resume "Name"', "Pick up a task again"),
    ("status", "List your tasks"),
    ('handoff "Name" --note "..."', "Save a note for the next chat"),
    ('preview "Name"', "Try the task in your browser (--stop to end)"),
    ('merge "Name"', "Check whether a task can be added to main"),
    ('merge "Name" --apply', "Add to main on your Mac (not sent to GitHub)"),
    ("map", "Open this picture, updating live"),
    ("map stop", "Stop the live updates"),
]


def command_list() -> str:
    # The installed folder name is what people type, so a renamed copy shows its own name.
    skill = escape(Path(__file__).resolve().parents[1].name)
    rows = "".join(f"<tr><td><code>/{skill} {escape(c)}</code></td><td>{escape(d)}</td></tr>" for c, d in COMMANDS)
    return f"<details open><summary>Commands</summary><p>In Codex, type $ instead of /.</p><table>{rows}</table></details>"


def live_script(seconds: int | None) -> str:
    """Reload a watched page, keeping scroll position and open sections."""
    if not seconds:
        return ""
    built = int(datetime.now().timestamp() * 1000)
    return f"""<script>
(() => {{
  const key = 'tc:' + location.pathname, sections = [...document.querySelectorAll('details')];
  const note = document.getElementById('live');
  try {{
    const saved = JSON.parse(sessionStorage.getItem(key));
    if (saved) {{ sections.forEach((s, i) => s.open = saved.open[i] ?? s.open); scrollTo(0, saved.y); }}
  }} catch (e) {{}}
  if (Date.now() - {built} > {seconds * 3000}) note.textContent = 'Not updating: live updates have stopped. Run map again.';
  // Reloading would wipe a highlight or close the copy menu, so wait while either is in use.
  const status = note.textContent;
  let dragging = false, holdUntil = 0;
  const highlighted = () => !getSelection().isCollapsed;
  const busy = () => dragging || highlighted() || Date.now() < holdUntil;
  addEventListener('mousedown', e => {{ dragging = e.button === 0; holdUntil = 0; }});
  addEventListener('mouseup', () => {{ dragging = false; }});
  addEventListener('blur', () => {{ dragging = false; }});
  addEventListener('contextmenu', () => {{ dragging = false; holdUntil = Date.now() + 10000; }});
  addEventListener('copy', () => {{ holdUntil = Date.now() + 3000; }});
  document.addEventListener('selectionchange', () => {{
    note.textContent = highlighted() ? 'Updates paused while text is highlighted. Click elsewhere to resume.' : status;
  }});
  const reload = () => {{
    if (busy()) return setTimeout(reload, 1000);
    try {{ sessionStorage.setItem(key, JSON.stringify({{ y: scrollY, open: sections.map(s => s.open) }})); }} catch (e) {{}}
    location.reload();
  }};
  setTimeout(reload, {seconds * 1000});
}})();
</script>"""


def page(data: dict) -> str:
    shared = "".join(
        f"<li><b>{escape(p['name'])}</b> and <b>{escape(other)}</b>: {escape(', '.join(files))}</li>"
        for index, p in enumerate(data["planes"])
        for other, files in p["overlaps"].items()
        if other in [q["name"] for q in data["planes"][index + 1:]]
    )
    folders = "".join(
        f"<li><b>{escape(p['name'])}</b> ({escape(p['agent'])})<br>{escape(p['summary'])}<br><code>{escape(p['branch'])}</code><br>"
        f"<code>{escape(p['folder'])}</code></li>"
        for p in data["planes"]
    )
    empty = "" if data["planes"] else "<p>No tasks in separate folders yet.</p>"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Traffic Control: {escape(data['project'])}</title>
<style>
body{{margin:0;font:15px/1.5 ui-rounded,system-ui,sans-serif;background:#eef6ff;color:#17324d}}
main{{max-width:1000px;margin:auto;padding:24px}}
.map,details{{background:#fff;border-radius:18px;padding:16px 20px;margin:14px 0;box-shadow:0 4px 18px #17324d14}}
.map{{overflow-x:auto}} .map svg{{display:block;width:100%;min-width:720px;fill:#17324d}}
.next{{background:#ffd84d;border-radius:18px;padding:14px 22px;font-size:19px;font-weight:700}}
summary{{cursor:pointer;font-weight:700}} td{{padding:4px 14px 4px 0;vertical-align:top}} pre{{overflow:auto;background:#eef2f7;padding:8px 12px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere}} li{{margin-bottom:12px}} code{{font-size:12px;overflow-wrap:anywhere}}
</style><main>
<h1>{escape(data['project'])}</h1>
<p>Snapshot taken {datetime.now():%b %d, %H:%M}. <span id="live">{f"Live: updates about every {data['refresh']} seconds." if data.get("refresh") else "Run map again to refresh."}</span></p>
<div class="next">DO THIS NEXT: {escape(next_step(data))}</div>
<p><b>Key:</b> \u2460 numbers = suggested order for adding to main (\u2013 = nothing to add yet) &nbsp; \u2705 ready to test &nbsp; \U0001f504 needs newer changes from main &nbsp; \u26a0\ufe0f edits the same files as another task &nbsp; \u270f\ufe0f not committed yet &nbsp; \U0001f4a4 no new work &nbsp; \U0001f9f9 safe to delete</p>
<p>A <b>commit</b> is a saved checkpoint. <b>new</b> = checkpoints only this task has. <b>missing from main</b> = checkpoints on main this task doesn't have yet.</p>
<div class="map">{diagram(data)}{empty}</div>
{instructions(data)}
{command_list()}
<details><summary>Files edited by more than one task</summary><ul>{shared or '<li>None found.</li>'}</ul></details>
<details><summary>Where each task lives</summary><ul>{folders}</ul></details>
<details><summary>Full history (git tree)</summary><pre>{escape(data['tree'])}</pre></details>
</main>{live_script(data.get("refresh"))}</html>"""

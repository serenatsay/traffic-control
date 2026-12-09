"""Read-only, one-page branch map of a project's worktrees."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime
from html import escape
from pathlib import Path

import integration
import map_chats
import map_clean
import next_actions
import stacking
import trial_merge
from map_assets import COPY_JS, CSS, LIVE_JS
from map_clean_assets import CLEAN_CSS, CLEAN_JS
from map_diagram import checked_text, diagram, upload_note  # noqa: F401  (used through this module)
from map_steps import build_steps, can_queue, merge_rank, queued, step_list
from map_text import clean, width  # noqa: F401

MADE_UP = re.compile(r"claude/[a-z]+-[a-z]+-[0-9a-f]{6}")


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


def made_up(branch: str) -> bool:
    """A name Claude Desktop picked by itself, like claude/objective-yalow-f03fd7, which says nothing about the work."""
    return bool(MADE_UP.fullmatch(branch))


def name_choices(plane: dict, title: str) -> list[str]:
    """Names to show for a task, shortest first."""
    if not title and made_up(plane["branch"]):
        chat = map_chats.primary(plane)
        title = chat["title"] if chat else ""
    if plane["branch"] != "(no branch)":
        return [clean(title), clean(f"{title} ({plane['branch']})")] if title else [clean(plane["branch"])]
    parts = [part for part in Path(plane["folder"]).parts if part != "/"]
    return [clean("/".join(parts[-size:])) for size in range(1, len(parts) + 1)] or ["/"]


def unique_names(choices: list[list[str]]) -> list[str]:
    """The shortest names that tell every task apart."""
    picked = [0] * len(choices)
    while True:
        found = [options[at] for options, at in zip(choices, picked)]
        longer = [at + 1 if found.count(name) > 1 and at + 1 < len(options) else at for options, at, name in zip(choices, picked, found)]
        if longer == picked:
            return found
        picked = longer


def uploaded(root: Path, head: str, target: str, heads: dict[str, str], branch: str) -> tuple[int, int] | None:
    """(commits on GitHub, all of the task's own commits), or None if that cannot be known."""
    remote_sha, target_sha = heads.get(branch), heads.get(target)
    # GitHub's newest target matters too: the task may have been merged since the last fetch.
    known = [remote_sha, *([target_sha] if target_sha else [])]
    if not all(sha and run(root, "cat-file", "-t", sha) == "commit" for sha in known):
        return None
    refs = (f"refs/heads/{target}", f"refs/remotes/origin/{target}")
    bases = [sha for ref in refs if (sha := run(root, "rev-parse", "--verify", "--quiet", ref))]
    if not bases:
        return None
    own = [head, *(f"^{sha}" for sha in [*bases, *known[1:]])]
    total = run(root, "rev-list", "--count", *own)
    left = run(root, "rev-list", "--count", *own, f"^{remote_sha}")
    return (int(total) - int(left), int(total)) if total and left else None


def base_refs(root: Path, target: str) -> tuple[str, str, list[str]]:
    """(name, full ref) of the branch tasks are compared with, and how far GitHub's copy is (behind, ahead)."""
    # Full names, so a branch that happens to be called origin/main is never mistaken for GitHub's main.
    local_ref, remote_ref = f"refs/heads/{target}", f"refs/remotes/origin/{target}"
    remote = run(root, "rev-list", "--left-right", "--count", f"{remote_ref}...{local_ref}").split()
    # A local main that is only behind would count GitHub's commits as each task's own.
    stale = len(remote) == 2 and int(remote[0]) > 0 and int(remote[1]) == 0
    return (f"origin/{target}", remote_ref, remote) if stale else (target, local_ref, remote)


def folder_changes(folder: Path) -> tuple[set[str], set[str]]:
    """(uncommitted files, deleted files) in a folder; nothing if it is gone."""
    if not folder.is_dir():
        return set(), set()
    unsaved = {*names(folder, "diff", "--name-only", "HEAD"), *names(folder, "ls-files", "--others", "--exclude-standard")}
    return unsaved, set(names(folder, "diff", "--name-only", "--diff-filter=D", "HEAD"))


def counts(root: Path, base_ref: str, head: str) -> tuple[int | None, int | None]:
    """(behind, ahead), or Nones if Git cannot say."""
    found = run(root, "rev-list", "--left-right", "--count", f"{base_ref}...{head}").split()
    return (int(found[0]), int(found[1])) if len(found) == 2 else (None, None)


def branch_files(root: Path, base_ref: str, head: str, ahead: int | None, is_task: bool = True) -> tuple[bool, set[str]]:
    """(merging would change nothing, committed files a merge would bring in)."""
    nothing_to_add = bool(ahead) and is_task and trial_merge.adds_nothing(root, base_ref, head)
    # Edits that a merge would not bring in cannot clash with another task.
    return nothing_to_add, set() if nothing_to_add else set(names(root, "diff", "--name-only", f"{base_ref}...{head}"))


def own_pull(root: Path, pull: dict | None, head: str) -> dict | None:
    """The pull request, unless it is a finished one from an earlier use of the same branch name."""
    if not pull or pull["state"] == "open" or not pull.get("head"):
        return pull
    held = subprocess.run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", pull["head"], head], capture_output=True, check=False,
    ).returncode == 0
    return pull if held else None


def overlaps(plane: dict, planes: list[dict]) -> dict[str, list[str]]:
    """Each other task's name, with the files it shares with this one."""
    return {
        other["name"]: shared
        for other in planes
        if other is not plane and (shared := stacking.shared_files(plane, other))
    }


def collect(
    root: Path, tasks: dict, trees: list[dict], target: str, heads: dict[str, str] | None = None,
    chats: dict[str, list[dict]] | None = None, loose_chats: dict[str, list[dict]] | None = None,
    pulls: dict[str, dict] | None = None,
) -> dict:
    """chats is by branch. loose_chats is by folder, for folders with no branch."""
    by_branch = {task["branch"]: task for task in tasks.values()}
    base, base_ref, remote = base_refs(root, target)
    planes = []
    for tree in trees:
        folder = Path(tree["worktree"])
        branch = tree.get("branch", "").removeprefix("refs/heads/")
        if "bare" in tree:
            continue
        exists = folder.is_dir()
        unsaved, deleted = folder_changes(folder)
        head = tree.get("HEAD", "")
        behind, ahead = counts(root, base_ref, head)
        nothing_to_add, committed = branch_files(root, base_ref, head, ahead, branch != target)
        # "-" marks a commit whose same change is already in base under another commit.
        cherry = lines(root, "cherry", base_ref, head) if ahead else []
        task = by_branch.get(branch, {})
        summary = task.get("handoff") or "; ".join(
            lines(root, "log", "--no-merges", "--format=%s", "-2", f"{base_ref}..{head}")
        ) or "No new commits"
        # Safe only if the branch really had its own commits (a new, empty branch did
        # not), GitHub's main holds all of them, and nothing is waiting in the folder.
        worked = any(
            entry.startswith("commit") for entry in lines(root, "reflog", "show", "--format=%gs", f"refs/heads/{branch}")
        ) if branch else False
        on_github = len(remote) == 2 and bool(run(root, "branch", "-r", "--list", f"origin/{target}", "--contains", head))
        safe = exists and tree is not trees[0] and branch != target and not unsaved and worked and on_github
        planes.append({
            "branch": branch or "(no branch)",
            "folder": str(folder),
            "agent": ", ".join(task.get("agents", [])) or "not tracked",
            "ahead": ahead, "behind": behind, "missing": not exists,
            "chats": (chats or {}).get(branch, []) if branch else (loose_chats or {}).get(tree["worktree"], []),
            "head": head, "pending": unsaved, "deleted": deleted,
            "already_in_main": bool(cherry) and all(line.startswith("- ") for line in cherry),
            "nothing_to_add": nothing_to_add,
            "unsaved": len(unsaved), "files": sorted(committed | unsaved),
            "is_main": branch == target,
            "uploaded": uploaded(root, head, target, heads or {}, branch) if branch and branch != target else None,
            "summary": " ".join(summary.split()), "safe": safe,
            "pull": own_pull(root, (pulls or {}).get(branch) if branch and branch != target else None, head),
        })
    flying = [p for p in planes if not p["is_main"]]
    choices = [name_choices(p, by_branch.get(p["branch"], {}).get("title") or "") for p in flying]
    flying = [{**plane, "name": name} for plane, name in zip(flying, unique_names(choices))]
    next_actions.mark_copies(flying)
    next_actions.mark_committed(flying, root, target, run)
    flying = stacking.mark_stacks(flying, root)
    flying = [{**plane, "overlaps": overlaps(plane, flying)} for plane in flying]
    # Suggested order: committed and saved work only, least overlap and smallest first.
    # A task built on another one brings it in, so only the outermost of a stack is queued.
    queue = stacking.outermost(sorted(filter(can_queue, flying), key=merge_rank))
    flying = stacking.mark_covered(flying, queue)
    import clean_check

    finished = clean_check.survey(root, tasks, trees, target, base_ref, flying, chats or {})
    return {
        **finished,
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


def next_step(data: dict) -> str:
    target, remote, main = data["target"], data["remote"], data["main"]
    if remote and remote[0] and remote[1]:
        return f"Sort out {target} first. Your Mac and GitHub each have changes the other doesn't"
    if remote and remote[0]:
        return f"Update your Mac's {target} with the newest changes from GitHub"
    if main and main["unsaved"]:
        return f"Commit or set aside the changed files in your {target} folder"
    first = next(iter(queued(data)), None)
    if first:
        if first["behind"]:
            return f'Bring the newest {target} into "{first["name"]}", test it, then add it to {target}'
        return f'Test "{first["name"]}", then add it to {target}'
    unsaved = next_actions.unsaved_headline(data["planes"])
    if unsaved:
        return unsaved
    if remote and remote[1]:
        return f"Push {target} to GitHub"
    copied = next(iter(next_actions.copied_commits(data["planes"], next_actions.to_check(data))), None)
    if copied:
        return f'Ask the chat for "{clean(copied["name"])}" to confirm nothing is left to add'
    ready, held, check = map_clean.three(data)
    if ready:
        return "Nothing waiting in your folders. Clean up finished branches below, or start something new"
    if check:
        what = "the branches already in {} as separate copies" if len(check) > 1 else "the branch already in {} as a separate copy"
        return f"Nothing waiting in your folders. Check {what.format(target)} below, or start something new"
    return f"Nothing waiting{' in your folders' if held or data.get('loose') else ''}. Start something new"


COMMANDS = [
    ('start "Name"', "Start a task in its own folder"),
    ('start "Name" --parallel', "Try the same task a second way"),
    ('resume "Name"', "Pick up a task again"),
    ('link "Name"', "Show this chat's name on the map"),
    ("status", "List your tasks"),
    ('handoff "Name" --note "..."', "Save a note for the next chat"),
    ('preview "Name"', "Try the task in your browser (--stop to end)"),
    ('report "Name"', "List the files a task changed and which other tasks change them too"),
    ("integrate", "See which chat merges and releases (--claim to take that role)"),
    ('merge "Name"', "Check whether a task can be added to main"),
    ('merge "Name" --apply', "Add to main on your Mac (not sent to GitHub)"),
    ("clean", "Delete finished branches (asks first)"),
    ("map", "Open this picture, updating live"),
    ("map stop", "Stop the live updates"),
]


def command_list() -> str:
    # The installed folder name is what people type, so a renamed copy shows its own name.
    skill = escape(Path(__file__).resolve().parents[1].name)
    rows = "".join(f"<tr><td><code>/{skill} {escape(c)}</code></td><td>{escape(d)}</td></tr>" for c, d in COMMANDS)
    return f'<details open id="commands"><summary>Commands</summary><p>In Codex, type $ instead of /.</p><table>{rows}</table></details>'


KEY = (
    "<p><b>Key:</b> \u2460 numbers = suggested order for adding to main (\u2013 = nothing to add yet) &nbsp; \u2705 ready to test"
    " &nbsp; \U0001f504 needs newer changes from main &nbsp; \u26a0\ufe0f edits the same files as another task, or may be a copy of other work"
    " &nbsp; \u270f\ufe0f not committed yet &nbsp; \U0001f4a4 no new work, nothing left to add to main, or already in main as a separate copy &nbsp; \u2754 could not be checked &nbsp; \U0001f9f9 finished: its work is in main on GitHub"
    " &nbsp; \u2601\ufe0f uploaded to GitHub</p>"
    "<p>A <b>commit</b> is a saved checkpoint. <b>new</b> = checkpoints only this task has."
    " <b>missing from main</b> = checkpoints on main this task doesn't have yet.</p>"
)
UNTIMED = datetime(2000, 1, 1)


def sections(data: dict) -> str:
    """The closed sections under the commands."""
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
    return f"""<details id="shared"><summary>Files edited by more than one task</summary><ul>{shared or '<li>None found.</li>'}</ul></details>
<details id="folders"><summary>Where each task lives</summary><ul>{folders}</ul></details>
<details id="history"><summary>Full history (git tree)</summary><pre>{escape(data['tree'])}</pre></details>
<details id="symbols"><summary>What the symbols mean</summary>{KEY}</details>"""


def header(data: dict, now: datetime) -> str:
    if data.get("refresh"):
        text = f"Live. Last change {now:%H:%M}"
    else:
        text = f"Snapshot taken {now:%b %d, %H:%M}. Run map again to refresh."
    return f'<header><h1>{escape(data["project"])}</h1><span id="live" data-at="{int(now.timestamp() * 1000)}">{text}</span></header>'


def render(data: dict, now: datetime, mark: str) -> str:
    steps = build_steps(data)
    empty = "" if data["planes"] else "<p>No tasks in separate folders yet.</p>"
    seconds = data.get("refresh")
    live = f' data-stamp="{mark}" data-seconds="{seconds}"' if seconds else ""
    ready, held, check = map_clean.three(data)
    script = f"<script>{COPY_JS}{CLEAN_JS if ready else ''}{LIVE_JS if seconds else ''}</script>"
    other = bool(ready or held or check or data.get("loose"))
    return f"""<!doctype html><html lang="en"{live}><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Traffic Control: {escape(data['project'])}</title>
<style>{CSS}{CLEAN_CSS}</style><main>
<span id="said" class="vh" role="status"></span>
{header(data, now)}
<div class="next">DO THIS NEXT: {escape(next_step(data))}</div>
<div class="map">{diagram(data, steps)}{empty}{map_clean.link(data)}</div>
{map_clean.card(data)}{map_clean.loose(data)}
{integration.map_line(data)}{step_list(steps, other)}
{command_list()}
{sections(data)}
</main>{script}</html>"""


def stamp(data: dict) -> str:
    """A fingerprint of everything on the page except times, so only real changes count."""
    live = data.get("live")
    untimed = {**data, "live": {**live, "checked": UNTIMED} if live else live}
    return hashlib.sha256(render(untimed, UNTIMED, "").encode("utf-8", "replace")).hexdigest()


def saved_stamp(path: Path) -> str | None:
    """The fingerprint of a page already on disk; None for a one-off map or no page."""
    try:
        with path.open(encoding="utf-8", errors="replace") as page_file:
            found = re.match(r'<!doctype html><html lang="en" data-stamp="([0-9a-f]{64})"', page_file.read(200))
    except OSError:
        return None
    return found[1] if found else None


def page(data: dict, now: datetime | None = None) -> str:
    return render(data, now or datetime.now(), stamp(data) if data.get("refresh") else "")


def replace_text(path: Path, text: str) -> None:
    """Replace in one step so a reloading browser never reads half a file."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # Two commands may write at once.
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(output: Path, data: dict) -> None:
    """Write the page, and for a live map the small file the page asks for changes."""
    sidecar, live = output.with_suffix(".js"), data.get("live")
    if not data.get("refresh"):
        replace_text(output, page(data))
        sidecar.unlink(missing_ok=True)  # Nothing updates this page, so nothing may say otherwise.
        return
    mark = stamp(data)
    if saved_stamp(output) != mark:
        replace_text(output, page(data))
    update = {"stamp": mark, "at": int(time.time() * 1000), "checked": checked_text(live) if live else None}
    replace_text(sidecar, f"window.tcUpdate && window.tcUpdate({json.dumps(update)});\n")

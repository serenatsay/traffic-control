"""Which branches are finished, and what stands in the way of deleting each one. Read-only."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from chat_links import APPS
from clean_files import private_files, private_reason
from map_text import clean
from trial_merge import adds_nothing

SCAN_SECONDS = 60  # How long a live map may reuse a look at a folder's files.
WORKERS = 8
COUNTS_KEPT = 5000
MAIN_NAMES = frozenset(("main", "master"))
OPERATIONS = (
    ("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("sequencer", "cherry-pick"),
    ("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("BISECT_LOG", "bisect"),
)
BUSY = (
    ("rebase-merge/head-name", "rebase"), ("rebase-apply/head-name", "rebase"), ("rebase-merge/update-refs", "rebase"), ("BISECT_START", "bisect"),
)
MISSING = "Its folder is missing. Its committed work is safe in the branch"
UNCHECKED = "I couldn't check it safely"
NEW = "It was made in the last day and has no commits yet"
NO_AGE = "It has no commits yet, and I couldn't tell when it was made"
NEW_SECONDS = 24 * 60 * 60  # A branch this new may be about to be used.

_SCANS: dict[tuple[str, str], tuple[float, str]] = {}
_HELD: set[tuple[str, str]] = set()
_COUNTS: dict[tuple[str, str], tuple[int, int]] = {}
_EMPTY: dict[tuple[str, str], bool] = {}


def git(path: Path, *args: str, timeout: int = 20) -> str | None:
    """Git's output, or None if Git could not answer."""
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.quotePath=false", "-c", "core.fsmonitor=false", "-C", str(path), *args],
            capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", timeout=timeout, check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def rev(path: Path, name: str) -> str:
    return (git(path, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}") or "").strip()


def ancestor(root: Path, commit: str, of: str) -> bool:
    """Whether of already holds commit. Commits never change, so a yes is remembered."""
    if not commit or not of or commit == of:
        return bool(commit) and commit == of
    if (commit, of) not in _HELD:
        if git(root, "merge-base", "--is-ancestor", commit, of) is None:
            return False
        if len(_HELD) > COUNTS_KEPT:
            _HELD.clear()
        _HELD.add((commit, of))
    return True


def fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def inside(path: str, folder: str) -> bool:
    """Whether path is folder or below it, treating capital letters alike as macOS does."""
    inner, outer = fold(os.path.realpath(path)), fold(os.path.realpath(folder))
    return inner == outer or inner.startswith(outer.rstrip(os.sep) + os.sep)


def git_dir(folder: Path) -> Path | None:
    """A linked worktree's own Git folder."""
    try:
        text = (folder / ".git").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    return (folder / text[len("gitdir:"):].strip()).resolve() if text.startswith("gitdir:") else None


def busy_branches(common: Path) -> dict[str, str]:
    """Branches in the middle of a rebase or bisect in any folder, and which of the two it is."""
    try:
        folders = [common, *((common / "worktrees").iterdir() if (common / "worktrees").is_dir() else ())]
    except OSError:
        folders = [common]
    names: dict[str, str] = {}
    for folder in folders:
        for name, kind in BUSY:
            try:
                text = (folder / name).read_text(encoding="utf-8", errors="surrogateescape")
            except OSError:
                continue
            names = {**names, **{line.strip().removeprefix("refs/heads/"): kind for line in text.splitlines()}}
    return names


def local_refs(main: Path) -> dict[str, dict[str, str]]:
    raw = git(main, "for-each-ref", "--format=%(refname)%00%(objectname)%00%(upstream)", "refs/heads")
    # A name that is not proper text cannot be shown or passed on, so it is left alone.
    rows = [line.split("\0") for line in (raw or "").split("\n") if line.count("\0") == 2 and not re.search("[\ud800-\udfff]", line)]
    return {row[0].removeprefix("refs/heads/"): {"sha": row[1], "upstream": row[2]} for row in rows}


def snapshot(root: Path, trees: list[dict], target: str, tasks: dict, only: str | None = None) -> dict[str, Any]:
    """Everything about the project that the checks share. With only, whether just that branch is on GitHub."""
    main = Path(trees[0]["worktree"])
    home = next((Path(t["worktree"]) for t in trees if t.get("branch") == f"refs/heads/{target}" and Path(t["worktree"]).is_dir()), main)
    common = git(main, "rev-parse", "--git-common-dir")
    refs, remote = local_refs(main), rev(main, f"refs/remotes/origin/{target}")
    shared = (main / common.rstrip("\n")).resolve() if common else None
    tips = git(main, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/remotes")
    if only is not None:
        on_github = frozenset({only} if only in refs and ancestor(main, refs[only]["sha"], remote) else ())
    else:
        found = git(main, "for-each-ref", f"--merged={remote}", "--format=%(refname)", "refs/heads") if remote else None
        on_github = frozenset(line.removeprefix("refs/heads/") for line in (found or "").split("\n") if line)
    return {
        "main": main, "home": home, "home_branch": (git(home, "branch", "--show-current") or "").strip(), "home_head": rev(home, "HEAD"),
        "common": shared, "trees": trees, "target": target, "remote": remote, "tasks": tasks, "refs": refs, "on_github": on_github,
        "tips": dict(line.split(" ", 1)[::-1] for line in (tips or "").split("\n") if " " in line),
        "open": frozenset(t["branch"].removeprefix("refs/heads/") for t in trees if t.get("branch")),
        "busy": busy_branches(shared) if shared else {},
        "protected": MAIN_NAMES | {target} | {task.get("target") for task in tasks.values()},
        "alike": Counter(map(fold, refs)),
    }


def history(snap: dict, branch: str) -> list[str] | None:
    """The branch's own history file, oldest first, or None if it is not a file here."""
    log = snap["common"] and snap["common"] / "logs/refs/heads" / branch
    try:
        return log.read_text(encoding="utf-8", errors="replace").split("\n") if log else []
    except OSError:  # Newer projects can keep these somewhere only Git knows.
        return None


def worked(snap: dict, branch: str) -> bool:
    """The branch had commits of its own. A new, empty branch did not."""
    lines = history(snap, branch)
    if lines is None:
        entries = (git(snap["main"], "reflog", "show", "--format=%gs", f"refs/heads/{branch}", "--") or "").split("\n")
    else:
        entries = [line.partition("\t")[2] for line in lines]
    return any(entry.startswith("commit") for entry in entries)


def made_at(snap: dict, branch: str) -> int | None:
    """When the branch was made, as Git wrote it down, or None if that is unknown."""
    lines = history(snap, branch)
    if lines is None:
        found = (git(snap["main"], "reflog", "show", "--date=unix", "--format=%gd", f"refs/heads/{branch}", "--") or "").split()
        times = re.findall(r"@\{(\d+)\}$", found[-1]) if found else []
    else:
        # "old new Name <email> seconds zone<tab>what happened", oldest first.
        first = next((line.partition("\t")[0] for line in lines if "\t" in line), "")
        times = re.findall(r"> (\d+) [+-]\d{4}$", first)
    return int(times[0]) if times else None


def age_reason(snap: dict, branch: str) -> str:
    """A branch with no commits may be about to be used, unless it is old."""
    if worked(snap, branch):
        return ""
    made = made_at(snap, branch)
    if made is None:
        return NO_AGE
    return NEW if time.time() - made < NEW_SECONDS else ""


def branch_refused(snap: dict, branch: str) -> str:
    """Why a plain `git branch -d` would say no. It compares with the upstream branch, or else HEAD."""
    ref = snap["refs"].get(branch)
    if not ref:
        return UNCHECKED
    main = snap["main"]
    if ref["upstream"] == f"refs/remotes/origin/{snap['target']}" and branch in snap["on_github"]:
        return ""  # The usual case, already known.
    upstream = snap["tips"].get(ref["upstream"]) or rev(main, ref["upstream"]) if ref["upstream"] else ""
    if ancestor(main, ref["sha"], upstream or snap["home_head"]):
        return ""
    target = snap["target"]
    if upstream:
        name = ref["upstream"].removeprefix("refs/heads/").removeprefix("refs/remotes/")
        if name == target:
            return f"Update {target} on your Mac first"
        return f'It is set to follow "{clean(name)}", which doesn\'t have all its work'
    if snap["home_branch"] == target:
        return f"Update {target} on your Mac first"
    return f"Git can't check it because no folder is on {target}. Open {target} in a folder first"


def chat_reason(chats: list[dict]) -> str:
    """A chat not known to be archived counts as open. The newest one is named."""
    chat = next((c for c in reversed(chats) if c["archived"] is False), None)
    sure = chat is not None
    chat = chat or next((c for c in reversed(chats) if c["archived"] is None), None)
    if chat is None:
        return ""
    if chat.get("found"):
        name = f'The chat "{clean(chat["title"])}"' if chat["title"] else f"A {APPS.get(chat['app'], '')} chat"
        return f"{name} {'is' if sure else 'may be'} open in its folder"
    name = f'Its chat "{clean(chat["title"])}"' if chat["title"] else f"Its {APPS.get(chat['app'], '')} chat"
    return f"{name} is open" if sure else f"{name} may be open"


def preview_running(snap: dict, branch: str, folder: str | None) -> bool:
    """Whether a preview started by Traffic Control is running here. Unclear counts as running."""
    if snap["common"] is None:
        return True
    states = snap["common"] / "traffic-control-previews"
    for path in sorted(states.glob("*.json")) if states.is_dir() else ():
        task = snap["tasks"].get(path.stem) or {}
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            pid, where = int(state["pid"]), state.get("folder")
            ours = state.get("branch") == branch or bool(folder and where and inside(where, folder))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            if task.get("branch") == branch:
                return True
            continue
        if ours and same_process(pid, state.get("identity")):
            return True
    return False


def same_process(pid: int, identity: Any) -> bool:
    """Whether the saved process is still running. Unclear counts as running."""
    if pid < 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError):
        return True
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart=", "-o", "stat="], capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return True
    parts = result.stdout.split()
    return len(parts) < 6 or (not parts[-1].startswith("Z") and " ".join(parts[:-1]) == identity)


def scan_folder(snap: dict, folder: Path) -> str:
    """What Git itself would lose or refuse: submodules, hidden edits and ignored files."""
    index = git(folder, "ls-files", "-s", "-v", "-z")
    own = git_dir(folder)
    if index is None or own is None:
        return "I couldn't check its folder for private files"
    rows = [(row.split("\t", 1)[0].split(" "), row.split("\t", 1)[1]) for row in index.split("\0") if "\t" in row]
    if (own / "modules").exists() or any(len(head) > 1 and head[1] == "160000" for head, _ in rows):
        return "Its folder has a project inside the project (a submodule)"
    # Git leaves these out of its list of changes, so an edit to one would be lost unseen.
    if any((head[0].islower() or head[0] == "S") and os.path.lexists(folder / name) for head, name in rows):
        return "Its folder has files Git was told to ignore changes to"
    return private_reason(private_files(git, folder, snap["main"]))


def scanned(snap: dict, folder: Path, head: str, fresh: bool) -> str:
    key, now = (str(folder), head), time.monotonic()
    kept = _SCANS.get(key)
    if not fresh and kept and now - kept[0] < SCAN_SECONDS:
        return kept[1]
    reason = scan_folder(snap, folder)
    if len(_SCANS) > COUNTS_KEPT:
        _SCANS.clear()
    _SCANS[key] = (now, reason)
    return reason


def look_again() -> None:
    """Forget earlier looks at folders and trial merges, before someone decides what to delete."""
    _SCANS.clear()
    _EMPTY.clear()


def folder_reason(snap: dict, branch: str, folder: Path, fresh: bool) -> str:
    tree = next((t for t in snap["trees"] if t["worktree"] == str(folder)), None)
    if tree is None or not folder.is_dir():
        return MISSING
    if folder == snap["main"]:
        return "Its folder is the main project folder"
    if tree.get("branch") != f"refs/heads/{branch}":
        return "Its folder is on a different branch now"
    if "locked" in tree:
        return "Its folder is locked"
    if any(t is not tree and inside(t["worktree"], str(folder)) for t in snap["trees"]):
        return "Another branch's folder is inside its folder"
    own = git_dir(folder)
    if own is None:
        return UNCHECKED
    operation = next((name for file, name in OPERATIONS if os.path.lexists(own / file)), "")
    if operation:
        return f"A {operation} is in progress in its folder"
    if os.path.lexists(own / "index.lock"):
        return "Git is busy in its folder"
    return scanned(snap, folder, tree.get("HEAD", ""), fresh)


def hold_reason(snap: dict, branch: str, folder: str | None, chats: list[dict], fresh: bool = False, copy: bool = False) -> str:
    """Why a finished branch should not be deleted now, or "" if nothing stands in the way.

    A copy is a branch whose work is in main under other commits, so `git branch -d` is expected to refuse it.
    """
    try:
        if branch in snap["protected"]:
            return "Other work is added to this branch" if branch not in MAIN_NAMES else "It is a main branch"
        if branch in snap["busy"]:
            return f"A {snap['busy'][branch]} is in progress"
        if snap["alike"][fold(branch)] > 1:
            other = next(name for name in snap["refs"] if name != branch and fold(name) == fold(branch))
            return f'Another branch has almost the same name ("{clean(other)}")'
        return (
            chat_reason(chats)
            or ("A preview of it is running" if preview_running(snap, branch, folder) else "")
            or (folder_reason(snap, branch, Path(folder), fresh) if folder else "")
            or ("" if copy else age_reason(snap, branch) or branch_refused(snap, branch))
        )
    except (OSError, ValueError):
        return UNCHECKED


def ahead_behind(root: Path, base: str, tip: str) -> tuple[int | None, int | None]:
    key = (base, tip)
    if key not in _COUNTS:
        counts = (git(root, "rev-list", "--left-right", "--count", f"{base}...{tip}") or "").split()
        if len(counts) != 2:
            return None, None
        if len(_COUNTS) > COUNTS_KEPT:
            _COUNTS.clear()
        _COUNTS[key] = (int(counts[1]), int(counts[0]))
    return _COUNTS[key]


def branch_names(branches: list[str], tasks: dict, taken: set[str]) -> dict[str, str]:
    """Names for branches with no folder: the task's title unless something else has that name."""
    titles = {task["branch"]: clean(task.get("title") or "") for task in tasks.values()}
    wanted = {branch: titles.get(branch) or clean(branch) for branch in branches}
    used = [*taken, *wanted.values()]
    return {b: name if used.count(name) == 1 else clean(f"{titles.get(b) or b} ({b})") for b, name in wanted.items()}


def is_copy(snap: dict, sha: str, fresh: bool = False) -> bool:
    """Merging sha into GitHub's target would change no files. Commits never change, so the answer is kept."""
    key = (snap["remote"], sha)
    if fresh or key not in _EMPTY:
        if len(_EMPTY) > COUNTS_KEPT:
            _EMPTY.clear()
        _EMPTY[key] = adds_nothing(snap["main"], snap["remote"], sha)
    return _EMPTY[key]


def plane_done(snap: dict, plane: dict) -> bool:
    """A folder's branch is finished: GitHub has all its commits and nothing waits in the folder."""
    if plane["safe"]:
        return True
    branch = plane["branch"]
    return (
        branch in snap["on_github"] and branch != snap["target"] and not plane["missing"] and not plane["unsaved"]
        and plane["folder"] != str(snap["main"])
    )


def plane_maybe_copy(snap: dict, plane: dict) -> bool:
    """Worth a trial merge: a folder's branch GitHub does not have, with nothing waiting in the folder."""
    branch = plane["branch"]
    return (
        branch in snap["refs"] and branch not in snap["on_github"] and branch not in snap["protected"]
        and not plane["missing"] and not plane["unsaved"] and plane["folder"] != str(snap["main"])
    )


def copies(snap: dict, pool: ThreadPoolExecutor, maybe: list[dict], fresh: bool) -> list[dict]:
    """Those whose own commits would change nothing in GitHub's target, with how many there are."""
    remote = snap["remote"]
    if not remote:
        return []
    shas = [snap["refs"][entry["branch"]]["sha"] for entry in maybe]
    counts = list(pool.map(lambda sha: ahead_behind(snap["main"], remote, sha)[0], shas))
    tried = list(pool.map(lambda pair: bool(pair[1]) and is_copy(snap, pair[0], fresh), zip(shas, counts)))
    return [{**entry, "sha": sha, "ahead": ahead} for entry, sha, ahead, ok in zip(maybe, shas, counts, tried) if ok]


def listed(name: str, branch: str, folder: str | None, chats: list[dict]) -> dict:
    return {"name": name, "branch": branch, "folder": folder, "chats": chats}


def plain(entry: dict) -> dict:
    """A held copy looks like any other held branch."""
    return {key: value for key, value in entry.items() if key not in ("sha", "ahead")}


def survey(
    root: Path, tasks: dict, trees: list[dict], target: str, base: str, planes: list[dict], chats: dict[str, list[dict]], fresh: bool = False,
) -> dict[str, Any]:
    """The map's "clean" and "loose" lists. "check" holds copies: in main under other commits, so -d refuses them."""
    snap = snapshot(root, trees, target, tasks)
    main = snap["main"]
    spare = [b for b in snap["refs"] if b not in snap["open"] and b != target]
    finished = [b for b in spare if b in snap["on_github"]]
    unshipped = [b for b in spare if b not in snap["on_github"] and b not in snap["protected"]]
    names = branch_names([*finished, *unshipped], tasks, {p["name"] for p in planes})
    found = [
        *(listed(p["name"], p["branch"], p["folder"], p["chats"]) for p in planes if plane_done(snap, p)),
        *(listed(names[b], b, None, chats.get(b, [])) for b in finished),
    ]
    maybe = [
        *(listed(p["name"], p["branch"], p["folder"], p["chats"]) for p in planes if plane_maybe_copy(snap, p)),
        *(listed(names[b], b, None, chats.get(b, [])) for b in unshipped),
    ]
    with ThreadPoolExecutor(WORKERS) as pool:
        copied = copies(snap, pool, maybe, fresh)
        reasons = list(pool.map(lambda i: hold_reason(snap, i["branch"], i["folder"], i["chats"], fresh), found))
        held_copies = list(pool.map(lambda i: hold_reason(snap, i["branch"], i["folder"], i["chats"], fresh, copy=True), copied))
        base_sha = rev(main, base)
        loose = sorted(set(spare) - set(finished) - {i["branch"] for i in copied})
        counts = list(pool.map(lambda b: ahead_behind(main, base_sha, snap["refs"][b]["sha"]), loose))
    order = lambda i: (i["name"], i["branch"])  # noqa: E731
    items = sorted(({**entry, "reason": reason} for entry, reason in zip(found, reasons)), key=order)
    checked = sorted(({**entry, "reason": reason} for entry, reason in zip(copied, held_copies)), key=order)
    return {
        "clean": {
            "ready": [i for i in items if not i["reason"]],
            "held": sorted([*(i for i in items if i["reason"]), *(plain(i) for i in checked if i["reason"])], key=order),
            "check": [i for i in checked if not i["reason"]],
        },
        "loose": [{"branch": b, "ahead": ahead, "behind": behind, "chats": chats.get(b, [])} for b, (ahead, behind) in zip(loose, counts)],
    }


def unescape(path: str) -> str:
    """Undo lsof's way of writing unusual characters."""
    raw = re.sub(
        rb"\\x([0-9a-fA-F]{2})|\\\\", lambda m: bytes([int(m[1], 16)]) if m[1] else b"\\", path.encode("utf-8", "surrogateescape"),
    )
    return raw.decode("utf-8", "surrogateescape")


def working_folders() -> list[tuple[int, str, str]] | None:
    """(process, its name, the folder it runs in) for every process. None if that cannot be checked."""
    try:
        result = subprocess.run(
            ["lsof", "-w", "-a", "-d", "cwd", "-Fpcn"], capture_output=True, text=True, encoding="utf-8",
            errors="surrogateescape", timeout=30, check=False, env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    pid, name, found = 0, "", []
    for line in result.stdout.split("\n"):
        kind, value = line[:1], line[1:]
        if kind == "p" and value.isdigit():
            pid, name = int(value), ""
        elif kind == "c":
            name = value
        elif kind == "n":
            found.append((pid, clean(name), unescape(value)))
    # This command is always running somewhere, so an answer without it is no answer.
    return found if any(pid == os.getpid() for pid, _, _ in found) else None

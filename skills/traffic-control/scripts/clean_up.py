"""Delete finished branches and their folders: look first, then delete exactly what was shown.

Git itself does the deleting, and only in ways it refuses when work could be lost.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import chat_links
import clean_check
import clean_trash
import dashboard
from clean_files import nested_project, nested_reason

REMOVE_SECONDS = 900
FETCH_SECONDS = 120
REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE")
NO_LSOF = "I couldn't check whether a program is using these folders."
NO_CHAT_LIST = "I couldn't read Codex's chat list, so a Codex chat may be open in these folders."
CHATS_STAY = "Chats stay, but a chat can't keep working in a folder that was deleted."
NOT_COMMITTED = "It has changes that are not committed"
MOVED = "It changed while I was checking"


class Stop(Exception):
    """One branch could not be deleted."""

    def __init__(self, reason: str, folder_deleted: bool = False) -> None:
        super().__init__(reason)
        self.folder_deleted = folder_deleted


def fetch(tools: Any, root: Path, target: str) -> None:
    """Get GitHub's newest copy, and make sure that is what the checks will use."""
    if not tools.git_ok(root, "remote", "get-url", "origin"):
        raise tools.TrafficError("This project has no origin (GitHub) to check against, so I did not delete anything.")
    quiet = {"GIT_TERMINAL_PROMPT": "0"}
    if tools.git(root, "fetch", "origin", check=False, timeout=FETCH_SECONDS, env=quiet).returncode:
        raise tools.TrafficError("I could not get the newest work from GitHub. Nothing was deleted. Check the network and try again.")
    heads = tools.remote_heads(root)
    if heads is None or not heads.get(target) or heads[target] != clean_check.rev(root, f"refs/remotes/origin/{target}"):
        raise tools.TrafficError(f"I could not confirm what is on GitHub's {target} right now. Nothing was deleted. Try again.")


def branch_tasks(data: dict, branch: str) -> dict[str, dict]:
    return {key: task for key, task in data["tasks"].items() if task["branch"] == branch}


def resolve(tools: Any, data: dict, snap: dict, names: list[str], found: dict) -> list[str]:
    """Branches for what the user named. Anything unclear is refused."""
    shown = [(i["name"], i["branch"]) for kind in ("ready", "held") for i in found["clean"][kind]]
    shown += [(p["name"], p["branch"]) for p in found["planes"] if p["branch"] in snap["refs"]]
    branches = []
    for name in names:
        local = name in snap["refs"]
        labels = {branch for label, branch in shown if label == name}
        try:
            task = tools.get_task(data, name)[1]
        except tools.TrafficError:
            same_title = [t for t in data["tasks"].values() if t["title"].casefold() == name.casefold()]
            if same_title and not local and not labels:
                raise
            task = None
        matches = {*([task["branch"]] if task else []), *([name] if local else []), *labels}
        if not matches:
            raise tools.TrafficError(f"I could not find a task or branch called '{name}'. Run clean to see what is finished.")
        if len(matches) > 1:
            raise tools.TrafficError(f"More than one branch matches '{name}': {', '.join(sorted(matches))}. Use a task ID or full branch name.")
        branch = matches.pop()
        if branch not in snap["refs"]:
            raise tools.TrafficError(f"The branch '{branch}' for '{name}' does not exist any more.")
        branches.append(branch)
    return list(dict.fromkeys(branches))


def unfinished_reason(snap: dict, branch: str, plane: dict | None) -> str:
    target = snap["target"]
    if branch in snap["protected"]:
        return "It is the main branch" if branch == target else "It is a main branch, or other work is added to it"
    if branch in snap["busy"]:
        return f"A {snap['busy'][branch]} is in progress"
    if plane and plane["missing"]:
        return clean_check.MISSING
    if plane and plane["folder"] == str(snap["main"]):
        return "Its folder is the main project folder"
    if plane and plane["unsaved"]:
        return NOT_COMMITTED
    if plane and plane["already_in_main"]:
        return f"GitHub's {target} has the same changes as a separate copy, but not its commits, so I can't be sure nothing is lost"
    if plane and plane.get("nothing_to_add") and branch not in snap["on_github"]:
        return f"Merging it would not change {target}, but GitHub's {target} doesn't have all its commits, so I can't be sure nothing is lost"
    if branch not in snap["on_github"]:
        return f"It isn't finished: GitHub's {target} doesn't have all its commits"
    return "It has no commits of its own that I can see, so I can't tell whether it is finished"


def local_reason(root: Path, folder: str | None, processes: list | None) -> str:
    """Checks made only when someone asks, because they look at running programs and unsaved files."""
    if folder is None:
        return ""
    try:
        here = [os.getcwd()]
    except OSError:
        here = []
    if any(clean_check.inside(path, folder) for path in (*here, str(root))):
        return "You are in its folder now. Ask from a different folder"
    used = next((name or "A program" for _, name, where in processes or [] if where.startswith("/") and clean_check.inside(where, folder)), "")
    if used:
        return f'A program ("{used}") is using its folder'
    status = clean_check.git(Path(folder), "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=none")
    if status is None:
        return clean_check.UNCHECKED
    return NOT_COMMITTED if status else nested_reason(nested_project(Path(folder)))


def local_look(root: Path, main: Path, folder: str | None, processes: list | None) -> tuple[str, list[str]]:
    """(why not, or "", and the folders that would go to the Trash)."""
    reason = local_reason(root, folder, processes)
    return (reason, []) if reason or folder is None else clean_trash.folders(clean_check.git, Path(folder), main)


def look(tools: Any, data: dict, root: Path, names: list[str]) -> dict[str, Any]:
    """What can be deleted now, what cannot and why, and the ID of exactly that."""
    clean_check.look_again()
    trees = tools.worktrees(root)
    _, target = tools.choose_base(root, None)
    known = tools.branch_chats(root, data, trees)
    chats = known.shown
    found = dashboard.collect(root, data["tasks"], trees, target, None, chats)
    snap = clean_check.snapshot(root, trees, target, data["tasks"])
    processes = clean_check.working_folders()
    planes = {p["branch"]: p for p in found["planes"]}
    items = {i["branch"]: i for kind in ("ready", "held") for i in found["clean"][kind]}
    done = [p for p in found["planes"] if p["branch"] in snap["on_github"] and p["branch"] not in snap["protected"] and clean_check.worked(snap, p["branch"])]
    gone = [p["branch"] for p in done if p["missing"]]
    wanted = resolve(tools, data, snap, names, found) if names else [*items, *gone]
    with ThreadPoolExecutor(clean_check.WORKERS) as pool:
        # Looking through whole folders is slow, so only where nothing else stands in the way.
        folders = {b: None if items.get(b, {"reason": "x"})["reason"] else items[b]["folder"] for b in wanted}
        local = dict(zip(wanted, pool.map(lambda b: local_look(root, snap["main"], folders[b], processes), wanted)))
    ready, held = [], []
    for branch in wanted:
        plane = planes.get(branch)
        item = items.get(branch) or {
            "name": plane["name"] if plane else branch, "branch": branch, "folder": plane["folder"] if plane else None,
            "chats": chats.get(branch, []), "reason": unfinished_reason(snap, branch, plane),
        }
        reason, trash = (item["reason"], []) if item["reason"] else local[branch]
        ref = snap["refs"].get(branch)
        notes = [task["handoff"] for task in branch_tasks(data, branch).values() if task.get("handoff")]
        view = {**item, "reason": reason or ("" if ref else clean_check.UNCHECKED), "sha": ref["sha"] if ref else "", "handoff": "\n".join(notes), "trash": trash}
        (held if view["reason"] else ready).append(view)
    problems = [*([NO_LSOF] if processes is None else []), *([NO_CHAT_LIST] if known.unread else [])]
    warnings = problems if any(i["folder"] for i in ready) else []
    return {
        "target": target, "ready": ready, "held": held, "warnings": warnings,
        "left_out": 0 if names else sum(1 for p in done if p["unsaved"] and p["folder"] != str(snap["main"])),
        "plan": plan_id(ready, known.linked, snap["remote"], target, warnings) if ready and snap["remote"] else None,
    }


def plan_id(ready: list[dict], links: dict[str, list[dict]], remote: str, target: str, warnings: list[str]) -> str:
    """Changes whenever anything the user agreed to changes."""
    rows = sorted([i["branch"], i["sha"], i["folder"], links.get(i["branch"], []), i["handoff"], i["trash"]] for i in ready)
    exact = json.dumps([target, remote, rows, warnings], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(exact.encode("ascii")).hexdigest()[:16]


def recheck(tools: Any, data: dict, root: Path, target: str, item: dict) -> dict[str, Any]:
    """Look once more, right before deleting. Returns the fresh state."""
    trees, branch, folder = tools.worktrees(root), item["branch"], item["folder"]
    snap = clean_check.snapshot(root, trees, target, data["tasks"], only=branch)
    ref = snap["refs"].get(branch)
    now_at = [t["worktree"] for t in trees if t.get("branch") == f"refs/heads/{branch}"]
    if not ref or ref["sha"] != item["sha"] or now_at != ([folder] if folder else []):
        raise Stop(MOVED)
    if branch not in snap["on_github"] or not clean_check.worked(snap, branch):
        raise Stop(f"GitHub's {target} no longer has all its commits")
    chats = tools.branch_chats(root, data, trees)
    if chats.unread and folder and not item.get("unread"):
        raise Stop(NO_CHAT_LIST.rstrip("."))
    processes = clean_check.working_folders() if folder else []
    if processes is None and not item["unchecked"]:
        raise Stop(NO_LSOF.rstrip("."))
    reason, trash = local_look(root, snap["main"], folder, processes)
    reason = reason or clean_check.hold_reason(snap, branch, folder, chats.shown.get(branch, []), fresh=True)
    if reason:
        raise Stop(reason)
    if trash != item["trash"]:
        raise Stop(MOVED)
    return snap


def attempt(tools: Any, home: Path, *args: str) -> str:
    """Run one deleting Git command. Returns what went wrong, or an empty string."""
    try:
        result = tools.git(home, *args, check=False, timeout=REMOVE_SECONDS)
    except tools.TrafficError as exc:
        return str(exc)
    return (result.stderr.strip() or result.stdout.strip() or "Git gave no reason") if result.returncode else ""


def to_trash(tools: Any, data: dict, root: Path, target: str, item: dict, trashed: list[dict]) -> None:
    """Move what the user agreed to, then look at everything again as if nothing had been checked."""
    try:
        clean_trash.move(Path(item["folder"]), item["trash"], trashed)
    except clean_trash.TrashError as exc:
        raise Stop(str(exc)) from exc
    recheck(tools, data, root, target, {**item, "trash": []})


def delete(tools: Any, data: dict, root: Path, target: str, item: dict, trashed: list[dict]) -> None:
    """trashed collects what went to the Trash, so it can be reported whatever happens next."""
    snap = recheck(tools, data, root, target, item)
    home, folder = snap["home"], item["folder"]
    if item["trash"]:
        to_trash(tools, data, root, target, item, trashed)
    if folder:
        # The checks above take a moment, and Git deletes ignored files without asking.
        reason, back = clean_trash.folders(clean_check.git, Path(folder), snap["main"])
        if reason or back:  # One was made again.
            raise Stop(reason or MOVED)
        # Whatever the project's settings, Git must count new files when it decides whether to refuse.
        careful = ("-c", "status.showUntrackedFiles=all", "-c", "core.fsmonitor=false")
        problem = attempt(tools, home, *careful, "worktree", "remove", "--", folder)
        if problem:
            gone = not os.path.lexists(folder)
            listed = any(t["worktree"] == folder for t in tools.worktrees(home))
            part = "" if gone or listed else ". Some of its folder may already be deleted, but its commits are safe"
            raise Stop(f"Git said: {problem}{part}", folder_deleted=gone)
    problem = attempt(tools, home, "branch", "-d", "--", item["branch"])
    if problem:
        raise Stop(f"Git said: {problem}", folder_deleted=bool(folder))


def forget(data: dict, branch: str) -> dict:
    """The task list without this branch."""
    chats = data.get("chats")
    tasks = {key: task for key, task in data["tasks"].items() if task["branch"] != branch}
    kept = {"chats": {b: found for b, found in chats.items() if b != branch}} if isinstance(chats, dict) else {}
    return {**data, "tasks": tasks, **kept}


def public(item: dict) -> dict:
    return {key: value for key, value in item.items() if key not in ("unchecked", "unread")}


def apply(tools: Any, data: dict, root: Path, common: Path, plan: str, names: list[str]) -> dict[str, Any]:
    now = look(tools, data, root, names)
    if now["plan"] != plan or now["held"]:
        blocked = "".join(f' "{item["name"]}": {item["reason"]}.' for item in now["held"])
        raise tools.TrafficError(f"Things changed since that list was made, so nothing was deleted.{blocked} Run clean again and show the new list.")
    agreed = {"unchecked": NO_LSOF in now["warnings"], "unread": NO_CHAT_LIST in now["warnings"]}
    deleted: list[dict] = []
    for at, item in enumerate(now["ready"]):
        stopped = saved = None
        trashed: list[dict] = []
        try:
            delete(tools, data, root, now["target"], {**item, **agreed}, trashed)
        except Stop as exc:
            stopped = exc
        except (tools.TrafficError, OSError, ValueError) as exc:
            stopped = Stop(str(exc), folder_deleted=bool(item["folder"]) and not os.path.lexists(item["folder"]))
        if stopped is None:
            deleted = [*deleted, {**public(item), "trashed": trashed}]
            data = forget(data, item["branch"])
            try:
                tools.save_registry(common, data)
            except OSError as exc:
                saved = exc
        if stopped or saved:
            left = [public(i) for i in now["ready"][at + 1:]]
            raise failure(tools, item, stopped, saved, deleted, left, trashed)
    return {"action": "cleaned", "deleted": deleted, "left": [], "failed": None}


def failure(tools: Any, item: dict, stopped: Stop | None, saved: OSError | None, deleted: list[dict], left: list[dict], trashed: list[dict]) -> Exception:
    if stopped is None:
        text = f'I deleted "{item["name"]}" but could not update the task list ({saved}), so I stopped.'
        failed = {"branch": item["branch"], "reason": str(saved), "folder_deleted": bool(item["folder"]), "branch_deleted": True, "trashed": trashed}
    else:
        state = "Its folder is gone, but its branch is still there." if stopped.folder_deleted else "Its branch is still there."
        if item["folder"] and os.path.lexists(item["folder"]):
            state = "Its branch and folder are still there."
        text = f'I stopped at "{item["name"]}": {stopped}. {state}'
        failed = {"branch": item["branch"], "reason": str(stopped), "folder_deleted": stopped.folder_deleted, "branch_deleted": False, "trashed": trashed}
    if stopped is not None:
        text = "\n".join([text, *clean_trash.failure_lines(trashed)])
    parts = [text, *deleted_lines(deleted)] if deleted else [text, "No branch was deleted."]
    if left:
        parts.append("Left alone: " + ", ".join(i["name"] for i in left))
    error = tools.TrafficError("\n".join(parts))
    error.details = {"deleted": deleted, "left": left, "failed": failed}
    return error


def run(tools: Any, args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    """tools is the main script, which this one cannot import without loading it twice."""
    set_elsewhere = [name for name in REDIRECTS if os.environ.get(name)]
    if set_elsewhere:
        raise tools.TrafficError(f"Git is being pointed somewhere else ({', '.join(set_elsewhere)}), so I did not delete anything.")
    if args.apply and not (args.branches and args.plan):
        raise tools.TrafficError("To delete, name each branch and give the plan ID from the list: clean --apply --plan ID -- BRANCH.")
    if args.plan and not args.apply:
        raise tools.TrafficError("A plan ID only works together with --apply.")
    _, target = tools.choose_base(root, None)
    fetch(tools, root, target)
    if args.apply:
        # A preview must not start in a folder on its way out. Same order as the map, so neither can block the other.
        with nullcontext() if os.name == "nt" else tools.preview_lock(common), tools.locked_registry(common) as data:
            return apply(tools, data, root, common, args.plan, args.branches)
    with tools.locked_registry(common) as data:
        return {"action": "clean_preview", **look(tools, data, root, args.branches)}


def chat_words(item: dict) -> str:
    if not item["chats"]:
        return "no chat linked, so I can't tell whether one is open"
    return ", ".join(
        f'"{chat["title"]}" ({chat_links.APPS.get(chat["app"], "chat")}{chat_notes(chat)})' if chat["title"]
        else f'{chat_links.APPS.get(chat["app"], "")} chat with no name{chat_notes(chat)}'
        for chat in item["chats"]
    )


def chat_notes(chat: dict) -> str:
    return f'{", in this folder" if chat.get("found") else ""}{", archived" if chat["archived"] else ""}'


def deleted_lines(deleted: list[dict]) -> list[str]:
    lines = []
    for item in deleted:
        lines.append(f'Deleted "{item["name"]}": branch {item["branch"]} (was {item["sha"]})' + (f", folder {item['folder']}" if item["folder"] else ""))
        lines.append(f"  To bring the branch back: git branch -- {shlex.quote(item['branch'])} {item['sha']}")
        lines += clean_trash.result_lines(item.get("trashed") or [])
        if item["handoff"]:
            lines.append(f"  Its handoff note was: {item['handoff']}")
    return lines


def render(result: dict[str, Any]) -> str:
    if result["action"] == "cleaned":
        return "\n".join([*deleted_lines(result["deleted"]), "Nothing on GitHub and no chats were changed."])
    lines = ["Ready to delete (nothing has been deleted yet):" if result["ready"] else "Nothing is ready to delete."]
    for item in result["ready"]:
        lines += [f'- {item["name"]}', f"  Branch: {item['branch']} ({item['sha'][:10]})"]
        lines += [f"  Folder: {item['folder'] or 'none'}", f"  Chat: {chat_words(item)}"]
        lines += clean_trash.preview_lines(item["trash"])
        lines += [f"  Handoff note: {item['handoff']}"] if item["handoff"] else []
    lines += [CHATS_STAY] if any(item["folder"] for item in result["ready"]) else []
    if result["held"]:
        lines += ["Not deleting:", *(f'- {item["name"]}: {item["reason"]}' for item in result["held"])]
    lines += result["warnings"]
    if result["left_out"]:
        many = result["left_out"] > 1
        said = f"{result['left_out']} more finished branches were left out because they have" if many else "1 more finished branch was left out because it has"
        lines.append(f"{said} changes that are not committed.")
    if result["plan"]:
        lines.append(f"Plan ID: {result['plan']}")
    return "\n".join(lines)

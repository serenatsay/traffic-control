#!/usr/bin/env python3
"""Small, local Git helper for the Traffic Control agent skill."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, NamedTuple
from urllib.error import URLError
from urllib.request import urlopen


class TrafficError(Exception):
    details: dict[str, Any] = {}  # More for --json, when part of the work was done.


def git(path: Path, *args: str, check: bool = True, timeout: int = 60, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "LC_ALL": "C", **(env or {})},
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TrafficError(f"Git could not finish: {exc}") from exc
    if check and result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown Git error"
        raise TrafficError(detail)
    return result


def git_ok(path: Path, *args: str) -> bool:
    return git(path, *args, check=False).returncode == 0


def repo_root(path: Path) -> Path:
    result = git(path, "rev-parse", "--show-toplevel", check=False)
    if result.returncode:
        raise TrafficError("Open this from a folder inside a Git project.")
    return Path(result.stdout.strip()).resolve()


def common_git_dir(path: Path) -> Path:
    result = git(path, "rev-parse", "--git-common-dir").stdout.strip()
    return (path / result).resolve()


def worktrees(path: Path) -> list[dict[str, str]]:
    raw = git(path, "worktree", "list", "--porcelain").stdout
    entries: list[dict[str, str]] = []
    for block in raw.strip().split("\n\n"):
        entry: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            entry[key] = value
        if entry.get("worktree"):
            entry["worktree"] = str(Path(entry["worktree"]).resolve())
            entries.append(entry)
    return entries


@contextmanager
def locked_registry(common: Path) -> Iterator[dict[str, Any]]:
    lock_path = common / "traffic-control.lock"
    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            registry_path = common / "traffic-control.json"
            if registry_path.exists():
                try:
                    data = json.loads(registry_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise TrafficError("Traffic Control's task list cannot be read; leave it untouched and inspect it.") from exc
                if data.get("version") != 1 or not isinstance(data.get("tasks"), dict):
                    raise TrafficError("Traffic Control's task list has an unsupported format.")
            else:
                data = {"version": 1, "tasks": {}}
            yield data
        finally:
            if os.name == "nt":
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def save_registry(common: Path, data: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=common, prefix="traffic-control-", delete=False) as out:
        temp_path = Path(out.name)
        json.dump(data, out, indent=2, ensure_ascii=False, sort_keys=True)
        out.write("\n")
    os.replace(temp_path, common / "traffic-control.json")


def use_scripts() -> None:
    """Make the other scripts importable, however this one was started."""
    scripts = str(Path(__file__).resolve().parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def link_current_chat(data: dict[str, Any], root: Path, task: dict[str, Any], agent: str | None) -> bool:
    """Link the chat running this command, only if it is working in the task's own folder."""
    use_scripts()
    import chat_links

    chat = chat_links.current_chat(os.environ, agent)
    if chat is None or root != Path(task["folder"]).resolve() or task["branch"] == task["target"]:
        return False
    if git(root, "branch", "--show-current").stdout.strip() != task["branch"]:
        return False
    linked = chat_links.with_link(data, task["branch"], chat)
    changed = linked["chats"] != data.get("chats")
    data["chats"] = linked["chats"]  # The caller saves this registry.
    return changed


def slugify(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")
    if not slug:
        raise TrafficError("Give this task a short name using letters or numbers.")
    return slug[:50].rstrip("-")


def newest_base(path: Path, base: str, target: str) -> str:
    """Pick whichever of local and origin's copy of the main branch has all the work."""
    local = f"refs/heads/{target}"
    remote = f"refs/remotes/origin/{target}"
    if not git_ok(path, "show-ref", "--verify", remote):
        return base
    if git_ok(path, "merge-base", "--is-ancestor", local, remote):
        return remote
    if git_ok(path, "merge-base", "--is-ancestor", remote, local):
        return local
    raise TrafficError(
        f"Local '{target}' and 'origin/{target}' each have commits the other lacks. "
        f"Bring them together first, or choose one with --base {target} or --base origin/{target}."
    )


def choose_base(path: Path, requested: str | None) -> tuple[str, str]:
    if requested:
        if not git_ok(path, "rev-parse", "--verify", f"{requested}^{{commit}}"):
            raise TrafficError(f"Starting point '{requested}' does not exist.")
        base = requested
    else:
        remote_head = git(path, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False)
        choices = [remote_head.stdout.strip().removeprefix("refs/remotes/"), "origin/main", "origin/master", "main", "master"]
        # Full names: a local branch can itself be called origin/main.
        full = {name: f"refs/remotes/{name}" if name.startswith("origin/") else f"refs/heads/{name}" for name in choices if name}
        base = next((name for name in full if git_ok(path, "rev-parse", "--verify", f"{full[name]}^{{commit}}")), "")
        if not base:
            raise TrafficError("I could not find the project's main branch. Specify --base BRANCH.")
    target = base.removeprefix("origin/") if base.startswith("origin/") else base
    if not git_ok(path, "show-ref", "--verify", f"refs/heads/{target}"):
        raise TrafficError(f"The local branch '{target}' is missing. Create or select a local main branch first.")
    return base, target


def get_task(data: dict[str, Any], reference: str) -> tuple[str, dict[str, Any]]:
    tasks = data["tasks"]
    if reference in tasks:
        return reference, tasks[reference]
    matches = [(key, task) for key, task in tasks.items() if task["title"].casefold() == reference.casefold()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(key for key, _ in matches)
        raise TrafficError(f"More than one task has that name. Use one of these IDs: {names}.")
    raise TrafficError(f"I could not find a task called '{reference}'. Run status to see known tasks.")


def task_view(task_id: str, task: dict[str, Any], path: Path) -> dict[str, Any]:
    folder = Path(task["folder"])
    if folder.exists():
        changed = git(folder, "status", "--porcelain", check=False)
        changes = len(changed.stdout.splitlines()) if changed.returncode == 0 else None
    else:
        changes = None
    state = task.get("state", "open")
    if state == "merged":
        if changes:
            state = "open"
        else:
            branch_tip = git(path, "rev-parse", "--verify", f"{task['branch']}^{{commit}}", check=False)
            if branch_tip.returncode == 0:
                saved_tip = task.get("merged_branch_commit")
                if saved_tip:
                    if branch_tip.stdout.strip() != saved_tip:
                        state = "open"
                elif task.get("merged_commit"):
                    # Older registries did not save the branch tip. Compare the
                    # branch's contribution to the immutable merge checkpoint.
                    checkpoint = task["merged_commit"]
                    preview = git(path, "merge-tree", "--write-tree", checkpoint, branch_tip.stdout.strip(), check=False)
                    checkpoint_tree = git(path, "rev-parse", f"{checkpoint}^{{tree}}", check=False)
                    if preview.returncode or checkpoint_tree.returncode or not preview.stdout.splitlines() or preview.stdout.splitlines()[0].strip() != checkpoint_tree.stdout.strip():
                        state = "open"
    return {
        "id": task_id,
        "title": task["title"],
        "chat_title": task.get("chat_title", task["title"]),
        "agent": task.get("agent", "unknown"),
        "agents": task.get("agents", [task.get("agent", "unknown")]),
        "folder": task["folder"],
        "branch": task["branch"],
        "target": task["target"],
        "state": state,
        "changed_files": changes,
        "handoff": task.get("handoff", ""),
    }


def verify_task_folder(root: Path, task: dict[str, Any]) -> Path:
    folder = Path(task["folder"])
    if not folder.is_dir():
        raise TrafficError("The existing task folder is missing. Inspect it before continuing.")
    try:
        folder_common = common_git_dir(folder)
        current_branch = git(folder, "branch", "--show-current").stdout.strip()
    except TrafficError as exc:
        raise TrafficError("The task folder is no longer a usable worktree for this project. I left it untouched.") from exc
    if folder_common != common_git_dir(root):
        raise TrafficError("The task folder now belongs to a different Git project. I left it untouched.")
    if current_branch != task["branch"]:
        raise TrafficError(
            f"The task folder is on '{current_branch or 'no branch'}', not its recorded branch '{task['branch']}'. "
            "Inspect it before continuing."
        )
    return folder


def this_script() -> Any:
    """This module, for helpers that cannot import it, even when a test loaded it under another name."""
    from types import SimpleNamespace

    return sys.modules.get(__name__) or SimpleNamespace(**globals())


def with_rules(data: dict[str, Any], key: str, view: dict[str, Any], agent: str | None) -> dict[str, Any]:
    """The task's result with plain rules for the chat that works on it."""
    use_scripts()
    import integration

    title = data["tasks"][key]["title"]
    shared = sum(task["title"].casefold() == title.casefold() for task in data["tasks"].values()) > 1
    rules = integration.task_rules(view, key if shared else title, integration.role_of(data, agent))
    return {**view, "task_rules": rules}


def with_warnings(root: Path, result: dict[str, Any]) -> dict[str, Any]:
    """The start or resume result, with plain warnings when the task is not starting cleanly from main."""
    use_scripts()
    import stacking

    return {**result, "warnings": stacking.start_warnings(root, Path(result["folder"]), worktrees(root), result["target"])}


def report(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    use_scripts()
    import task_report

    with locked_registry(common) as data:
        data = json.loads(json.dumps(data))  # A copy, so the Git work below never holds up other commands.
    return task_report.build(this_script(), data, root, args.task)


def integrate(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    use_scripts()
    import integration

    return integration.run(this_script(), args, common)


def start(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    title = args.title.strip()
    if not title:
        raise TrafficError("Give this task a short name.")
    desired_id = slugify(title)
    with locked_registry(common) as data:
        tasks = data["tasks"]
        matches = [(key, task) for key, task in tasks.items() if task["title"].casefold() == title.casefold()]
        if matches and not args.parallel:
            open_matches = [(key, task) for key, task in matches if task_view(key, task, root)["state"] != "merged"]
            candidates = open_matches or matches
            if len(candidates) == 1:
                key, task = candidates[0]
                verify_task_folder(root, task)
                changed = task.get("state") == "merged"
                if changed:
                    task["state"] = "open"
                if args.agent and args.agent != task.get("agent"):
                    agents = task.setdefault("agents", [task.get("agent", "unspecified")])
                    if args.agent not in agents:
                        agents.append(args.agent)
                    task["agent"] = args.agent
                    changed = True
                if link_current_chat(data, root, task, args.agent) or changed:
                    save_registry(common, data)
                return with_rules(data, key, {"action": "reused", **task_view(key, task, root)}, args.agent)
            raise TrafficError("This feature has multiple attempts. Use resume with its task ID.")
        if args.parallel and not matches:
            raise TrafficError("There is no existing task to make a parallel attempt of. Start it normally first.")

        if args.parallel:
            number = 2
            while f"{desired_id}-alt-{number}" in tasks:
                number += 1
            task_id = f"{desired_id}-alt-{number}"
            chat_title = f"{title} (alternative {number})"
        else:
            task_id = desired_id
            chat_title = title
        if task_id in tasks:
            raise TrafficError("This task name is already in use. Choose a more specific name.")

        all_trees = worktrees(root)
        main_root = Path(all_trees[0]["worktree"])
        in_linked_tree = root != main_root
        if in_linked_tree and not args.parallel:
            claimed = next((key for key, task in tasks.items() if Path(task["folder"]).resolve() == root), None)
            if claimed:
                raise TrafficError(f"This folder already belongs to '{tasks[claimed]['title']}'. Resume that task or start a parallel attempt.")
            _, target = choose_base(root, args.base)
            branch = git(root, "branch", "--show-current").stdout.strip()
            if not branch:
                branch = f"traffic/{task_id}"
                if git_ok(root, "show-ref", "--verify", f"refs/heads/{branch}"):
                    raise TrafficError(f"Branch '{branch}' already exists. Choose a different task name.")
                git(root, "switch", "-c", branch)
            if branch == target:
                raise TrafficError("This folder is already on the project's main branch. Start a separate worktree for the feature.")
            folder = root
            action = "adopted"
        else:
            if not args.no_fetch and git_ok(root, "remote", "get-url", "origin"):
                fetch = git(root, "fetch", "origin", check=False)
                if fetch.returncode:
                    raise TrafficError("Could not update the project from origin. Check the network, or retry with --no-fetch.")
            base, target = choose_base(root, args.base)
            if not args.base:
                base = newest_base(root, base, target)
            branch = f"traffic/{task_id}"
            if git_ok(root, "show-ref", "--verify", f"refs/heads/{branch}"):
                raise TrafficError(f"Branch '{branch}' already exists. Inspect it before starting again.")
            folder = main_root.parent / f"{main_root.name}-traffic-control" / task_id
            if folder.exists():
                raise TrafficError(f"The folder '{folder}' already exists. I left it untouched.")
            folder.parent.mkdir(parents=True, exist_ok=True)
            git(root, "worktree", "add", "--no-track", "-b", branch, str(folder), base)
            action = "created"

        task = {
            "title": title,
            "chat_title": chat_title,
            "agent": args.agent or "unspecified",
            "agents": [args.agent or "unspecified"],
            "folder": str(folder),
            "branch": branch,
            "target": target,
            "state": "open",
            "handoff": "",
        }
        tasks[task_id] = task
        link_current_chat(data, root, task, args.agent)
        save_registry(common, data)
        return with_rules(data, task_id, {"action": action, **task_view(task_id, task, root)}, args.agent)


def resume(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    with locked_registry(common) as data:
        key, task = get_task(data, args.task)
        verify_task_folder(root, task)
        linked = link_current_chat(data, root, task, args.agent)
        if task.get("state") == "merged":
            task["state"] = "open"
            linked = True
        if linked:
            save_registry(common, data)
        return with_rules(data, key, {"action": "resumed", **task_view(key, task, root)}, args.agent)


def status(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    with locked_registry(common) as data:
        views = [task_view(key, task, root) for key, task in data["tasks"].items()]
    return {"action": "status", "tasks": views}


def handoff(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    note = args.note.strip()
    if not note or len(note) > 4000:
        raise TrafficError("Write a short handoff note of at most 4,000 characters.")
    with locked_registry(common) as data:
        key, task = get_task(data, args.task)
        task["handoff"] = note
        link_current_chat(data, root, task, args.agent)
        save_registry(common, data)
        return {"action": "handoff_saved", **task_view(key, task, root)}


def link_target(data: dict[str, Any], root: Path, reference: str | None, need_folder: bool = True, purpose: str = "link") -> tuple[str, str]:
    """(branch, name to show) for the link and report commands. Anything unclear is refused."""
    branches = {tree["branch"].removeprefix("refs/heads/") for tree in worktrees(root) if tree.get("branch")}
    if not need_folder:
        refs = git(root, "for-each-ref", "--format=%(refname)", "refs/heads").stdout.split("\n")
        branches |= {ref.removeprefix("refs/heads/") for ref in refs if ref}
    if reference is None:
        branch = title = git(root, "branch", "--show-current").stdout.strip()
        if not branch:
            raise TrafficError(f"This folder is not on a branch. Say which task or branch to {purpose}.")
    else:
        try:
            _, task = get_task(data, reference)
        except TrafficError:
            if reference not in branches and any(t["title"].casefold() == reference.casefold() for t in data["tasks"].values()):
                raise
            task = None
        found = {*([task["branch"]] if task else []), *([reference] if reference in branches else [])}
        if not found:
            exists = git_ok(root, "show-ref", "--verify", "--quiet", f"refs/heads/{reference}")
            reason = f"Branch '{reference}' has no folder open." if exists else f"I could not find a task or branch called '{reference}'. Run status to see known tasks."
            raise TrafficError(reason)
        if len(found) > 1:
            raise TrafficError(f"More than one branch matches '{reference}': {', '.join(sorted(found))}. Use a task ID or full branch name.")
        branch = found.pop()
        title = task["title"] if task else branch
    _, target = choose_base(root, None)
    if branch == target or any(t["branch"] == branch == t["target"] for t in data["tasks"].values()):
        why = "so chats are not linked to it" if purpose == "link" else "not a task"
        raise TrafficError(f"'{branch}' is the main branch, {why}. Say which task or branch to {purpose}.")
    if branch not in branches:
        where = "no folder open on its branch" if need_folder else "no branch called"
        raise TrafficError(f"'{title}' has {where} '{branch}'. Inspect it before {'linking' if need_folder else 'reporting'}.")
    return branch, title


def link(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    use_scripts()
    import chat_links

    with locked_registry(common) as data:
        branch, title = link_target(data, root, args.task)
        chat = chat_links.current_chat(os.environ, args.agent)
        if chat is None:
            if chat_links.ambiguous(os.environ) and not args.agent:
                raise TrafficError("I could not tell whether this is a Codex or Claude chat. Add --agent codex or --agent claude.")
            raise TrafficError("I could not tell which chat this is. Run link from inside a Codex or Claude Code chat.")
        linked = chat_links.with_link(data, branch, chat)
        if linked != data:
            save_registry(common, linked)
    return {"action": "linked", "branch": branch, "title": title, "app": chat["app"]}


class Chats(NamedTuple):
    shown: dict[str, list[dict]]  # Each branch's chats as the map shows them, with no IDs.
    linked: dict[str, list[dict[str, str]]]  # Each branch's links as they are saved.
    loose: dict[str, list[dict]]  # Chats in folders with no branch, by folder.
    unread: bool  # Codex's chat list exists but could not be read, so chats may be missing.


def branch_chats(root: Path, data: dict[str, Any], trees: list[dict[str, str]]) -> Chats:
    """Chats linked to a local branch, and Codex chats found in a worktree other than the main folder."""
    use_scripts()
    import chat_folders
    import chat_links
    import chat_names

    refs = git(root, "for-each-ref", "--format=%(refname)", "refs/heads").stdout.split("\n")
    branches = (ref.removeprefix("refs/heads/") for ref in refs if ref)
    linked = {branch: found for branch in branches if (found := chat_links.links(data, branch))}
    rest = [tree for tree in trees[1:] if "bare" not in tree]
    found, unread = chat_folders.find(tree["worktree"] for tree in rest)
    ids = [("codex", chat.id) for chats in found.values() for chat in chats]
    names = chat_names.lookup([*((chat["app"], chat["id"]) for chats in linked.values() for chat in chats), *ids])
    shown = {branch: chat_names.named(chats, names) for branch, chats in linked.items()}
    here: dict[str, list] = {}
    for tree in rest:  # Git can be forced to open one branch in two folders.
        if tree.get("branch") and tree["worktree"] in found:
            branch = tree["branch"].removeprefix("refs/heads/")
            here = {**here, branch: [*here.get(branch, []), *found[tree["worktree"]]]}
    added = {branch: chat_folders.with_found(shown.get(branch, []), linked.get(branch, []), chats, names) for branch, chats in here.items()}
    loose = {
        tree["worktree"]: chat_folders.with_found([], [], found[tree["worktree"]], names)
        for tree in rest if not tree.get("branch") and tree["worktree"] in found
    }
    return Chats({**shown, **added}, linked, loose, unread)


def clean(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    use_scripts()
    import clean_up

    return clean_up.run(sys.modules[__name__], args, root, common)


def merge_preflight(root: Path, task: dict[str, Any]) -> dict[str, Any]:
    folder = verify_task_folder(root, task)
    branch = task["branch"]
    if git(folder, "status", "--porcelain").stdout.strip():
        raise TrafficError("The task has unsaved file changes. Commit or review them before merging.")

    target = task["target"]
    trees = worktrees(root)
    target_folder = next((Path(tree["worktree"]) for tree in trees if tree.get("branch") == f"refs/heads/{target}"), None)
    if target_folder is None:
        raise TrafficError(f"The project's '{target}' branch is not open in a worktree. Open it before merging.")
    if target_folder == folder:
        raise TrafficError("The task and destination point to the same folder. I did not merge anything.")
    if git(target_folder, "status", "--porcelain").stdout.strip():
        raise TrafficError(f"The '{target}' folder has unsaved changes. I did not touch them.")
    remote_target = f"origin/{target}"
    if git_ok(root, "show-ref", "--verify", f"refs/remotes/{remote_target}"):
        if not git_ok(root, "merge-base", "--is-ancestor", f"refs/remotes/{remote_target}", f"refs/heads/{target}"):
            raise TrafficError(f"Local '{target}' is behind or differs from '{remote_target}'. Update it before merging.")
    target_commit = git(root, "rev-parse", target).stdout.strip()
    branch_commit = git(root, "rev-parse", branch).stdout.strip()
    if git_ok(root, "merge-base", "--is-ancestor", branch_commit, target_commit):
        return {
            "already_merged": True,
            "target_folder": str(target_folder),
            "target": target,
            "branch": branch,
            "target_commit": target_commit,
            "branch_commit": branch_commit,
            "reason": "commit_in_history",
        }
    preview = git(root, "merge-tree", "--write-tree", target_commit, branch_commit, check=False)
    if preview.returncode == 1:
        raise TrafficError("These changes conflict with the destination branch. Resolve the overlap in the task folder first.")
    if preview.returncode:
        raise TrafficError("Git could not check this merge safely. A recent Git version with merge-tree --write-tree is needed.")
    merged_tree = preview.stdout.splitlines()[0].strip() if preview.stdout else ""
    target_tree = git(root, "rev-parse", f"{target_commit}^{{tree}}").stdout.strip()
    if merged_tree == target_tree:
        return {
            "already_merged": True,
            "target_folder": str(target_folder),
            "target": target,
            "branch": branch,
            "target_commit": target_commit,
            "branch_commit": branch_commit,
            "reason": "changes_already_present",
        }
    return {"already_merged": False, "target_folder": str(target_folder), "target": target, "branch": branch, "target_commit": target_commit, "branch_commit": branch_commit}


def verify_merge_plan_current(root: Path, task: dict[str, Any], plan: dict[str, Any]) -> None:
    """Refuse to apply a plan if either branch or worktree changed since preflight."""
    target_tip = git(root, "rev-parse", task["target"]).stdout.strip()
    branch_tip = git(root, "rev-parse", task["branch"]).stdout.strip()
    if target_tip != plan["target_commit"] or branch_tip != plan["branch_commit"]:
        raise TrafficError("A branch changed during the merge check. Retry before changing either folder.")
    for folder in (Path(task["folder"]), Path(plan["target_folder"])):
        if git(folder, "status", "--porcelain").stdout.strip():
            raise TrafficError("A folder changed during the merge check. Review its files before retrying.")


def merge(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    use_scripts()
    import integration

    with locked_registry(common) as data:
        key, task = get_task(data, args.task)
        # Only the chat that brings work together may merge; checked before anything changes.
        guard = integration.merge_guard(this_script(), data, os.environ, getattr(args, "agent", None), args.apply)
        result = merge_task(args, root, common, data, key, task)
        return {**result, **integration.after_merge(this_script(), common, data, guard, result)}


def merge_task(args: argparse.Namespace, root: Path, common: Path, data: dict[str, Any], key: str, task: dict[str, Any]) -> dict[str, Any]:
    if args.apply and git_ok(root, "remote", "get-url", "origin"):
        fetched = git(root, "fetch", "origin", check=False)
        if fetched.returncode:
            raise TrafficError("Could not check the latest remote changes. I did not merge anything.")
    plan = merge_preflight(root, task)
    if args.apply:
        verify_merge_plan_current(root, task, plan)
    if plan["already_merged"]:
        if args.apply:
            if plan["reason"] == "changes_already_present":
                # Squash merges leave the task branch unrelated to the
                # destination's new commit. Join their histories in the
                # clean task worktree so later edits to the same lines
                # have the correct merge base. Main stays untouched.
                needs_alignment = not git_ok(root, "merge-base", "--is-ancestor", plan["target_commit"], plan["branch_commit"])
                if needs_alignment:
                    task_folder = Path(task["folder"])
                    aligned = git(task_folder, "merge", "--no-ff", "--no-edit", plan["target_commit"], check=False)
                    if aligned.returncode:
                        if git_ok(task_folder, "rev-parse", "--verify", "MERGE_HEAD"):
                            aborted = git(task_folder, "merge", "--abort", check=False)
                            if aborted.returncode:
                                raise TrafficError("Git could not finish or undo alignment of the task branch. Inspect its folder before retrying.")
                        raise TrafficError("Git could not align the task branch after its squash merge. The destination was not changed.")
                aligned_tip = git(root, "rev-parse", task["branch"]).stdout.strip()
                aligned_tree = git(root, "rev-parse", f"{aligned_tip}^{{tree}}").stdout.strip()
                target_tree = git(root, "rev-parse", f"{plan['target_commit']}^{{tree}}").stdout.strip()
                parents = git(root, "rev-list", "--parents", "-n", "1", aligned_tip).stdout.strip().split()
                history_matches = (
                    parents == [aligned_tip, plan["branch_commit"], plan["target_commit"]]
                    if needs_alignment else aligned_tip == plan["branch_commit"]
                )
                if not history_matches or aligned_tree != target_tree:
                    task["state"] = "open"
                    save_registry(common, data)
                    raise TrafficError("The task or destination changed while aligning their history. Main was not changed by Traffic Control; the task worktree and its new commits were kept. Run merge again.")
            else:
                aligned_tip = plan["branch_commit"]
            if (
                git(root, "rev-parse", task["target"]).stdout.strip() != plan["target_commit"]
                or git(root, "rev-parse", task["branch"]).stdout.strip() != aligned_tip
                or git(Path(task["folder"]), "status", "--porcelain").stdout.strip()
                or git(Path(plan["target_folder"]), "status", "--porcelain").stdout.strip()
            ):
                task["state"] = "open"
                save_registry(common, data)
                raise TrafficError("The task or destination changed during reconciliation. Main was not changed by Traffic Control; the task worktree was kept. Run merge again.")
            task["state"] = "merged"
            task["merged_commit"] = plan["target_commit"]
            task["merged_branch_commit"] = aligned_tip
            save_registry(common, data)
            return {"action": "reconciled", **task_view(key, task, root), **plan}
        return {"action": "already_merged_in_git", **task_view(key, task, root), **plan}
    if not args.apply:
        return {"action": "ready_to_merge", **task_view(key, task, root), **plan}
    destination = Path(plan["target_folder"])
    before = git(destination, "rev-parse", "HEAD").stdout.strip()
    result = git(destination, "merge", "--no-ff", "--no-edit", "-m", f"Merge branch '{task['branch']}'", plan["branch_commit"], check=False)
    if result.returncode:
        if git_ok(destination, "rev-parse", "--verify", "MERGE_HEAD"):
            aborted = git(destination, "merge", "--abort", check=False)
            if aborted.returncode:
                raise TrafficError("Git could not finish or undo the merge. Inspect the destination before doing anything else.")
        raise TrafficError("Git could not complete the merge; the destination was restored to its previous state. Inspect the overlap before retrying.")
    after = git(destination, "rev-parse", "HEAD").stdout.strip()
    task["state"] = "merged"
    task["merged_commit"] = after
    task["merged_branch_commit"] = plan["branch_commit"]
    save_registry(common, data)
    return {"action": "merged", **task_view(key, task, root), "previous_commit": before, "merged_commit": after}


@contextmanager
def preview_lock(common: Path) -> Iterator[None]:
    """Serialize port allocation and preview state changes across conversations."""
    with (common / "traffic-control-preview.lock").open("a+b") as lock_file:
        if os.name == "nt":
            raise TrafficError("Managed previews currently need macOS or Linux.")
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def process_identity(pid: int) -> str | None:
    """A PID and its OS start time identify the server group we created."""
    if pid < 1:
        return None
    try:
        result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart=", "-o", "stat="], capture_output=True, text=True, check=False)
    except OSError:
        return None
    parts = result.stdout.strip().split()
    if result.returncode or len(parts) < 6 or parts[-1].startswith("Z"):
        return None
    return " ".join(parts[:-1])


def pid_running(pid: int) -> bool:
    """Treat a live PID with an unknown identity as unsafe to replace or stop."""
    if pid < 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        status = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True, check=False)
    except OSError:
        return True
    if status.returncode:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
    return not status.stdout.strip().startswith("Z")


def saved_pid(data: dict[str, Any]) -> int:
    try:
        return int(data.get("pid", 0))
    except (TypeError, ValueError):
        return 0


def preview_paths(common: Path, key: str) -> tuple[Path, Path]:
    folder = common / "traffic-control-previews"
    folder.mkdir(exist_ok=True)
    return folder / f"{key}.json", folder / f"{key}.log"


def read_preview(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("unsupported preview state")
        return data
    except (OSError, ValueError) as exc:
        raise TrafficError("The saved preview state cannot be read. Inspect it before starting another preview.") from exc


def save_preview(path: Path, data: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix="preview-", delete=False) as out:
        temp_path = Path(out.name)
        json.dump(data, out, indent=2, sort_keys=True)
        out.write("\n")
    os.replace(temp_path, path)


def preview_alive(data: dict[str, Any], task: dict[str, Any]) -> bool:
    try:
        pid = int(data["pid"])
        return (
            data.get("folder") == task["folder"]
            and data.get("branch") == task["branch"]
            and process_identity(pid) == data.get("identity")
            and os.getpgid(pid) == pid
        )
    except (KeyError, ValueError, ProcessLookupError, PermissionError):
        return False


def url_ready(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/", timeout=0.5) as response:
            return 200 <= response.status < 500
    except (OSError, URLError):
        return False


def free_port() -> int:
    # Use familiar Vite ports so URLs are easy to recognize. The lock prevents
    # two Traffic Control calls from choosing the same port at once.
    for port in range(5173, 5273):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise TrafficError("No free preview port was found. Stop an old preview and try again.")


def prepare_vite(folder: Path) -> None:
    manifest = folder / "package.json"
    try:
        package = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TrafficError("I could not find a readable package.json in this task folder.") from exc
    scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
    dev = scripts.get("dev", "") if isinstance(scripts, dict) else ""
    if not isinstance(dev, str) or not re.fullmatch(r"\s*vite(?:\s+[^;&|]*)?\s*", dev):
        raise TrafficError("Automatic preview currently supports Vite projects with an npm dev script. Use your app's built-in preview for this project.")
    if (folder / "pnpm-lock.yaml").exists() or (folder / "yarn.lock").exists() or (folder / "bun.lockb").exists() or (folder / "bun.lock").exists():
        raise TrafficError("This project uses a package manager other than npm. Use your app's built-in preview for now.")
    if not shutil.which("npm"):
        raise TrafficError("npm is not installed or is not available in this conversation's environment.")
    if not (folder / "node_modules" / ".bin" / "vite").exists():
        install = ["npm", "ci"] if (folder / "package-lock.json").exists() else ["npm", "install", "--no-package-lock"]
        try:
            completed = subprocess.run(install, cwd=folder, capture_output=True, text=True, timeout=300, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TrafficError(f"Could not install this worktree's dependencies: {exc}") from exc
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            raise TrafficError(f"Could not install this worktree's dependencies: {detail[-1] if detail else 'npm failed'}")


def stop_preview(data: dict[str, Any], task: dict[str, Any]) -> bool:
    if not preview_alive(data, task):
        return False
    pid = int(data["pid"])
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except PermissionError as exc:
        raise TrafficError("I could not stop this preview process. Inspect it before retrying.") from exc
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if not pid_running(pid):
            return True
        if not preview_alive(data, task):
            if not pid_running(pid):
                return True
            raise TrafficError("The saved preview process changed while stopping. I kept its record for inspection.")
        time.sleep(0.1)
    if preview_alive(data, task):
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        except PermissionError as exc:
            raise TrafficError("I could not finish stopping this preview process. Inspect it before retrying.") from exc
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if not pid_running(pid):
            return True
        time.sleep(0.1)
    raise TrafficError("The preview process is still running. I kept its record for inspection.")


def terminate_spawned(process: subprocess.Popen[bytes]) -> None:
    """Clean up a process we just created even if its identity was unreadable."""
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        raise TrafficError("I could not stop the new preview process. Inspect running processes before retrying.") from exc
    try:
        process.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        raise TrafficError("The new preview process did not stop. Inspect running processes before retrying.")


def preview(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    with locked_registry(common) as registry:
        key, task = get_task(registry, args.task)
        task = dict(task)
    folder = Path(task["folder"])
    if not (args.stop or args.status):
        folder = verify_task_folder(root, task)
    with preview_lock(common):
        state_path, log_path = preview_paths(common, key)
        state = read_preview(state_path)
        running = state is not None and preview_alive(state, task)
        if state is not None and not running and pid_running(saved_pid(state)):
            raise TrafficError(f"The saved preview process no longer matches this task. I kept its record at {state_path}; inspect it before retrying.")
        if args.status:
            return {"action": "preview_running" if running else "preview_stopped", "title": task["title"], "folder": str(folder), "url": state["url"] if running else None}
        if args.stop:
            if running:
                stop_preview(state, task)
            state_path.unlink(missing_ok=True)
            return {"action": "preview_stopped", "title": task["title"], "folder": str(folder), "url": None}
        if running:
            return {"action": "preview_running", "title": task["title"], "folder": str(folder), "url": state["url"]}
        # A stale state is only replaced after preparation succeeds. Never signal
        # a process if its stored PID identity no longer matches.
        prepare_vite(folder)
        port = free_port()
        command = ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", str(port), "--strictPort"]
        try:
            with log_path.open("ab") as log:
                log.write(f"\nTraffic Control preview for {task['title']} on port {port}\n".encode())
                log.flush()
                process = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise TrafficError(f"Could not start the preview server: {exc}") from exc
        identity = process_identity(process.pid)
        if not identity:
            terminate_spawned(process)
            raise TrafficError("The preview server exited immediately. Check its dev script and try again.")
        state = {"version": 1, "pid": process.pid, "identity": identity, "folder": str(folder), "branch": task["branch"], "port": port, "url": f"http://127.0.0.1:{port}/"}
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            if url_ready(port):
                save_preview(state_path, state)
                return {"action": "preview_started", "title": task["title"], "folder": str(folder), "url": state["url"]}
            time.sleep(0.2)
        terminate_spawned(process)
        raise TrafficError(f"The preview server did not become ready. Its log is at {log_path}.")


def check_live_site(root: Path) -> dict[str, Any] | None:
    """Ask GitHub and the public site what is live. Read-only; None if there is no such deploy."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import live_site

    _, target = choose_base(root, None)
    return live_site.check(root, target)


class LiveSite:
    """Checks the live site in the background, so a slow network never holds up the map."""

    def __init__(self, root: Path) -> None:
        self.root, self.answer, self.answered, self.started = root, None, 0.0, float("-inf")
        self.thread: threading.Thread | None = None

    def _check(self, started: float) -> None:
        try:
            answer = check_live_site(self.root)
        except Exception as exc:  # A failed check must not leave an old answer on the map.
            print(f"Live site check failed: {exc}", file=sys.stderr, flush=True)
            answer = None
        if started == self.started:  # Otherwise a newer check has replaced this stuck one.
            self.answer, self.answered = answer, started

    def latest(self) -> dict[str, Any] | None:
        """The newest answer, without waiting. An answer that is too old no longer counts as verified."""
        now = time.monotonic()
        busy = self.thread is not None and self.thread.is_alive()
        if now - self.started >= (LIVE_STALE_SECONDS if busy else LIVE_CHECK_SECONDS):
            self.started = now
            self.thread = threading.Thread(target=self._check, args=(now,), daemon=True)
            self.thread.start()
        if self.answer and now - self.answered > LIVE_STALE_SECONDS:
            return {**self.answer, "state": "unverified", "sha": None, "reason": "the last check is too old"}
        return self.answer


def remote_heads(root: Path) -> dict[str, str] | None:
    """Branch names and commits on GitHub right now. None if GitHub did not answer."""
    try:
        if not git_ok(root, "remote", "get-url", "origin"):
            return None
        result = git(root, "ls-remote", "--heads", "origin", check=False, timeout=10, env={"GIT_TERMINAL_PROMPT": "0"})
    except (TrafficError, UnicodeError):
        return None
    if result.returncode:
        return None
    found = (re.fullmatch(r"([0-9a-f]{40,64})\trefs/heads/(.+)", line) for line in result.stdout.split("\n"))
    return {match[2]: match[1] for match in found if match}


def pull_requests_now(root: Path) -> dict[str, dict] | None:
    """Pull requests on GitHub by branch, or None if GitHub could not be asked. Read-only."""
    use_scripts()
    import pull_requests

    return pull_requests.fetch(root)


class PullRequests:
    """Asks GitHub for pull requests about once a minute; an answer that is too old is dropped."""

    def __init__(self, root: Path) -> None:
        self.root, self.answer, self.answered, self.asked = root, None, float("-inf"), float("-inf")

    def latest(self) -> dict[str, dict] | None:
        now = time.monotonic()
        if now - self.asked >= LIVE_CHECK_SECONDS:
            self.asked = now
            found = pull_requests_now(self.root)
            if found is not None:
                self.answer, self.answered = found, now
        return self.answer if now - self.answered <= LIVE_STALE_SECONDS else None


def write_dashboard(
    root: Path, common: Path, refresh: int | None = None, live: dict[str, Any] | None = None, heads: dict[str, str] | None = None,
    pulls: dict[str, dict] | None = None,
) -> Path:
    use_scripts()
    import dashboard

    trees = worktrees(root)
    import integration

    with locked_registry(common) as data:
        tasks = dict(data["tasks"])
        holder = integration.map_holder(data)  # Before the branches' names, which are looked up together.
    chats = branch_chats(root, data, trees)
    _, target = choose_base(root, None)
    output = common / "traffic-control-dashboard.html"
    snapshot = dashboard.collect(root, tasks, trees, target, heads, chats.shown, chats.loose, pulls)
    snapshot["refresh"] = refresh
    snapshot["integrator"] = holder
    snapshot["live"] = live
    dashboard.save(output, snapshot)
    return output


MAP_HOURS = 8
LIVE_CHECK_SECONDS = 60
LIVE_STALE_SECONDS = 180


def watch_dashboard(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    """Rebuild the page until Ctrl+C. Fetching updates origin refs, never working files."""
    if args.interval < 10:
        raise TrafficError("Use an interval of at least 10 seconds.")
    started = False
    live = LiveSite(root)
    pulls = PullRequests(root)
    heads, heads_seen = None, 0.0
    deadline = time.monotonic() + MAP_HOURS * 3600
    try:
        while time.monotonic() < deadline:
            try:
                if git_ok(root, "remote", "get-url", "origin") and git(root, "fetch", "--quiet", "origin", check=False).returncode:
                    print("Could not reach origin; showing the last fetched state.", file=sys.stderr, flush=True)
                newest = remote_heads(root)
                if newest is not None:
                    heads, heads_seen = newest, time.monotonic()
                elif time.monotonic() - heads_seen > LIVE_STALE_SECONDS:
                    heads = None
                write_dashboard(root, common, args.interval, live.latest(), heads, pulls.latest())
                started = True
            except (TrafficError, OSError, subprocess.TimeoutExpired) as exc:
                if not started:
                    raise
                print(f"Update failed, will try again: {exc}", file=sys.stderr, flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    return {"action": "map", "path": str(common / "traffic-control-dashboard.html")}


def stop_map(state: Path) -> bool:
    """Stop the background updater, only if the saved PID is still the process we started."""
    try:
        saved = json.loads(state.read_text(encoding="utf-8"))
        pid = saved_pid(saved)
        running = pid > 0 and process_identity(pid) == saved.get("identity")
    except (OSError, ValueError, AttributeError):
        return False
    if running:
        os.killpg(pid, signal.SIGTERM)
    state.unlink()
    return running


def show_map(args: argparse.Namespace, root: Path, common: Path) -> dict[str, Any]:
    if args.watch:
        return watch_dashboard(args, root, common)
    state = common / "traffic-control-map.json"
    path = common / "traffic-control-dashboard.html"
    if args.once:
        return {"action": "map", "path": str(write_dashboard(root, common, live=check_live_site(root), heads=remote_heads(root), pulls=pull_requests_now(root)))}
    # Always replace an older updater, so there is only one and it runs the installed code.
    with preview_lock(common):
        stopped = stop_map(state)
        if args.stop:
            return {"action": "map_stopped", "path": str(path), "was_running": stopped}
        write_dashboard(root, common, args.interval)
        command = [sys.executable, str(Path(__file__).resolve()), "--repo", str(root), "map", "--watch", "--interval", str(args.interval)]
        with (common / "traffic-control-map.log").open("wb") as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        identity = process_identity(process.pid)
        if identity is None or process.poll() is not None:
            terminate_spawned(process)
            raise TrafficError("Live updates could not start. See traffic-control-map.log in the Git folder.")
        state.write_text(json.dumps({"pid": process.pid, "identity": identity}), encoding="utf-8")
    if not args.no_open:
        import webbrowser

        webbrowser.open(path.as_uri())
    return {"action": "map", "path": str(path), "live": True}


def render(result: dict[str, Any]) -> str:
    if result["action"] == "map_stopped":
        return "Live updates stopped." if result["was_running"] else "Live updates were not running."
    if result["action"] == "map":
        live = f"\nLive: updates every few seconds for up to {MAP_HOURS} hours. Stop with: map --stop" if result.get("live") else ""
        return f"Map: {result['path']}{live}"
    if result["action"] == "status":
        if not result["tasks"]:
            return "Traffic Control has no recorded tasks in this project."
        return "\n\n".join(render({"action": "listed", **task}) for task in result["tasks"])
    if result["action"].startswith("preview_"):
        if result["action"] == "preview_stopped":
            return f"Preview for {result['title']} is stopped."
        return f"Preview for {result['title']}: {result['url']}\nWorktree: {result['folder']}"
    if result["action"] == "linked":
        app = {"codex": "Codex", "claude": "Claude"}[result["app"]]
        return f'Linked this {app} chat to "{result["title"]}". Its name will show on the map.'
    if result["action"] == "report":
        import task_report

        return task_report.render(result)
    if result["action"].startswith("integrator"):
        import integration

        return integration.render(result)
    if result["action"] in {"clean_preview", "cleaned"}:
        import clean_up

        return clean_up.render(result)
    lines = [f"{result['title']} — {result.get('state', 'open')}"]
    if result["action"] in {"created", "adopted", "reused", "resumed", "listed"}:
        lines.append(f"Folder: {result['folder']}")
        lines.append(f"Branch: {result['branch']}")
        lines.append(f"Suggested chat name: {result['chat_title']}")
        if result["action"] == "created":
            lines.append("Open a new coding conversation in this folder. This conversation stays in its current folder.")
        elif result["action"] == "adopted":
            lines.append("This conversation is already in the task folder.")
        elif result["action"] == "reused":
            lines.append("This task already exists. Continue in its folder instead of creating another copy.")
        lines += [f"Heads up: {warning}" for warning in result.get("warnings", [])]
    elif result["action"] == "handoff_saved":
        lines.append("Handoff note saved for the next conversation.")
    elif result["action"] == "ready_to_merge":
        lines.append(f"Ready to merge into {result['target']} after project checks pass. No files were changed.")
    elif result["action"] == "merged":
        lines.append(f"Merged locally into {result['target']}. The task folder remains available; resume it to keep working.")
    elif result["action"] == "reconciled":
        lines.append(f"These changes were already on {result['target']}; the destination branch was not changed.")
    elif result["action"].startswith("already_merged"):
        lines.append("These changes are already on the destination branch.")
    if result.get("handoff"):
        lines.append(f"Handoff: {result['handoff']}")
    if result.get("task_rules"):
        lines += ["Rules for the chat working on this task:", *(f"- {rule}" for rule in result["task_rules"])]
    if result["action"] in {"ready_to_merge", "merged", "reconciled"} or result["action"].startswith("already_merged"):
        import integration

        lines += integration.merge_lines(result)
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manage one feature's worktree, handoff, and safe local merge.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Folder inside the Git project")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    start_parser = sub.add_parser("start", help="Create or reuse a feature workspace")
    start_parser.add_argument("title", help="Plain-English feature name")
    start_parser.add_argument("--agent", choices=["codex", "claude", "other"], help="Agent running this task")
    start_parser.add_argument("--base", help="Starting branch")
    start_parser.add_argument("--parallel", action="store_true", help="Create another attempt at an existing feature")
    start_parser.add_argument("--no-fetch", action="store_true", help="Use local branch information without fetching")

    resume_parser = sub.add_parser("resume", help="Find an existing feature workspace")
    resume_parser.add_argument("task", help="Feature name or task ID")

    link_parser = sub.add_parser("link", help="Show this chat's name under a task or branch on the map")
    link_parser.add_argument("task", nargs="?", help="Task name, task ID or branch (default: this folder's branch)")

    sub.add_parser("status", help="List known feature workspaces")

    handoff_parser = sub.add_parser("handoff", help="Save a short note for the next conversation")
    handoff_parser.add_argument("task", help="Feature name or task ID")
    handoff_parser.add_argument("--note", required=True, help="What is done and what remains")

    for chat_parser in (resume_parser, handoff_parser, link_parser):
        chat_parser.add_argument("--agent", choices=["codex", "claude", "other"], help="Which app this chat is in, if that is unclear")

    merge_parser = sub.add_parser("merge", help="Check or apply a local merge")
    merge_parser.add_argument("task", help="Feature name or task ID")
    merge_parser.add_argument("--apply", action="store_true", help="Perform the merge after checks")

    report_parser = sub.add_parser("report", help="List a task's changed files and other tasks that change the same files")
    report_parser.add_argument("task", nargs="?", help="Task name, task ID or branch (default: this folder's branch)")

    integrate_parser = sub.add_parser("integrate", help="Show or change which chat merges and releases")
    integrate_mode = integrate_parser.add_mutually_exclusive_group()
    integrate_mode.add_argument("--claim", action="store_true", help="This chat takes the role")
    integrate_mode.add_argument("--release", action="store_true", help="This chat gives up the role")
    integrate_parser.add_argument("--take-over", action="store_true", help="With --claim: replace another chat, only after the user says yes")
    for chat_parser in (merge_parser, integrate_parser):
        chat_parser.add_argument("--agent", choices=["codex", "claude", "other"], help="Which app this chat is in, if that is unclear")

    clean_parser = sub.add_parser("clean", help="Show finished branches that can be deleted, or delete them after a yes")
    clean_parser.add_argument("branches", nargs="*", metavar="branch", help="Branch, task name or task ID (default: every finished one)")
    clean_parser.add_argument("--apply", action="store_true", help="Delete exactly what the plan showed")
    clean_parser.add_argument("--plan", help="Plan ID from the list the user agreed to")

    preview_parser = sub.add_parser("preview", help="Start, check, or stop a task's local Vite dev server")
    preview_parser.add_argument("task", help="Feature name or task ID")
    preview_mode = preview_parser.add_mutually_exclusive_group()
    preview_mode.add_argument("--status", action="store_true", help="Check whether the preview is running")
    preview_mode.add_argument("--stop", action="store_true", help="Stop this task's preview")
    map_parser = sub.add_parser("map", help="Open a live picture of this project's tasks")
    map_parser.add_argument("--stop", action="store_true", help="Stop live updates")
    map_parser.add_argument("--no-open", action="store_true", help=argparse.SUPPRESS)
    map_parser.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    map_parser.add_argument("--watch", action="store_true", help=argparse.SUPPRESS)
    map_parser.add_argument("--interval", type=int, default=10, help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        root = repo_root(args.repo.resolve())
        common = common_git_dir(root)
        handlers = {"start": start, "resume": resume, "status": status, "handoff": handoff, "link": link, "merge": merge, "clean": clean, "preview": preview, "map": show_map,
                    "report": report, "integrate": integrate}
        result = handlers[args.command](args, root, common)
        if args.command in {"start", "resume"}:
            result = with_warnings(root, result)
    except TrafficError as exc:
        if args.json:
            print(json.dumps({"error": str(exc), **exc.details}, ensure_ascii=False))
        else:
            print(f"Traffic Control: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

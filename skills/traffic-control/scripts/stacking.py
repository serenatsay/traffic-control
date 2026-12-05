"""Spot work that was started on top of another unfinished branch instead of main."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable

Run = Callable[..., str]


def _git(folder: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else ""


def unmerged_beneath(root: Path, head: str, target: str, own_branch: str = "") -> list[str]:
    """Local branches whose work this commit already contains and the target does not."""
    if not head:
        return []
    found = _git(
        root, "for-each-ref", "--format=%(refname:short)", f"--merged={head}", f"--no-merged=refs/heads/{target}", "refs/heads/",
    ).split()
    return sorted(name for name in found if name not in {own_branch, target})


def main_folder_branch(trees: list[dict[str, str]]) -> str:
    """The branch the project's original folder is on, or "" when it is detached."""
    return trees[0].get("branch", "").removeprefix("refs/heads/") if trees else ""


def start_warnings(root: Path, folder: Path, trees: list[dict[str, str]], target: str) -> list[str]:
    """Plain warnings for a chat that is about to work in folder."""
    warnings = []
    branch = _git(folder, "branch", "--show-current").strip()
    head = _git(folder, "rev-parse", "--verify", "HEAD").strip()
    beneath = unmerged_beneath(root, head, target, branch)
    if beneath:
        names = ", ".join(f"'{name}'" for name in beneath)
        warnings.append(
            f"This folder is built on top of {names}, which {'is' if len(beneath) == 1 else 'are'} not in {target} yet. "
            f"Merging this task will bring that unfinished work in too. If this task is unrelated, start it again from the "
            f"project's main folder so it begins from {target}."
        )
    main_branch = main_folder_branch(trees)
    main_root = Path(trees[0]["worktree"]) if trees else root
    if main_root.resolve() != folder.resolve() and main_branch and main_branch != target and unmerged_beneath(root, main_branch, target):
        warnings.append(
            f"Your main project folder ({main_root}) is on '{main_branch}', not {target}. Apps that make worktrees for you, "
            f"such as Claude Desktop, usually start new chats from that folder's branch, so each new chat inherits its "
            f"unfinished work. Merge or commit that work, then switch the folder back with: git -C '{main_root}' switch {target}"
        )
    return warnings


def _contains(root: Path, inner: str, outer: str) -> bool:
    return subprocess.run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", inner, outer], capture_output=True, check=False,
    ).returncode == 0


def mark_stacks(planes: list[dict], root: Path) -> list[dict]:
    """New planes, each with the tasks whose new work it already holds ("includes") and the tasks that hold
    all of its work ("inside"). Tasks are matched by folder, since parallel tries can share a name; the
    "includes" and "inside" lists are names, for display, and "includes_at" and "inside_at" are folders."""
    working = [p for p in planes if p.get("ahead") and p.get("head")]
    pairs = {
        (inner["folder"], outer["folder"])
        for inner in working
        for outer in working
        if inner is not outer and inner["head"] != outer["head"] and _contains(root, inner["head"], outer["head"])
    }

    def folders(wanted: set[str]) -> list[str]:
        return [p["folder"] for p in planes if p["folder"] in wanted]

    def names(found: list[str]) -> list[str]:
        return [p["name"] for p in planes if p["folder"] in found]

    marked = []
    for plane in planes:
        includes = folders({inner for inner, outer in pairs if outer == plane["folder"]})
        inside = folders({outer for inner, outer in pairs if inner == plane["folder"]})
        marked.append({**plane, "includes_at": includes, "inside_at": inside, "includes": names(includes), "inside": names(inside)})
    return marked


def stacked(one: dict, two: dict) -> bool:
    """One task was built on the other, so their committed shared files are the same edits, not a clash."""
    return two["folder"] in one.get("includes_at", []) or two["folder"] in one.get("inside_at", [])


def shared_files(one: dict, two: dict) -> list[str]:
    """Files both tasks change that could clash. Between stacked tasks only uncommitted edits can."""
    shared = set(one["files"]) & set(two["files"])
    if stacked(one, two):
        shared &= set(one.get("pending", ())) | set(two.get("pending", ()))
    return sorted(shared)


def outermost(queue: list[dict]) -> list[dict]:
    """The queue without tasks that another queued task already brings in."""
    folders = {plane["folder"] for plane in queue}
    return [plane for plane in queue if not folders & set(plane.get("inside_at", []))]


def mark_covered(planes: list[dict], queue: list[dict]) -> list[dict]:
    """New planes; one that a queued task brings in names that task as "covered_by"."""
    queued = {plane["folder"] for plane in queue}

    def cover(plane: dict) -> str:
        if plane["folder"] in queued:
            return ""
        return next((q["name"] for q in queue if plane["folder"] in q.get("includes_at", [])), "")

    return [{**plane, "covered_by": cover(plane)} for plane in planes]

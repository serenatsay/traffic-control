"""What a task changed, and which other tasks change the same files. Reads only; never fetches or writes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import dashboard
from map_text import clean

NO_BRANCH = "(no branch)"


def task_plane(root: Path, tree: dict, by_branch: dict, base_ref: str) -> dict[str, Any]:
    """A task as the map sees it, with only what overlaps need."""
    branch = tree.get("branch", "").removeprefix("refs/heads/")
    folder, head = Path(tree["worktree"]), tree.get("HEAD", "")
    unsaved, _ = dashboard.folder_changes(folder)
    _, ahead = dashboard.counts(root, base_ref, head)
    _, committed = dashboard.branch_files(root, base_ref, head, ahead)
    return {"branch": branch or NO_BRANCH, "folder": str(folder), "unsaved": unsaved, "committed": committed,
            "files": sorted(committed | unsaved), "title": by_branch.get(branch, {}).get("title") or ""}


def named(planes: list[dict]) -> list[dict]:
    choices = [dashboard.name_choices(p, p["title"]) for p in planes]
    return [{**plane, "name": name} for plane, name in zip(planes, dashboard.unique_names(choices))]


def task_planes(root: Path, tasks: dict, trees: list[dict], target: str, base_ref: str) -> list[dict]:
    """Every folder the map shows as a task: not bare, not the target branch."""
    by_branch = {task["branch"]: task for task in tasks.values()}
    shown = [t for t in trees if "bare" not in t and t.get("branch", "").removeprefix("refs/heads/") != target]
    return named([task_plane(root, tree, by_branch, base_ref) for tree in shown])


def loose_plane(root: Path, branch: str, base_ref: str) -> dict[str, Any]:
    """A branch with no folder: only committed work."""
    ref = f"refs/heads/{branch}"
    _, ahead = dashboard.counts(root, base_ref, ref)
    _, committed = dashboard.branch_files(root, base_ref, ref, ahead)
    return {"branch": branch, "folder": None, "unsaved": set(), "committed": committed, "files": sorted(committed), "name": branch}


def build(tools: Any, data: dict, root: Path, reference: str | None) -> dict[str, Any]:
    """tools is the main script, which this one cannot import without loading it twice."""
    branch, title = tools.link_target(data, root, reference, need_folder=False, purpose="report on")
    task = next((t for t in data["tasks"].values() if t["branch"] == branch), None)
    _, target = tools.choose_base(root, None)  # The map's target, so both show the same files and overlaps.
    base, base_ref, _ = dashboard.base_refs(root, target)
    planes = task_planes(root, data["tasks"], tools.worktrees(root), target, base_ref)
    own = next((p for p in planes if p["branch"] == branch), None) or loose_plane(root, branch, base_ref)
    shared = dashboard.overlaps(own, planes)
    others = [p for p in planes if p is not own and p["name"] in shared]
    return {
        "action": "report", "title": task["title"] if task else title, "branch": branch, "target": target, "base": base, "folder": own["folder"],
        "committed": sorted(own["committed"]), "uncommitted": sorted(own["unsaved"]),
        "overlaps": [{"name": p["name"], "branch": p["branch"], "folder": p["folder"], "files": shared[p["name"]]} for p in others],
    }


def file_lines(heading: str, files: list[str]) -> list[str]:
    count = f"{len(files)} file{'' if len(files) == 1 else 's'}"
    return [f"{heading} ({count}):", *(f"  {clean(name)}" for name in files)] if files else [f"{heading}: none"]


def render(result: dict[str, Any]) -> str:
    lines = [f'Report for "{clean(result["title"])}" (branch {clean(result["branch"])}), compared with {clean(result["base"])}']
    lines += file_lines("Committed changes", result["committed"])
    if result["folder"] is None:
        lines.append("Not committed yet: this branch has no folder open, so there is nothing uncommitted to check.")
    else:
        lines += file_lines("Not committed yet", result["uncommitted"])
    if result["overlaps"]:
        lines.append("Other tasks that change the same files:")
        lines += [f'  "{clean(o["name"])}": {", ".join(clean(f) for f in o["files"])}' for o in result["overlaps"]]
    else:
        lines.append("No other task changes the same files.")
    return "\n".join(lines)

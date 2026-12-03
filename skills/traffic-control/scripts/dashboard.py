"""Read-only, one-page airport view of a project's worktrees."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from html import escape
from pathlib import Path


def run(path: Path, *args: str) -> str:
    """Return Git output, or an empty string if Git cannot answer."""
    result = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.quotePath=false", "-C", str(path), *args],
        capture_output=True, text=True, errors="replace", timeout=60, check=False,
    )
    return result.stdout.rstrip("\n") if result.returncode == 0 else ""


def lines(path: Path, *args: str) -> list[str]:
    return [line for line in run(path, *args).splitlines() if line]


def collect(root: Path, tasks: dict, trees: list[dict], target: str) -> dict:
    by_branch = {task["branch"]: task for task in tasks.values()}
    planes = []
    for tree in trees:
        folder = Path(tree["worktree"])
        branch = tree.get("branch", "").removeprefix("refs/heads/")
        if "bare" in tree:
            continue
        exists = folder.is_dir()
        unsaved = set()
        if exists:
            unsaved.update(lines(folder, "diff", "--name-only", "HEAD"))
            unsaved.update(lines(folder, "ls-files", "--others", "--exclude-standard"))
        head = tree.get("HEAD", "")
        counts = run(root, "rev-list", "--left-right", "--count", f"{target}...{head}").split()
        behind, ahead = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (None, None)
        committed = set(lines(root, "diff", "--name-only", f"{target}...{head}"))
        task = by_branch.get(branch, {})
        planes.append({
            "name": task.get("title") or branch or "detached",
            "branch": branch or "(no branch)",
            "folder": str(folder),
            "agent": ", ".join(task.get("agents", [])) or "not tracked",
            "ahead": ahead, "behind": behind, "missing": not exists,
            "unsaved": len(unsaved), "files": sorted(committed | unsaved),
            "is_main": branch == target,
        })
    flying = [p for p in planes if not p["is_main"]]
    for plane in flying:
        plane["overlaps"] = {
            other["name"]: shared
            for other in flying
            if other is not plane and (shared := sorted(set(plane["files"]) & set(other["files"])))
        }
    # Suggested order: committed and saved work only, least overlap and smallest first.
    queue = sorted(
        (p for p in flying if p["ahead"] and not p["unsaved"]),
        key=lambda p: (len(p["overlaps"]), len(p["files"]), p["name"]),
    )
    remote = run(root, "rev-list", "--left-right", "--count", f"origin/{target}...{target}").split()
    return {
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
        return f"No origin/{target} to compare with."
    behind, ahead = data["remote"]
    if ahead and behind:
        return f"Local {target} and origin/{target} have diverged: {ahead} only here, {behind} only there."
    if ahead:
        return f"Local {target} has {ahead} commit(s) not pushed yet."
    if behind:
        return f"Local {target} is {behind} commit(s) behind origin/{target}. Pull before merging."
    return f"Local {target} matches origin/{target} as of the last fetch."


PLANE = (
    '<svg viewBox="0 0 120 60" aria-hidden="true"><path d="M8 32q0-9 14-9h66q24 2 24 10t-24 9H30Q8 42 8 32z" '
    'fill="{c}"/><path d="M48 30L34 6h14l24 24zM48 38L36 56h12l22-18zM14 26L6 10h10l14 15z" fill="{c}"/>'
    '<circle cx="86" cy="31" r="3" fill="#fff"/><circle cx="74" cy="31" r="3" fill="#fff"/>'
    '<circle cx="62" cy="31" r="3" fill="#fff"/></svg>'
)


def card(plane: dict, target: str) -> str:
    if plane["missing"]:
        mood, colour = "Folder missing", "#8a8f98"
    elif plane["overlaps"]:
        mood, colour = "Turbulence: shares files", "#e4572e"
    elif plane["unsaved"]:
        mood, colour = "Boarding: unsaved changes", "#f0a202"
    elif plane["ahead"]:
        mood, colour = "Ready for landing checks", "#2a9d6f"
    else:
        mood, colour = "Parked: nothing new", "#5b7cfa"
    ahead = "?" if plane["ahead"] is None else plane["ahead"]
    behind = "?" if plane["behind"] is None else plane["behind"]
    shared = "".join(
        f"<li>With <b>{escape(name)}</b>: {escape(', '.join(files))}</li>"
        for name, files in plane["overlaps"].items()
    )
    return (
        f'<article style="border-top:8px solid {colour}">{PLANE.format(c=colour)}'
        f'<h3>{escape(plane["name"])}</h3><p><b>{mood}</b></p>'
        f'<p>{ahead} ahead, {behind} behind {escape(target)}<br>{plane["unsaved"]} unsaved file(s)<br>'
        f'Agent: {escape(plane["agent"])}</p><p><code>{escape(plane["branch"])}</code><br>'
        f'<code>{escape(plane["folder"])}</code></p>{f"<ul>{shared}</ul>" if shared else ""}</article>'
    )


def page(data: dict) -> str:
    target = escape(data["target"])
    cards = "".join(card(p, data["target"]) for p in data["planes"]) or "<p>No planes in the air.</p>"
    queue = "".join(f"<li>{escape(name)}</li>" for name in data["queue"])
    queue = f"<ol>{queue}</ol>" if queue else "<p>Nothing is committed, saved and waiting to land.</p>"
    main = data["main"]
    warning = f" Its folder has {main['unsaved']} unsaved file(s)." if main and main["unsaved"] else ""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Traffic Control: {escape(data['project'])}</title>
<style>
body{{margin:0;font:15px/1.5 ui-rounded,system-ui,sans-serif;background:#d9efff;color:#17324d}}
main{{max-width:1000px;margin:auto;padding:24px}}
header{{display:flex;gap:18px;align-items:center}} header svg{{width:90px;flex:none}}
.runway{{background:#34404d;color:#fff;border-radius:14px;padding:16px 20px;border-bottom:6px dashed #ffd84d}}
.planes{{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px}}
article,section{{background:#fff;border-radius:14px;padding:14px 18px}} article svg{{width:110px}}
code{{font-size:12px;overflow-wrap:anywhere}}
pre{{overflow:auto;background:#10243a;color:#cfe8ff;padding:16px;border-radius:12px}}
</style><main>
<header><svg viewBox="0 0 80 120" aria-hidden="true"><path d="M30 55h20l6 62H24z" fill="#8795a6"/>
<path d="M12 28h56l-10 28H22z" fill="#35c2e8"/><path d="M10 20h60v10H10z" fill="#17324d"/>
<path d="M39 2h3v18h-3z" fill="#17324d"/><circle cx="40" cy="4" r="4" fill="#e4572e"/></svg>
<div><h1>{escape(data['project'])} control tower</h1>
<p>Snapshot taken {datetime.now():%b %d, %H:%M}. Run dashboard again to refresh.</p></div></header>
<div class="runway"><h2>Runway: {target}</h2><p>{escape(remote_sentence(data))}{warning}</p></div>
<h2>Planes (worktrees)</h2><div class="planes">{cards}</div>
<h2>Suggested landing order</h2><section>{queue}
<p>A suggestion from file overlap and size, not a conflict or test check. Merge one, then update the others.</p></section>
<h2>Flight paths (git tree, newest first)</h2><pre>{escape(data['tree'])}</pre>
</main></html>"""

"""What to do about each task, in plain words. Reads files, never changes them."""

from __future__ import annotations

import os
import re
import stat
from html import escape
from pathlib import Path
from typing import Callable

from map_boxes import CHAT, CHECK, COMMIT, Box, Step
from map_chats import paste_title
from map_text import clean

MAX_BYTES = 20_000_000
TEMPORARY = "This folder is in temporary storage, which macOS may clear, so don't leave uncommitted work here."


def count(number: int, noun: str = "file") -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def same_bytes(left: Path, right: Path) -> bool:
    """Compare two regular files without following a link swapped in meanwhile."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with open(left, "rb", opener=lambda p, _: os.open(p, flags)) as a, open(right, "rb", opener=lambda p, _: os.open(p, flags)) as b:
        while True:
            one, two = a.read(1 << 16), b.read(1 << 16)
            if one != two:
                return False
            if not one:
                return True


def identical(left: Path, right: Path, name: str) -> bool:
    """Whether a path holds the same thing in both folders. If unsure, no."""
    paths = [left / name, right / name]
    try:
        # A linked parent folder would lead outside the worktree.
        if any(path.parent.resolve() != folder.resolve() / Path(name).parent for path, folder in zip(paths, (left, right))):
            return False
        a, b = (path.lstat() for path in paths)
        if stat.S_ISLNK(a.st_mode) and stat.S_ISLNK(b.st_mode):
            return os.readlink(paths[0]) == os.readlink(paths[1])
        if not (stat.S_ISREG(a.st_mode) and stat.S_ISREG(b.st_mode)):
            return False
        if a.st_size != b.st_size or a.st_size > MAX_BYTES:
            return False
        return same_bytes(*paths)
    except OSError:
        return False


def deleted_in_both(one: dict, two: dict, name: str) -> bool:
    return name in one["deleted"] and name in two["deleted"] and not any(
        os.path.lexists(Path(p["folder"]) / name) for p in (one, two)
    )


def mark_copies(planes: list[dict]) -> None:
    """Add to each task the other folders whose uncommitted work may be a copy."""
    for plane in planes:
        plane["copies"] = []
    for index, one in enumerate(planes):
        for two in planes[index + 1:]:
            shared = set(one["pending"]) & set(two["pending"])
            smaller = min(len(one["pending"]), len(two["pending"]))
            if not shared or len(shared) * 2 < smaller:
                continue
            same = sum(
                deleted_in_both(one, two, name) or identical(Path(one["folder"]), Path(two["folder"]), name) for name in shared
            )
            if same * 2 >= smaller:
                one["copies"].append({"name": two["name"], "folder": two["folder"], "same": same})
                two["copies"].append({"name": one["name"], "folder": one["folder"], "same": same})


def tree(run: Callable[..., str], root: Path, commit: str) -> dict[str, str]:
    """Each file in a commit, as its mode type and blob ID."""
    entries = (line.partition("\t") for line in run(root, "ls-tree", "-r", "-z", commit).split("\0") if line)
    return {name: f"{info[:3]} {info.split()[2]}" for info, _, name in entries}


def hashes(run: Callable[..., str], folder: Path, names: list[str]) -> dict[str, str]:
    """Blob IDs Git would give these working files. Nothing is stored."""
    usable = []
    for name in names:
        path = folder / name
        try:
            info = path.lstat()
            plain = stat.S_ISREG(info.st_mode) and info.st_size <= MAX_BYTES and os.access(path, os.R_OK)
            inside = path.parent.resolve() == folder.resolve() / Path(name).parent
        except OSError:
            continue
        # Git reads one name per line and unquotes a leading quote.
        if plain and inside and not name.startswith('"') and not set(name) & set("\n\r\ufffd"):
            usable.append(name)
    found = run(folder, "hash-object", "--stdin-paths", stdin="".join(f"{n}\n" for n in usable)).split() if usable else []
    return {name: f"100 {blob}" for name, blob in zip(usable, found)} if len(found) == len(usable) else {}


def committed_match(plane: dict, sources: list[dict], trees: dict, run: Callable[..., str]) -> dict | None:
    """The best commit elsewhere that already holds at least half of this task's uncommitted work."""
    own, folder = trees.get(plane["head"]), Path(plane["folder"])
    if not own:
        return None
    differing = {
        s["ref"]: {n for n in plane["pending"] if trees[s["commit"]].get(n) != own.get(n)}
        for s in sources if trees.get(s["commit"]) and s["folder"] != plane["folder"]
    }
    if not any(len(names) * 2 >= len(plane["pending"]) for names in differing.values()):
        return None
    working = hashes(run, folder, sorted(set().union(*differing.values()) - plane["deleted"]))
    gone = {n for n in plane["deleted"] if not os.path.lexists(folder / n)}
    found = []
    for source in sources:
        theirs = trees.get(source["commit"], {})
        same = sum(
            n not in theirs if n in gone else n in working and working[n] == theirs.get(n) for n in differing.get(source["ref"], ())
        )
        if same and same * 2 >= len(plane["pending"]):
            found.append({key: source[key] for key in ("label", "ref", "main")} | {"same": same})
    # Sources list GitHub's main, then the local one, then tasks.
    return next((f for f in found if f["main"]), None) or max(found, key=lambda f: f["same"], default=None)


def mark_committed(planes: list[dict], root: Path, target: str, run: Callable[..., str]) -> None:
    """Add to each task where its uncommitted work may already be committed."""
    for plane in planes:
        plane["committed"] = None
    if not any(p["unsaved"] for p in planes):
        return
    sources = [
        {"label": label, "ref": ref, "commit": run(root, "rev-parse", "--verify", "--quiet", full), "folder": None, "main": True}
        for label, ref, full in (
            (f"{target} on GitHub", f"origin/{target}", f"refs/remotes/origin/{target}"),
            (f"{target} on your Mac", target, f"refs/heads/{target}"),
        )
    ] + [
        # A safe task may be deleted before the comparison; its commit stays on GitHub.
        {"label": p["name"], "ref": p["head"] if p["branch"] == "(no branch)" or p["safe"] else p["branch"], "commit": p["head"], "folder": p["folder"], "main": False}
        for p in planes
    ]
    trees = {commit: tree(run, root, commit) for commit in {s["commit"] for s in sources} if commit}
    for plane in planes:
        if plane["unsaved"]:
            plane["committed"] = committed_match(plane, sources, trees, run)


def source_match(plane: dict) -> dict | None:
    """A commit to compare with first: main always, a task only without an uncommitted copy."""
    found = plane.get("committed")
    return found if found and (found["main"] or not plane.get("copies")) else None


def copy_groups(planes: list[dict]) -> list[list[dict]]:
    """Uncommitted tasks, with possible copies of each other kept together."""
    by_folder = {p["folder"]: p for p in planes if p["unsaved"]}
    groups, seen = [], set()
    for folder in by_folder:
        waiting, members = [folder], []
        while waiting:
            current = waiting.pop(0)
            if current in seen or current not in by_folder:
                continue
            seen.add(current)
            members.append(by_folder[current])
            waiting.extend(c["folder"] for c in by_folder[current].get("copies", []))
        # Each folder that main already holds gets its own step, unless a copy of it does not.
        groups.extend([[m] for m in members] if all(map(source_match, members)) else [members] if members else [])
    return groups


def already_there(target: str) -> str:
    return f"already in {target} as a separate copy"


def matches(number: int) -> str:
    return "matches" if number == 1 else "match"


def uncommitted_status(plane: dict, owner: str = "") -> tuple[str, str]:
    """Icon and sentence for uncommitted work; owner is the task whose message covers it."""
    total = f"{count(plane['unsaved'])} not committed"
    match, copies = source_match(plane), plane.get("copies")
    if match:
        said = f". {match['same']} already {matches(match['same'])} {clean(match['label'])}"
    elif copies:
        best = max(copies, key=lambda c: c["same"])
        said = f". {best['same']} {matches(best['same'])} {clean(best['name'])}"
    else:
        return "\u270f\ufe0f", total
    return "\u26a0\ufe0f", total + said + (f". Use the message under {clean(owner)}" if owner else "")


def git_ref(match: dict) -> str:
    """A committed match as a chat should name it."""
    ref = clean(match["ref"])
    if match["main"] and ref.startswith("origin/"):
        return ref
    return f"commit {ref[:12]}" if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref) else f"branch {ref}"


def and_list(names: list[str]) -> str:
    return f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1 else names[0]


def short_message(group: list[dict]) -> str:
    """The map's message, for the group's first chat. Every other version is named."""
    folders = [clean(p["folder"]) for p in group[1:]]
    refs = list(dict.fromkeys(git_ref(p["committed"]) for p in group if source_match(p)))
    others = [*([f"those in {and_list(folders)}"] if folders else []), *([and_list(refs)] if refs else [])]
    if others:
        return f"Compare the uncommitted changes with {', and with '.join(others)}. Tell me which to keep. Don't change or commit anything yet."
    first = "creating a branch or committing" if group[0]["branch"] == "(no branch)" else "committing"
    return f"Show me the uncommitted changes. Ask before {first}, and don't discard any."


def folder_line(plane: dict) -> str:
    warning = f"<br>{TEMPORARY}" if plane["folder"].startswith(("/tmp/", "/private/tmp/")) else ""
    return f"<b>{escape(clean(plane['name']))}</b>, {count(plane['unsaved'])} not committed: <code>{escape(clean(plane['folder']))}</code>{warning}"


def extra_notes(group: list[dict], target: str, merge: bool = True) -> str:
    """Cautions for the prompt that depend on each task's state."""
    notes = ""
    for plane in group:
        place = f'"{clean(plane["name"])}"' if len(group) > 1 else "this task"
        if plane.get("nothing_to_add"):
            notes += f" The commits in {place} have nothing left to add to {target}, so only the uncommitted work matters."
        elif plane.get("already_in_main"):
            notes += f" The commits in {place} look {already_there(target)}, so check whether anything is left to add."
        if plane["branch"] == "(no branch)":
            notes += f" The folder for {place} is not on a branch, so ask me about creating one before committing."
    behind = [p for p in group if p["behind"] and merge]
    if behind and len(group) == 1:
        notes += f" After committing, merge the newest {target} into this branch, show me any conflicts and run the tests."
    elif behind:
        listed = ", ".join(f'"{clean(p["name"])}"' for p in behind)
        notes += f" After committing what I approve, if the branch is one of these ({listed}), merge the newest {target} into it, show me any conflicts and run the tests."
    return notes


def uncommitted_step(group: list[dict], before: str, message: str) -> Step:
    """The long message for the list, with a short one for the map."""
    many, name, chat = len(group) > 1, clean(group[0]["name"]), paste_title(group[0])
    place = "one of these folders" if many else "this folder"
    box = Box(CHAT, message, name, "Paste into any one of these chats" if many else "", chat)
    return Step(
        COMMIT, f"{before}<p>No chat? Open a new one in {place}.</p>", box, folder=group[0]["folder"],
        short=Box(CHAT, short_message(group), name, chat=chat), shared=tuple(p["folder"] for p in group[1:]),
    )


def commit_step(plane: dict, target: str) -> Step:
    message = (
        f'In the folder {clean(plane["folder"])}, show me the uncommitted changes for "{clean(plane["name"])}" and explain them in plain English. '
        "Say which files belong to this task, and ask me before committing. Then commit only this task's files. "
        "Do not discard any changes."
    )
    return uncommitted_step([plane], folder_line(plane), message + extra_notes([plane], target))


def committed_step(plane: dict, target: str) -> Step:
    match, name = source_match(plane), f'"{clean(plane["name"])}"'
    label, ref = clean(match["label"]), clean(match["ref"])
    total = count(plane["unsaved"], "changed file")
    message = (
        f"Uncommitted work for {name} in the folder {clean(plane['folder'])} may be a copy of work already committed on {label} (Git ref: {ref}). "
        "Compare the uncommitted files with that ref read-only and explain every difference in plain English. "
        "Explain what would be lost if either version were not kept, and recommend which to keep for each difference. "
        "Wait for my approval before changing anything. Do not discard or commit anything yet."
    )
    before = (
        f"<b>Compare {escape(f'{name} with {label}')} before committing.</b> It may be a copy: {match['same']} of {total} "
        f"{'is' if match['same'] == 1 else 'are'} identical.<p>{folder_line(plane)}</p>"
    )
    return uncommitted_step([plane], before, message + extra_notes([plane], target, merge=False))


def compare_step(group: list[dict], target: str) -> Step:
    places = "; ".join(f'"{clean(p["name"])}" in {clean(p["folder"])}' for p in group)
    names = compare_names(group)
    counts = "; ".join(
        f"{escape(clean(p['name']))} has {c['same']} of {count(p['unsaved'], 'changed file')} identical to {escape(clean(c['name']))}"
        for p in group for c in p["copies"]
    )
    message = (
        f"Uncommitted work in one of these folders may be a copy of another: {places}. "
        "Compare their uncommitted changes read-only and explain every difference in plain English. "
        "Do not assume one version is right. Recommend which to keep for each difference and why, "
        "then wait for my approval before changing anything. Do not discard any version."
    )
    found = [(p, p["committed"]) for p in group if source_match(p)]
    for plane, match in found:
        message += f' Also compare "{clean(plane["name"])}" with {clean(match["label"])} (Git ref: {clean(match["ref"])}), which has some of the same work.'
    if found:
        message += " Explain what would be lost if any version were not kept. Do not commit anything yet."
    folders = "<br>".join(map(folder_line, group))
    before = f"<b>Compare {escape(name_list(names))} before committing.</b> One may be a copy: {counts}.<p>{folders}</p>"
    return uncommitted_step(group, before, message + extra_notes(group, target, merge=not found))


def compare_names(group: list[dict]) -> list[str]:
    labels = [clean(p["committed"]["label"]) for p in group if source_match(p)]
    return [f'"{clean(p["name"])}"' for p in group] + list(dict.fromkeys(labels))


def name_list(names: list[str]) -> str:
    """'"A" with "B" and "C"'"""
    return f"{names[0]} with {', '.join(names[1:-1])}{' and ' if len(names) > 2 else ''}{names[-1]}"


def unsaved_headline(planes: list[dict]) -> str | None:
    """The next step for the first task with uncommitted work."""
    group = next(iter(copy_groups(planes)), None)
    if not group:
        return None
    if len(group) == 1 and not source_match(group[0]):
        return f'Commit the work in "{clean(group[0]["name"])}"'
    names = compare_names(group)
    if len(group) == 1:
        return f"Compare {name_list(names)} before committing"
    return f"Compare {name_list(names)} before committing {'either' if len(names) == 2 else 'any of them'}"


def to_check(data: dict) -> set[str]:
    """Branches the Clean up card already asks to check, so the same request is not shown twice."""
    return {entry.get("branch") for entry in (data.get("clean") or {}).get("check") or []}


def copied_commits(planes: list[dict], listed: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Tasks whose commits look like separate copies of the target's, with nothing else to do first."""
    # If a merge is known to change nothing, there is nothing to ask.
    return [
        p for p in planes
        if p.get("already_in_main") and p["branch"] not in listed and not any((p.get("nothing_to_add"), p["unsaved"], p["safe"]))
    ]


def copied_step(plane: dict, target: str, root: str) -> Step:
    folder, name, chat = root if plane["missing"] else plane["folder"], clean(plane["name"]), paste_title(plane)
    place = f'on "{clean(plane["branch"])}"' if plane["branch"] != "(no branch)" else f"in the folder {clean(folder)}"
    message = (
        f"The commits {place} look {already_there(target)}: same changes, different commits. "
        f"Compare them with {target}, read-only, and confirm whether nothing is left to add. Do not change anything."
    )
    before = (
        f"<b>{escape(name)}</b>: its commits are {escape(already_there(target))}."
        f"<p>No chat? Open a new one in this folder: <code>{escape(clean(folder))}</code></p>"
    )
    short = Box(CHAT, f"Is anything on this branch not in {target} yet? Don't change anything.", name, chat=chat)
    return Step(CHECK, before, Box(CHAT, message, name, chat=chat), folder=plane["folder"], short=None if plane["missing"] else short)


def steps(data: dict) -> list[Step]:
    """Steps for uncommitted work, then for commits already in the target."""
    target, planes = clean(data["target"]), data["planes"]
    found = [
        compare_step(group, target) if len(group) > 1
        else committed_step(group[0], target) if source_match(group[0])
        else commit_step(group[0], target)
        for group in copy_groups(planes)
    ]
    return [*found, *(copied_step(plane, target, data["root"]) for plane in copied_commits(planes, to_check(data)))]

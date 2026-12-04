"""Which ignored files in a worktree folder could not be made again. Read-only.

`git worktree remove` deletes ignored files without asking, so anything not clearly
regenerable counts as private.
"""

from __future__ import annotations

import os
import stat
import time
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Callable

from map_text import clean

# Only what a tool writes again by itself and nobody edits. Not here on purpose: dist, build, out,
# coverage, .cache and *.log (may be the only copy), .wrangler and the like (local databases),
# .vercel and .claude (settings).
MADE_FOLDERS = frozenset((
    "node_modules", ".next", ".nuxt", ".svelte-kit", ".vite", ".turbo", ".parcel-cache",
    "__pycache__", ".venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox",
))
MADE_FILES = (".DS_Store", "Thumbs.db", "*.pyc", "*.pyo", "*.tsbuildinfo", ".eslintcache", "next-env.d.ts")
WALK_LIMIT = 2000
WALK_SECONDS = 60
BARE = {"HEAD", "objects", "refs"}  # What a Git project without a .git folder holds.
COMPARE_BYTES = 50_000_000
CHUNK = 1 << 20
SHOWN = 3

Git = Callable[..., "str | None"]


def same_file(left: Path, right: Path) -> bool:
    """Both regular files, with exactly the same bytes."""
    try:
        one, two = left.lstat(), right.lstat()
        if not (stat.S_ISREG(one.st_mode) and stat.S_ISREG(two.st_mode)) or one.st_size != two.st_size or one.st_size > COMPARE_BYTES:
            return False
        with left.open("rb") as a, right.open("rb") as b:
            while True:
                first, second = a.read(CHUNK), b.read(CHUNK)
                if first != second:
                    return False
                if not first:
                    return True
    except OSError:
        return False


def kept_in_main(folder: Path, main: Path, path: Path) -> bool:
    """The main folder has its own copy, not a link that may lead back here."""
    twin = main / path.relative_to(folder)
    try:
        real = os.path.realpath(twin.parent) == os.path.join(os.path.realpath(main), *path.parent.relative_to(folder).parts)
    except (OSError, ValueError):
        return False
    return real and folder != main and same_file(path, twin)


def replaceable(folder: Path, main: Path, path: Path) -> bool:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return True  # Only the link goes; what it points to stays.
    if not stat.S_ISREG(mode):
        return False
    return any(fnmatchcase(path.name, pattern) for pattern in MADE_FILES) or kept_in_main(folder, main, path)


def folder_replaceable(folder: Path, main: Path, start: Path) -> bool:
    """Everything below start is replaceable. False when there is too much to tell."""
    waiting, seen = [start], 0
    while waiting:
        here = waiting.pop()
        with os.scandir(here) as found:
            for entry in found:
                seen += 1
                if seen > WALK_LIMIT or entry.name.casefold() == ".git":
                    return False
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in MADE_FOLDERS:
                        waiting.append(Path(entry.path))
                elif not replaceable(folder, main, Path(entry.path)):
                    return False
    return True


def nested_project(folder: Path, own_allowed: bool = True) -> str | None:
    """The first Git project inside the folder, however deep, or "". None if the walk could not finish.

    Its commits may exist nowhere else. Links are not followed, because only the link would go.
    """
    give_up = time.monotonic() + WALK_SECONDS
    waiting = [str(folder)]
    try:
        while waiting:
            here = waiting.pop()
            if time.monotonic() > give_up:
                return None
            with os.scandir(here) as found:
                entries = list(found)
            names = {entry.name for entry in entries}
            own = (here != str(folder) or not own_allowed) and any(name.casefold() == ".git" for name in names)
            if own or BARE <= names:
                return os.path.relpath(here, folder)
            waiting.extend(entry.path for entry in entries if entry.is_dir(follow_symlinks=False))
    except (OSError, ValueError):
        return None
    return ""


def nested_reason(found: str | None) -> str:
    if found is None:
        return "I couldn't look through all of its folder"
    return f"It has a separate Git project inside ({clean(found)})" if found else ""


def listed(output: str) -> list[str]:
    """Git's entries, without those inside a folder that is listed too."""
    entries = [entry for entry in output.split("\0") if entry]
    outer = {entry for entry in entries if entry.endswith("/")}

    def covered(entry: str) -> bool:
        parts = entry.rstrip("/").split("/")
        return any("/".join(parts[:size]) + "/" in outer for size in range(1, len(parts)))

    return [entry for entry in entries if not covered(entry)]


def made_by_tool(folder: Path, main: Path, entry: str, everything: frozenset[str]) -> bool:
    """A regenerable folder that is itself ignored, so nothing in it was ever meant to be kept."""
    start = folder / entry
    if start.name not in MADE_FOLDERS or start.is_symlink():
        return False
    # Git also lists the contents when only they are ignored, such as .next/.env. Caches that
    # ignore themselves with their own .gitignore look the same, but hold that file.
    inside = any(other != entry and other.startswith(entry) for other in everything)
    return not inside or f"{entry}.gitignore" in everything


def whole_dist(git: Git, folder: Path, entry: str, everything: frozenset[str]) -> bool:
    """A real folder called dist that Git ignores as a whole, with nothing saved in Git inside it."""
    path = folder / entry
    if path.name != "dist" or not stat.S_ISDIR(path.lstat().st_mode) or any("\ud800" <= c <= "\udfff" for c in entry):
        return False
    if any(other != entry and other.startswith(entry) for other in everything):
        return False  # Git looked inside, so only some of its contents are ignored.
    ignored = git(folder, "check-ignore", "-q", "--", f"./{entry}") is not None
    return ignored and git(folder, "ls-files", "-z", "--", f":(icase){entry}") == ""


def private_files(git: Git, folder: Path, main: Path) -> list[str] | None:
    """Ignored files and folders that would be lost. None if that cannot be known."""
    found = sort_ignored(git, folder, main)
    return None if found is None else found[0]


def sort_ignored(git: Git, folder: Path, main: Path) -> tuple[list[str], list[str]] | None:
    """(what would be lost, dist folders that can go to the Trash). None if that cannot be known."""
    output = git(folder, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z")
    if output is None:
        return None
    everything = frozenset(output.split("\0"))
    try:
        entries = listed(output)
        dists = [entry for entry in entries if entry.endswith("/") and whole_dist(git, folder, entry, everything)]
        return sorted(
            entry.rstrip("/") for entry in entries
            if entry not in dists and not (
                (made_by_tool(folder, main, entry, everything) or folder_replaceable(folder, main, folder / entry))
                if entry.endswith("/") else replaceable(folder, main, folder / entry)
            )
        ), sorted(entry.rstrip("/") for entry in dists)
    except (OSError, ValueError):
        return None


def private_reason(found: list[str] | None) -> str:
    if found is None:
        return "I couldn't check its folder for private files"
    if not found:
        return ""
    more = f" and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    return f"It has files Git ignores ({', '.join(clean(name) for name in found[:SHOWN])}{more})"

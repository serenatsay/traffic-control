"""Move a worktree's ignored dist folders to the Trash. Never deletes anything for good."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Callable

from clean_files import nested_project, nested_reason, sort_ignored
from map_text import clean

# Comes with macOS 15 and later. It asks the system to move the item, which picks a free name
# in the Trash and gives an error, rather than deleting, where there is no Trash.
TOOL = "/usr/bin/trash"
PLATFORM = sys.platform
SECONDS = 300
NO_TRASH = "I can't move its dist folder to the Trash on this computer"
CHANGED = "Its dist folder changed while I was checking"


class TrashError(Exception):
    """A folder is not, or may not be, safely in the Trash."""


def home_device() -> int:
    """The disk that the user's own Trash is on."""
    import pwd  # Not on Windows, where this is never reached.

    return os.stat(pwd.getpwuid(os.getuid()).pw_dir).st_dev


def supported(path: Path) -> bool:
    """Only the disk with the user's own Trash: other disks may have none."""
    try:
        return PLATFORM == "darwin" and os.access(TOOL, os.X_OK) and path.lstat().st_dev == home_device()
    except (OSError, KeyError):
        return False


def folders(git: Callable[..., "str | None"], folder: Path, main: Path) -> tuple[str, list[str]]:
    """(why not, or "", and the dist folders to move)."""
    found = sort_ignored(git, folder, main)
    if found is None:
        return "I couldn't check its folder for private files", []
    if not all(supported(folder / name) for name in found[1]):
        return NO_TRASH, []
    return "", found[1]


def check(folder: Path, name: str) -> Path:
    """One last look right before the move."""
    path = folder / name
    try:
        real = os.path.realpath(path.parent) == os.path.join(os.path.realpath(folder), *Path(name).parent.parts)
        fine = real and path.name == "dist" and stat.S_ISDIR(path.lstat().st_mode)
    except (OSError, ValueError):
        fine = False
    if not fine or not supported(path):
        raise TrashError(CHANGED)
    problem = nested_reason(nested_project(path, own_allowed=False))
    if problem:
        raise TrashError(problem)
    return path


def send(path: Path) -> str | None:
    """Move one folder to the Trash. Returns where it is now, if that is known."""
    try:
        result = subprocess.run(
            [TOOL, "-s", "-v", str(path)], capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
            stdin=subprocess.DEVNULL, timeout=SECONDS, check=False,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise TrashError(f"The Trash did not answer ({type(exc).__name__})") from exc
    said = re.search(r'Moved ".*" to "(/.*)"\s*\Z', result.stdout + result.stderr, re.DOTALL)
    # Something else may have made the folder again after a real move. The caller stops on that.
    moved = said is not None and os.path.lexists(said[1])
    if result.returncode or (os.path.lexists(path) and not moved):
        raise TrashError(f"I could not move it to the Trash: {clean(result.stderr or result.stdout) or 'no reason given'}")
    if said is None:
        return None
    try:
        os.lstat(said[1])
    except FileNotFoundError as exc:
        raise TrashError("I could not confirm that it is in the Trash") from exc
    except OSError:
        pass  # macOS may not let this program look inside the Trash.
    return said[1].encode("utf-8", "replace").decode("utf-8")


def move(folder: Path, names: list[str], done: list[dict]) -> None:
    """Move each folder, noting in done every one that has gone, even if a later step fails."""
    for name in names:
        path = check(folder, name)
        try:
            now = send(path)
        except TrashError as exc:
            if not os.path.lexists(path):
                done.append({"path": name, "now": None})
            raise TrashError(f"{exc} ({clean(name)})") from exc
        done.append({"path": name, "now": now})
        if os.path.lexists(path):
            raise TrashError(f"{CHANGED} ({clean(name)})")


def preview_lines(names: list[str]) -> list[str]:
    return [f"  Its `{clean(name)}` folder goes to the Trash" for name in names]


def result_lines(trashed: list[dict]) -> list[str]:
    if not trashed:
        return []
    said = "Its dist folder is" if len(trashed) == 1 else "Its dist folders are"
    return [f"  {said} in the Trash until you empty it.", *(f"  {clean(t['path'])} is now {clean(t['now']) if t['now'] else 'in the Trash'}" for t in trashed)]


def failure_lines(trashed: list[dict]) -> list[str]:
    if not trashed:
        return []
    return ["Already moved to the Trash:", *result_lines(trashed), "  To restore, use Put Back in the Trash or build the project again."]

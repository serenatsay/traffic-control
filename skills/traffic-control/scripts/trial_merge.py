"""Whether merging a branch would change nothing. Tried out of the way, so the project is never changed."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

SECONDS = 20


def git(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--no-optional-locks", "-c", "merge.renormalize=false", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", timeout=SECONDS, check=False,
        # Never download missing pieces of a partial copy.
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", **(env or {})},
    )


def no_custom_drivers(root: Path) -> bool:
    """A project's own merge program would be run, and could hide changes. Git says 1 when there are none."""
    return git(root, "config", "--get-regexp", r"^merge\..*\.driver$").returncode == 1


def quoted(path: str) -> str:
    """A path as Git reads it in a list, whatever is in it."""
    escaped = path.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def scratch(objects: str, folder: str) -> dict[str, str]:
    """Settings that make Git read the project's objects but write new ones in folder."""
    earlier = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
    places = [quoted(objects), *([earlier] if earlier else [])]
    return {"GIT_OBJECT_DIRECTORY": folder, "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.pathsep.join(places)}


def adds_nothing(root: Path, base_ref: str, head: str) -> bool:
    """True only if Git is sure that merging head would leave every file in base as it is. If unsure, no."""
    if not base_ref or not head:
        return False
    try:
        known = git(
            root, "rev-parse", "--path-format=absolute", "--git-path", "objects", f"{base_ref}^{{commit}}", f"{base_ref}^{{tree}}",
        )
        if known.returncode or not no_custom_drivers(root):
            return False
        objects, base, tree = known.stdout.removesuffix("\n").rsplit("\n", 2)
        with tempfile.TemporaryDirectory(prefix="traffic-control-merge-") as folder:
            merged = git(root, "merge-tree", "--write-tree", base, head, env=scratch(objects, folder))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return merged.returncode == 0 and merged.stdout.partition("\n")[0] == tree

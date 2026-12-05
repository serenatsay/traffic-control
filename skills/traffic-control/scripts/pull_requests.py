"""Pull request numbers for the map, read from GitHub with the user's gh login. Read-only."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import live_site

TIMEOUT = 15
LIMIT = 200
FIELDS = "number,headRefName,headRefOid,state,url,updatedAt,isCrossRepository"


def github_repo(root: Path) -> str | None:
    """owner/name when origin is on github.com, else None."""
    return live_site._repo(root)


def _valid(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("number"), int)
        and isinstance(entry.get("headRefName"), str)
        and isinstance(entry.get("state"), str)
        and isinstance(entry.get("url"), str)
        and not entry.get("isCrossRepository")
    )


def by_branch(entries: list) -> dict[str, dict]:
    """Each branch's pull request: an open one if there is one, else the most recently updated."""
    found: dict[str, dict] = {}
    for entry in filter(_valid, entries):
        branch, best = entry["headRefName"], found.get(entry["headRefName"])
        rank = (entry["state"] == "OPEN", str(entry.get("updatedAt", "")))
        if best is None or rank > best["rank"]:
            found = {**found, branch: {"rank": rank, "entry": entry}}
    return {
        branch: {
            "number": pick["entry"]["number"], "state": pick["entry"]["state"].lower(), "url": pick["entry"]["url"],
            "head": str(pick["entry"].get("headRefOid") or ""),
        }
        for branch, pick in found.items()
    }


def fetch(root: Path) -> dict[str, dict] | None:
    """Pull requests by branch name, or None if GitHub could not be asked."""
    repo = github_repo(root)
    if not repo:
        return None
    command = ["gh", "pr", "list", "--repo", repo, "--state", "all", "--limit", str(LIMIT), "--json", FIELDS]
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=TIMEOUT,
                                check=False, env={**os.environ, "GH_PROMPT_DISABLED": "1"})
        entries = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return by_branch(entries) if isinstance(entries, list) else None

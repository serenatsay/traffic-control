"""Codex chats found by the folder they work in, from Codex's own list.

Nothing is ever written. Only a chat's ID, folder and archived flag are read, and helper
chats do not count. What people typed is never fetched.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterable, NamedTuple

from chat_names import codex_home, newest_state, threads_table
from clean_check import fold

ROWS = 50_000  # More chats than this is treated as unreadable, never as a partial answer.
NEEDED = frozenset(("id", "cwd", "thread_source", "source"))
# One-time runs, helpers and reviews are not chats. Anything not known to be one of these counts.
CHATS = (
    "coalesce(thread_source, '') NOT IN ('subagent', 'guardian_review') AND coalesce(source, '') <> 'exec'"
    " AND coalesce(source, '') NOT LIKE '{\"subagent\"%'"
)


class Found(NamedTuple):
    id: str
    archived: bool | None  # None if that is unknown.


class UnknownLayout(OSError):
    """Codex's list does not have what is needed."""


def same_folder(one: str, other: str) -> bool:
    try:
        return one == other or os.path.samefile(one, other)
    except OSError:
        return False


class Matcher:
    """Finds which of these folders a chat's folder is. Never one inside or above it."""

    def __init__(self, folders: Iterable[str]) -> None:
        self.by_name: dict[str, list[tuple[str, str]]] = {}
        for folder in folders:
            real = os.path.realpath(folder)
            self.by_name.setdefault(fold(real), []).append((real, folder))
        self.known: dict[str, str | None] = {}

    def match(self, cwd: object) -> str | None:
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\0" in cwd:
            return None
        if cwd not in self.known:
            real = os.path.realpath(cwd)
            near = self.by_name.get(fold(real), [])
            self.known[cwd] = next((folder for other, folder in near if same_folder(real, other)), None)
        return self.known[cwd]


def read_folders(path: Path, folders: Iterable[str]) -> dict[str, list[Found]]:
    """The chats in each folder, oldest first."""
    with threads_table(path) as (database, columns):
        if not NEEDED <= columns:
            raise UnknownLayout("Codex's chat list has changed")
        database.text_factory = lambda raw: raw.decode("utf-8", "surrogateescape")
        # These names are fixed, so nothing from outside reaches the SQL text.
        archived = "archived" if "archived" in columns else "NULL"
        rows = database.execute(
            f"SELECT id, cwd, {archived} FROM threads WHERE {CHATS} LIMIT ?", (ROWS + 1,),
        ).fetchall()
    if len(rows) > ROWS:
        raise OSError("Codex's chat list is too long")
    matcher = Matcher(folders)
    flags = {0: False, 1: True}
    found: dict[str, list[Found]] = {}
    # Codex's IDs begin with the time they were made. Unlike the last use, that order never changes.
    for chat, cwd, archived_flag in sorted(rows, key=lambda row: str(row[0])):
        folder = matcher.match(cwd)
        if folder is not None:
            flag = flags.get(archived_flag) if isinstance(archived_flag, int) else None
            found.setdefault(folder, []).append(Found(str(chat), flag))
    return found


class ChatFolders:
    """Remembers the last answer, so a live map does not flicker when Codex is busy."""

    def __init__(self, codex: Path | None = None) -> None:
        self.codex = codex or codex_home()
        self.last: dict[str, list[Found]] = {}

    def find(self, folders: Iterable[str]) -> tuple[dict[str, list[Found]], bool]:
        """(each folder's chats, whether Codex's list could not be read just now)."""
        wanted = [folder for folder in folders if os.path.isdir(folder)]
        if not wanted:
            return {}, False
        unread = False
        try:
            self.last = self.read(wanted)
        except UnknownLayout:
            self.last, unread = {}, True
        except Exception as exc:  # A chat is never worth losing the map. The message could hold private text.
            unread = True
            if not isinstance(exc, (OSError, ImportError)):
                print(f"Could not read Codex's chat list ({type(exc).__name__}).", file=sys.stderr, flush=True)
        return {folder: self.last[folder] for folder in wanted if folder in self.last}, unread

    def read(self, folders: list[str]) -> dict[str, list[Found]]:
        state = newest_state(self.codex)
        if state:
            return read_folders(state, folders)
        try:
            os.scandir(self.codex).close()
        except (FileNotFoundError, NotADirectoryError):
            pass  # No Codex here. Any other failure means its list may exist.
        return {}


_FOLDERS: ChatFolders | None = None


def find(folders: Iterable[str]) -> tuple[dict[str, list[Found]], bool]:
    """Chats in these folders, sharing one memory for as long as the program runs."""
    global _FOLDERS
    _FOLDERS = _FOLDERS or ChatFolders()
    return _FOLDERS.find(folders)


def with_found(shown: list[dict], saved: list[dict[str, str]], found: list[Found], names: dict) -> list[dict]:
    """A branch's linked chats as the map shows them, with the found ones before them."""
    linked = {chat["id"] for chat in saved if chat["app"] == "codex"}
    new = [chat for chat in found if chat.id not in linked]
    # An archived chat is only worth showing when there is nothing better.
    others = bool(shown) or any(not chat.archived for chat in new)
    kept = [chat for chat in new if not (chat.archived and others)]
    entries = [
        {"app": "codex", "title": names.get(("codex", chat.id), ("", None))[0], "archived": chat.archived, "found": True} for chat in kept
    ]
    return [*entries, *shown]

"""Names of chats, read from the Codex and Claude apps' own files.

Nothing is ever written. Only a chat's ID, name and archived flag are kept, and any failure
just means the name is not known.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from chat_links import valid
from map_text import clean, clip

TITLE_LENGTH = 120
INDEX_BYTES = 4_000_000
SESSION_BYTES = 5_000_000
TAIL_BYTES = 256_000
SECONDS = 1.0  # How long reading Claude's chat list may take before carrying on next time.
LOCK_SECONDS = 0.2
SESSION_ID = re.compile(rb'"cliSessionId"\s*:\s*"([0-9a-f-]{36})"')
UNKNOWN: tuple[str, bool | None] = ("", None)


def tidy(title: Any) -> str:
    return clip(clean(title[:10_000]), TITLE_LENGTH) if isinstance(title, str) else ""


def read_end(path: Path, limit: int) -> tuple[bytes, bool]:
    """Up to limit bytes from the end of a regular file, and whether that is all of it."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with open(path, "rb", opener=lambda p, _: os.open(p, flags)) as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        start = max(0, info.st_size - limit)
        file.seek(start)
        return file.read(limit), start == 0


def rows(path: Path, limit: int, needle: bytes) -> Iterator[dict]:
    """JSON objects from a file's last lines that contain needle, newest first."""
    data, whole = read_end(path, limit)
    for line in reversed(data.split(b"\n")[0 if whole else 1:]):
        if needle in line:
            found = parse(line)
            if isinstance(found, dict):
                yield found


def parse(data: bytes) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return None


def unchanged_key(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_mtime_ns, info.st_size, info.st_ino


def entries(folder: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as found:
            return list(found)
    except OSError:
        return []


def folders(folder: Path) -> list[Path]:
    return [Path(e.path) for e in entries(folder) if e.is_dir(follow_symlinks=False)]


def newest_state(codex: Path) -> Path | None:
    """Codex's newest state_<number>.sqlite."""
    found = [(int(m[1]), e.name) for e in entries(codex) if (m := re.fullmatch(r"state_([0-9]{1,9})\.sqlite", e.name)) and e.is_file()]
    return codex / max(found)[1] if found else None


def codex_home(home: Path | None = None) -> Path:
    return Path(os.environ.get("CODEX_HOME") or (home or Path.home()) / ".codex")


@contextmanager
def threads_table(path: Path) -> Iterator[tuple[Any, set[str]]]:
    """Codex's list of chats, opened for a short look that changes nothing, and its column names."""
    import sqlite3

    with path.open("rb") as file:
        header = file.read(20)
    log = path.with_name(path.name + "-wal")
    # A plain read-only open still creates or changes the files beside a database like this one.
    options = "" if header[18:19] != b"\x02" else "&readonly_shm=1" if log.exists() else "&immutable=1"
    give_up = time.monotonic() + SECONDS
    try:
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro{options}", uri=True, timeout=LOCK_SECONDS)) as database:
            database.set_progress_handler(lambda: time.monotonic() > give_up, 10_000)
            yield database, {row[1] for row in database.execute("PRAGMA table_info(threads)")}
    except sqlite3.Error as exc:
        raise OSError("Codex's chat list could not be read") from exc


def read_threads(path: Path, wanted: list[str]) -> dict[str, tuple[str, bool | None]]:
    """Names and archived flags. Never title or first_user_message, which hold what people typed."""
    with threads_table(path) as (database, columns):
        if "id" not in columns:
            return {}
        # These names are fixed, so nothing from outside reaches the SQL text.
        name = "substr(name, 1, 1000)" if "name" in columns else "NULL"
        archived = "archived" if "archived" in columns else "NULL"
        query = f"SELECT {name}, {archived} FROM threads WHERE id = ?"
        found = {chat: database.execute(query, (chat,)).fetchone() for chat in wanted}
    flags: dict[Any, bool] = {0: False, 1: True}
    return {
        chat: (tidy(row[0]), flags.get(row[1]) if isinstance(row[1], int) else None) for chat, row in found.items() if row
    }


class ChatNames:
    """Looks names up, remembering unchanged files so a live map stays quick."""

    def __init__(self, home: Path | None = None, codex: Path | None = None) -> None:
        self.home = home or Path.home()
        self.codex = codex or codex_home(self.home)
        self.threads: dict[str, tuple[str, bool | None]] = {}
        self.seen: dict[str, tuple[tuple, frozenset[str]]] = {}  # Each session file's chat IDs.
        self.sessions: dict[str, tuple[tuple, str, str, bool | None]] = {}  # Linked chats only.
        self.transcripts: dict[str, tuple[tuple, str]] = {}

    def lookup(self, chats: Iterable[tuple[str, str]]) -> dict[tuple[str, str], tuple[str, bool | None]]:
        """(name, archived) for each (app, ID): "" if there is no name, None if archiving is unknown."""
        chats = list(dict.fromkeys(chats))
        found = {chat: UNKNOWN for chat in chats}
        for app, read in (("codex", self.codex_chats), ("claude", self.claude_chats)):
            wanted = [chat for kind, chat in chats if kind == app and valid(app, chat)]
            try:
                named = read(wanted) if wanted else {}
            except Exception as exc:  # A name is never worth losing the map. The message could hold private text.
                print(f"Could not read {app} chat names ({type(exc).__name__}).", file=sys.stderr, flush=True)
                named = {}
            found = {**found, **{(app, chat): value for chat, value in named.items()}}
        return found

    def codex_chats(self, wanted: list[str]) -> dict[str, tuple[str, bool | None]]:
        named = self.codex_index(wanted)
        state = newest_state(self.codex)
        try:
            self.threads = read_threads(state, wanted) if state else {}
        except (OSError, ImportError):
            pass  # Busy or unreadable just now: keep the last answer, so the page does not flicker.
        return {chat: (named.get(chat) or name, archived) for chat in wanted for name, archived in [self.threads.get(chat, UNKNOWN)]}

    def codex_index(self, wanted: list[str]) -> dict[str, str]:
        missing, named = set(wanted), {}
        try:
            for row in rows(self.codex / "session_index.jsonl", INDEX_BYTES, b'"thread_name"'):
                chat, title = row.get("id"), tidy(row.get("thread_name"))
                if isinstance(chat, str) and chat in missing and title:
                    missing, named = missing - {chat}, {**named, chat: title}
                if not missing:
                    break
        except OSError:
            pass  # No list, or not readable: the database may still know.
        return named

    def claude_chats(self, wanted: list[str]) -> dict[str, tuple[str, bool | None]]:
        self.scan_sessions(set(wanted))
        newest = {chat: (title, archived) for _, chat, title, archived in sorted(self.sessions.values(), key=lambda s: s[0])}
        return {
            chat: (title or self.transcript_title(chat), archived)
            for chat in wanted for title, archived in [newest.get(chat, UNKNOWN)]
        }

    def scan_sessions(self, wanted: set[str]) -> None:
        """Read new and changed session files, newest first, for a limited time."""
        base = self.home / "Library/Application Support/Claude/claude-code-sessions"
        files = []
        for entry in (e for account in folders(base) for folder in folders(account) for e in entries(folder)):
            if entry.name.startswith("local_") and entry.name.endswith(".json"):
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_size <= SESSION_BYTES:
                    files.append((unchanged_key(info), entry.path))
        there = {path for _, path in files}
        self.seen = {path: value for path, value in self.seen.items() if path in there}
        self.sessions = {path: value for path, value in self.sessions.items() if path in there and value[1] in wanted}
        give_up = time.monotonic() + SECONDS
        for key, path in sorted(files, reverse=True):
            if self.session_known(path, key, wanted):
                continue
            self.read_session(path, key, wanted)
            if time.monotonic() > give_up:
                break  # At least one file is read each time, so this always gets to the end.

    def session_known(self, path: str, key: tuple, wanted: set[str]) -> bool:
        seen = self.seen.get(path)
        if not seen or seen[0] != key:
            return False
        return not seen[1] & wanted or self.sessions.get(path, (None,))[0] == key

    def read_session(self, path: str, key: tuple, wanted: set[str]) -> None:
        try:
            data, _ = read_end(Path(path), SESSION_BYTES)
        except OSError:
            return
        ids = frozenset(match.decode() for match in SESSION_ID.findall(data))
        record = parse(data) if ids & wanted else None
        chat = record.get("cliSessionId") if isinstance(record, dict) else None
        # A half-written file is worth another look; one that parsed is settled until it changes.
        self.seen[path] = (key, ids if record is None or chat in wanted else frozenset())
        if isinstance(chat, str) and chat in wanted:
            archived = record.get("isArchived")
            self.sessions[path] = (key, chat, tidy(record.get("title")), archived if isinstance(archived, bool) else None)
        else:
            self.sessions.pop(path, None)

    def transcript_title(self, chat: str) -> str:
        """The name given to a chat that only ever ran in the terminal."""
        for folder in folders(self.home / ".claude/projects"):
            path = folder / f"{chat}.jsonl"
            try:
                key = (str(path), *unchanged_key(path.lstat()))
                if self.transcripts.get(chat, (None,))[0] == key:
                    return self.transcripts[chat][1]
                title = next((t for row in rows(path, TAIL_BYTES, b'"custom-title"') if (t := custom_title(row, chat))), "")
            except OSError:
                continue
            kept = self.transcripts.get(chat)
            if not title and kept and kept[0][0] == str(path):
                title = kept[1]  # The name has only scrolled out of the part that is read.
            self.transcripts[chat] = (key, title)
            return title
        return ""


def custom_title(row: dict, chat: str) -> str:
    return tidy(row.get("customTitle")) if row.get("type") == "custom-title" and row.get("sessionId", chat) == chat else ""


_NAMES: ChatNames | None = None


def lookup(chats: Iterable[tuple[str, str]]) -> dict[tuple[str, str], tuple[str, bool | None]]:
    """Names for these chats, sharing one memory for as long as the program runs."""
    global _NAMES
    chats = list(chats)
    if not chats:
        return {}
    _NAMES = _NAMES or ChatNames()
    return _NAMES.lookup(chats)


def named(chats: list[dict[str, str]], names: dict[tuple[str, str], tuple[str, bool | None]]) -> list[dict]:
    """A branch's links as the map needs them: no IDs."""
    found = [(chat["app"], *names.get((chat["app"], chat["id"]), UNKNOWN)) for chat in chats]
    return [{"app": app, "title": title, "archived": archived} for app, title, archived in found]

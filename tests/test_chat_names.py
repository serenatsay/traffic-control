"""Tests for finding the names of linked chats. Every file here is in a temporary home."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import chat_names  # noqa: E402

ONE, TWO = "01a23cf4-0000-71b3-9834-a8bb2c5e0001", "01a23cf4-0000-71b3-9834-a8bb2c5e0002"
SECRET = "private first message"


class HomeCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.codex = self.home / ".codex"
        self.codex.mkdir()
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.names = chat_names.ChatNames(self.home, self.codex)

    def find(self, app: str, chat: str = ONE) -> tuple:
        return self.names.lookup([(app, chat)])[(app, chat)]

    def index(self, *rows: object) -> None:
        text = "".join((row if isinstance(row, str) else json.dumps(row)) + "\n" for row in rows)
        (self.codex / "session_index.jsonl").write_text(text, encoding="utf-8")

    def state(self, number: int = 5, columns: str = "id, name, title, first_user_message, archived", rows: tuple = ()) -> Path:
        path = self.codex / f"state_{number}.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as database:
            database.execute(f"CREATE TABLE threads ({columns})")
            for row in rows:
                database.execute(f"INSERT INTO threads VALUES ({','.join('?' * len(row))})", row)
            database.commit()
        return path

    def session(self, name: str, text: str | None = None, **extra) -> Path:
        path = self.home / "Library/Application Support/Claude/claude-code-sessions/a/b" / f"local_{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text is not None else json.dumps({"cliSessionId": ONE, "title": "Name", "isArchived": False, **extra}))
        return path

    def transcript(self, *rows: str) -> Path:
        path = self.home / ".claude/projects/p" / f"{ONE}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"{row}\n" for row in rows))
        return path


class CodexTests(HomeCase):
    def test_last_index_line_wins(self) -> None:
        self.index({"id": ONE, "thread_name": "Old"}, {"id": TWO, "thread_name": "Other"}, {"id": ONE, "thread_name": "New"})
        self.assertEqual(self.find("codex"), ("New", None))

    def test_nothing_there(self) -> None:
        self.assertEqual(self.find("codex"), ("", None))
        self.assertEqual(chat_names.ChatNames(self.home / "gone", self.home / "gone").lookup([("codex", ONE), ("claude", ONE)]),
                         {("codex", ONE): ("", None), ("claude", ONE): ("", None)})

    def test_malformed_index_lines_are_skipped(self) -> None:
        self.index({"id": ONE, "thread_name": "Good"}, f'{{"id": "{ONE}", "thread', json.dumps([ONE]), {"id": ONE, "thread_name": 7},
                   {"id": ONE}, {"id": ONE, "thread_name": " ‮ "}, f'{"[" * 100000}"{ONE}"')
        self.assertEqual(self.find("codex")[0], "Good")
        (self.codex / "session_index.jsonl").write_bytes(b"\xff\xfe" + ONE.encode() + b"\n")
        self.assertEqual(self.find("codex")[0], "")

    def test_only_the_end_of_a_huge_index_is_read(self) -> None:
        self.index({"id": ONE, "thread_name": "Too far back"}, "x" * 4000, {"id": TWO, "thread_name": "Near"})
        with mock.patch.object(chat_names, "INDEX_BYTES", 2000):
            self.assertEqual(self.find("codex")[0], "")
            self.assertEqual(self.find("codex", TWO)[0], "Near")

    def test_archived_and_fallback_name_come_from_the_newest_database(self) -> None:
        self.state(9, rows=((ONE, "Stale", "", "", 0),))
        self.state(10, rows=((ONE, "Named", SECRET, SECRET, 1),))
        self.assertEqual(self.find("codex"), ("Named", True))
        self.index({"id": ONE, "thread_name": "Index wins"})
        self.assertEqual(self.find("codex"), ("Index wins", True))

    def test_first_message_is_never_used(self) -> None:
        self.state(rows=((ONE, None, SECRET, SECRET, 0),))
        self.assertEqual(self.find("codex"), ("", False))

    def test_changed_schemas(self) -> None:
        for columns, row, expected in (
            ("id, title, archived", (ONE, SECRET, 1), ("", True)),
            ("id, name", (ONE, "Only a name"), ("Only a name", None)),
            ("id, name, archived", (ONE, b"bytes", "yes"), ("", None)),
            ("key, name", (ONE, "x"), ("", None)),
        ):
            with self.subTest(columns):
                self.state(rows=(row,), columns=columns)
                self.assertEqual(self.find("codex"), expected)
                (self.codex / "state_5.sqlite").unlink()

    def test_no_threads_table_and_not_a_database(self) -> None:
        with contextlib.closing(sqlite3.connect(self.codex / "state_5.sqlite")) as database:
            database.execute("CREATE TABLE other (id)")
        self.assertEqual(self.find("codex"), ("", None))
        (self.codex / "state_6.sqlite").write_text(SECRET)
        self.index({"id": ONE, "thread_name": "Still named"})
        self.assertEqual(self.find("codex"), ("Still named", None))

    def test_locked_database_is_quick_and_keeps_the_last_answer(self) -> None:
        path = self.state(rows=((ONE, "Named", "", "", 1),))
        self.assertEqual(self.find("codex"), ("Named", True))
        with contextlib.closing(sqlite3.connect(path)) as database:
            database.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            self.assertEqual(self.find("codex"), ("Named", True))
            fresh = chat_names.ChatNames(self.home, self.codex)
            fresh.lookup([("codex", ONE)])
            self.assertLess(time.monotonic() - started, 2)

    def test_database_in_use_is_read_without_touching_the_folder(self) -> None:
        path = self.codex / "state_5.sqlite"
        # Another process, as Codex is: SQLite shares its memory file within one process.
        script = (
            "import sqlite3, sys; w = sqlite3.connect(sys.argv[1]); w.execute('PRAGMA journal_mode=WAL');"
            "w.execute('CREATE TABLE threads (id, name, archived)'); w.execute(\"INSERT INTO threads VALUES (?, 'In the log', 1)\", (sys.argv[2],));"
            "w.commit(); print(flush=True); sys.stdin.read(); w.close()"
        )
        with subprocess.Popen([sys.executable, "-c", script, str(path), ONE], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
            writer.stdout.readline()
            before = self.snapshot()
            self.assertEqual(len(before), 3)
            self.assertEqual(self.find("codex"), ("In the log", True))
            self.assertEqual(self.snapshot(), before)
            writer.communicate(b"")
        before = self.snapshot()
        self.assertEqual(list(before), [path.name])
        self.assertEqual(self.find("codex"), ("In the log", True))
        self.assertEqual(self.snapshot(), before)

    def snapshot(self) -> dict:
        return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.codex.iterdir()}

    def test_odd_folder_names_and_links(self) -> None:
        odd = self.home / "a?b#c%20d"
        odd.mkdir()
        self.codex = odd
        self.state(rows=((ONE, "Odd", "", "", 0),))
        self.assertEqual(chat_names.ChatNames(self.home, odd).lookup([("codex", ONE)])[("codex", ONE)], ("Odd", False))
        os.mkfifo(odd / "session_index.jsonl")
        self.assertEqual(chat_names.ChatNames(self.home, odd).lookup([("codex", ONE)])[("codex", ONE)], ("Odd", False))

    def test_codex_home_is_used(self) -> None:
        other = self.home / "elsewhere"
        other.mkdir()
        (other / "session_index.jsonl").write_text(json.dumps({"id": ONE, "thread_name": "Elsewhere"}))
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(other)}):
            self.assertEqual(chat_names.ChatNames().lookup([("codex", ONE)])[("codex", ONE)][0], "Elsewhere")


class ClaudeTests(HomeCase):
    def test_title_and_archived(self) -> None:
        self.session("1", title="Label printing", isArchived=True)
        self.session("2", cliSessionId=TWO, title="Other")
        self.assertEqual(self.find("claude"), ("Label printing", True))

    def test_bad_files(self) -> None:
        self.session("1", text=f'{{"cliSessionId":"{ONE}","title":"cut off')
        self.session("2", text=json.dumps([{"cliSessionId": ONE, "title": "List"}]))
        self.session("3", text=json.dumps({"inner": {"cliSessionId": ONE}, "cliSessionId": TWO, "title": "Nested"}))
        self.session("4", text="[" * 100000 + f'"cliSessionId":"{ONE}"')
        self.assertEqual(self.find("claude"), ("", None))
        self.session("5", title={"a": SECRET}, isArchived="no")
        self.assertEqual(self.find("claude"), ("", None))

    def test_huge_files_and_links_are_not_read(self) -> None:
        path = self.session("1", padding="x" * 5000)
        with mock.patch.object(chat_names, "SESSION_BYTES", 2000):
            self.assertEqual(self.find("claude"), ("", None))
        target = self.home / "elsewhere.json"
        path.replace(target)
        path.symlink_to(target)
        self.assertEqual(self.find("claude"), ("", None))

    def test_unchanged_files_are_not_read_again(self) -> None:
        self.session("1", title="First")
        for number in range(2, 6):
            self.session(str(number), cliSessionId=TWO, title="Unrelated")
        self.assertEqual(self.find("claude")[0], "First")
        with mock.patch.object(chat_names, "read_end", side_effect=AssertionError("read again")):
            self.assertEqual(self.find("claude")[0], "First")
        path = self.session("1", title="A new name")
        os.utime(path, ns=(1, 1))
        self.assertEqual(self.find("claude")[0], "A new name")
        self.assertEqual(self.find("claude", TWO)[0], "Unrelated")

    def test_only_linked_names_are_kept(self) -> None:
        self.session("1", title="Linked", lastMessage=SECRET)
        self.session("2", cliSessionId=TWO, title="Not linked name")
        self.find("claude")
        self.assertNotIn("Not linked name", repr(vars(self.names)))
        self.assertNotIn(SECRET, repr(vars(self.names)))

    def test_reading_stops_when_time_runs_out_and_carries_on_next_time(self) -> None:
        for number in range(3):
            self.session(str(number), cliSessionId=ONE if number == 0 else TWO)
        os.utime(self.session("0"), ns=(1, 1))  # The oldest is read last.
        with mock.patch.object(chat_names, "SECONDS", -1):
            self.assertEqual([self.find("claude")[0] for _ in range(3)], ["", "", "Name"])

    def test_newest_of_two_records_wins(self) -> None:
        os.utime(self.session("1", title="Older"), ns=(1, 1))
        self.session("2", title="Newer")
        self.assertEqual(self.find("claude")[0], "Newer")

    def test_terminal_only_chats(self) -> None:
        self.transcript(json.dumps({"type": "user", "message": SECRET}), json.dumps({"type": "custom-title", "customTitle": "Old"}),
                        json.dumps({"type": "custom-title", "customTitle": "New"}), '{"type":"custom-title","custom')
        self.assertEqual(self.find("claude"), ("New", None))

    def test_terminal_title_must_belong_to_the_chat(self) -> None:
        self.transcript(json.dumps({"type": "custom-title", "customTitle": "Mine", "sessionId": ONE}),
                        json.dumps({"type": "custom-title", "customTitle": "Not mine", "sessionId": TWO}),
                        json.dumps({"type": "user", "text": '{"type":"custom-title","customTitle":"Quoted"}'}))
        self.assertEqual(self.find("claude")[0], "Mine")

    def test_only_the_end_of_a_long_transcript_is_read(self) -> None:
        self.transcript(json.dumps({"type": "custom-title", "customTitle": "Far back"}), "x" * (chat_names.TAIL_BYTES + 10))
        self.assertEqual(self.find("claude")[0], "")

    def test_desktop_name_wins_over_terminal(self) -> None:
        self.session("1", title="Desktop")
        self.transcript(json.dumps({"type": "custom-title", "customTitle": "Terminal"}))
        self.assertEqual(self.find("claude")[0], "Desktop")


class SafetyTests(HomeCase):
    def test_names_are_one_short_clean_line(self) -> None:
        self.index({"id": ONE, "thread_name": "a\nb‮​\x00c" + "\ud800" + "x" * 500})
        title, _ = self.find("codex")
        self.assertTrue(title.startswith("a b c x"))
        self.assertEqual((len(title), title[-1]), (120, "…"))
        self.assertTrue(title.isprintable())
        title.encode()

    def test_unexpected_failures_say_nothing_private(self) -> None:
        said = io.StringIO()
        with mock.patch.object(self.names, "codex_index", side_effect=RuntimeError(SECRET)), contextlib.redirect_stderr(said):
            self.assertEqual(self.find("codex"), ("", None))
        self.assertIn("RuntimeError", said.getvalue())
        self.assertNotIn(SECRET, said.getvalue())

    def test_odd_links_are_not_looked_up(self) -> None:
        for link in (("codex", "../../etc/passwd"), ("claude", "*"), ("other", ONE)):
            self.assertEqual(self.names.lookup([link]), {link: ("", None)})

    def test_nothing_is_read_without_links(self) -> None:
        with mock.patch.object(chat_names.os, "scandir", side_effect=AssertionError), mock.patch.object(chat_names, "read_end", side_effect=AssertionError):
            self.assertEqual(self.names.lookup([]), {})


if __name__ == "__main__":
    unittest.main()

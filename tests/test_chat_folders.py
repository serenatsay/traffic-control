"""Tests for Codex chats found by the folder they work in. Every file here is in a temporary home."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import chat_folders  # noqa: E402
import chat_names  # noqa: E402
import clean_check  # noqa: E402
import clean_up  # noqa: E402
import dashboard  # noqa: E402
import map_chats  # noqa: E402
import map_clean  # noqa: E402
import traffic_control as tc  # noqa: E402
from test_chat_links import chat, column  # noqa: E402
from test_clean_up import CleanFixture  # noqa: E402

ONE, TWO, THREE = (f"01a23cf4-0000-71b3-9834-a8bb2c5e000{n}" for n in (1, 2, 3))
SECRET = "private first message"
COLUMNS = "id, cwd, thread_source, source, preview, name, title, first_user_message, archived, git_branch"


def found(title: str = "Fix checkout dates", archived: bool | None = False) -> dict:
    return {**chat(title, archived=archived), "found": True}


class FolderCase(CleanFixture):
    def setUp(self) -> None:
        super().setUp()
        self.codex = self.base / "codex-home"
        self.codex.mkdir()
        for patch in (
            mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex)}),
            mock.patch.object(chat_names, "_NAMES", None), mock.patch.object(chat_folders, "_FOLDERS", None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.state = self.codex / "state_5.sqlite"

    def row(self, folder: Path | str, chat_id: str = ONE, **extra) -> dict:
        return {
            "id": chat_id, "cwd": str(folder), "thread_source": "user", "source": "vscode", "preview": SECRET, "name": "Dates",
            "title": SECRET, "first_user_message": SECRET, "archived": 0, "git_branch": "main", **extra,
        }

    def write(self, *rows: dict, columns: str = COLUMNS) -> None:
        with contextlib.closing(sqlite3.connect(self.state)) as database:
            database.execute("DROP TABLE IF EXISTS threads")
            database.execute(f"CREATE TABLE threads ({columns})")
            names = columns.split(", ")
            for row in rows:
                database.execute(f"INSERT INTO threads VALUES ({','.join('?' * len(names))})", [row[name] for name in names])
            database.commit()

    def chats(self) -> tc.Chats:
        return tc.branch_chats(self.repo, self.registry() or {}, tc.worktrees(self.repo))

    def link(self, branch: str, *ids: str) -> None:
        self.registry({"version": 1, "tasks": {}, "chats": {branch: [{"app": "codex", "id": i} for i in ids]}})

    def page(self) -> str:
        return tc.write_dashboard(self.repo, self.common, 10).read_text()

    @contextlib.contextmanager
    def locked(self):
        with contextlib.closing(sqlite3.connect(self.state)) as database:
            database.execute("BEGIN EXCLUSIVE")
            yield


class MatchTests(FolderCase):
    def test_exact_folder(self) -> None:
        folder = self.work("a")
        self.work("b")
        self.write(self.row(folder))
        self.assertEqual(self.chats(), ({"a": [found("Dates")]}, {}, {}, False))

    def test_other_folders_are_not_matched(self) -> None:
        folder = self.work("a")
        (folder / "sub").mkdir()
        (self.base / "folder-a2").mkdir()
        odd = ("", "relative", "folder-a", None, 7, b"\xff", "/a\0b", self.base, folder / "sub", f"{folder}2", self.repo)
        ids = [f"01a23cf4-0000-71b3-9834-a8bb2c5e{n:04x}" for n in range(len(odd))]
        self.write(*({**self.row("", i, git_branch="a"), "cwd": str(cwd) if isinstance(cwd, Path) else cwd} for i, cwd in zip(ids, odd)))
        self.assertEqual(self.chats(), ({}, {}, {}, False))

    def test_text_that_is_not_proper_does_not_hide_the_rest(self) -> None:
        folder = self.work("a")
        self.write(self.row(folder), self.row("/x", TWO))
        with contextlib.closing(sqlite3.connect(self.state)) as database:
            database.execute("UPDATE threads SET cwd = CAST(x'2FFF' AS TEXT) WHERE id = ?", (TWO,))
            database.commit()
        self.assertEqual(self.chats().shown, {"a": [found("Dates")]})

    def test_main_folder_is_never_matched(self) -> None:
        self.git(self.repo, "switch", "-c", "work-in-main")
        self.write(self.row(self.repo))
        self.assertEqual(self.chats(), ({}, {}, {}, False))
        self.assertNotIn("Dates", self.page())

    def test_helpers_and_one_time_runs_do_not_count(self) -> None:
        folder = self.work("a")
        for extra in (
            {"thread_source": "subagent"}, {"thread_source": "guardian_review"}, {"source": "exec"},
            {"source": '{"subagent":"review"}'}, {"thread_source": None, "source": '{"subagent":{"other":"guardian"}}'},
        ):
            with self.subTest(extra):
                self.write(self.row(folder, **extra))
                self.assertEqual(self.chats().shown, {})

    def test_any_other_kind_counts(self) -> None:
        folder = self.work("a")
        for extra in (
            {"source": "cli"}, {"source": "new-app"}, {"source": None}, {"thread_source": None}, {"thread_source": "chatgpt_handoff"},
            {"source": '{"custom":"chatgpt"}'}, {"preview": ""}, {"preview": None},
        ):
            with self.subTest(extra):
                self.write(self.row(folder, **extra))
                self.assertEqual(self.chats().shown, {"a": [found("Dates")]})

    def test_a_path_through_a_link(self) -> None:
        folder = self.work("a")
        (self.base / "way-in").symlink_to(self.base)
        (self.base / "other-name").symlink_to(folder)
        self.write(self.row(self.base / "way-in" / folder.name), self.row(self.base / "other-name", TWO, name="Second"), self.row(f"{folder}/", THREE, name="Third"))
        self.assertEqual([c["title"] for c in self.chats().shown["a"]], ["Dates", "Second", "Third"])

    def test_capital_letters_count_only_if_the_disk_says_so(self) -> None:
        folder = self.work("a")
        other = folder.with_name(folder.name.upper())
        same = other.exists()
        other.mkdir(exist_ok=True)
        self.write(self.row(other))
        self.assertEqual(bool(self.chats().shown), same)

    def test_missing_folder(self) -> None:
        folder = self.work("a")
        self.write(self.row(folder))
        folder.rename(self.base / "moved")
        self.assertEqual(self.chats(), ({}, {}, {}, False))

    def test_folder_with_no_branch(self) -> None:
        folder = self.base / "loose"
        self.git(self.repo, "worktree", "add", "--detach", str(folder))
        self.commit(folder, "n.txt", "n", "New")
        self.write(self.row(folder))
        self.assertEqual(self.chats(), ({}, {}, {str(folder): [found("Dates")]}, False))
        html = self.page()
        self.assertIn("in this folder", html)
        self.assertIn("Paste into chat: <b>Dates</b>", html)
        self.assertNotIn("Chat not linked", html)

    def test_name_comes_from_the_usual_places(self) -> None:
        folder = self.work("a")
        self.write(self.row(folder, name=None))
        self.assertEqual(self.chats().shown, {"a": [found("")]})
        (self.codex / "session_index.jsonl").write_text(json.dumps({"id": ONE, "thread_name": "From the index"}))
        self.assertEqual(self.chats().shown, {"a": [found("From the index")]})


class LinkedTests(FolderCase):
    def test_a_linked_chat_is_not_shown_twice(self) -> None:
        folder = self.work("a")
        self.write(self.row(folder))
        self.link("a", ONE)
        self.assertEqual(self.chats().shown, {"a": [chat("Dates")]})

    def test_linked_chats_come_first(self) -> None:
        folder = self.work("a")
        self.write(self.row("/x", ONE, name="Linked"), self.row(folder, TWO))
        self.link("a", ONE)
        chats = self.chats().shown["a"]
        self.assertEqual(sorted(c["title"] for c in chats), ["Dates", "Linked"])
        self.assertEqual(map_chats.words({"chats": chats}), ("Linked", "1 more chat"))

    def test_an_open_found_chat_beats_an_archived_link(self) -> None:
        folder = self.work("a")
        self.write(self.row("/x", ONE, name="Linked", archived=1), self.row(folder, TWO))
        self.link("a", ONE)
        self.assertEqual(map_chats.words({"chats": self.chats().shown["a"]}), ("Dates", "in this folder · 1 more chat"))

    def test_archived_found_chats(self) -> None:
        folder = self.work("a")
        old = self.row(folder, ONE, name="Old", archived=1)
        self.write(old)
        self.assertEqual(self.chats().shown, {"a": [found("Old", True)]})
        self.write(old, self.row(folder, TWO))
        self.assertEqual(self.chats().shown, {"a": [found("Dates")]})
        self.write(old, self.row("/x", THREE, name="Linked", archived=1))
        self.link("a", THREE)
        self.assertEqual(self.chats().shown, {"a": [chat("Linked", archived=True)]})

    def test_nothing_is_saved(self) -> None:
        self.write(self.row(self.work("a")))
        self.page()
        self.assertNotIn(ONE, json.dumps(self.registry()))


class ReadingTests(FolderCase):
    def test_no_codex(self) -> None:
        self.work("a")
        self.assertEqual(self.chats(), ({}, {}, {}, False))
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.base / "gone")}), mock.patch.object(chat_folders, "_FOLDERS", None):
            self.assertFalse(self.chats().unread)

    def test_locked_keeps_the_last_answer(self) -> None:
        folder = self.work("a")
        self.write(self.row(folder))
        first = self.chats().shown
        with self.locked():
            started = time.monotonic()
            self.assertEqual(self.chats(), (first, {}, {}, True))
            self.assertLess(time.monotonic() - started, 2)
        self.state.unlink()
        self.assertEqual(self.chats(), ({}, {}, {}, False))

    def test_unreadable(self) -> None:
        self.work("a")
        self.state.write_text("not a database")
        self.assertEqual(self.chats(), ({}, {}, {}, True))
        self.state.unlink()
        self.codex.chmod(0)
        self.addCleanup(self.codex.chmod, 0o700)
        if os.geteuid():
            self.assertTrue(self.chats().unread)

    def test_missing_columns(self) -> None:
        folder = self.work("a")
        for gone in ("id", "cwd", "thread_source", "source"):
            with self.subTest(gone):
                self.write(self.row(folder))
                self.assertEqual(len(self.chats().shown), 1)
                self.write(self.row(folder), columns=", ".join(c for c in COLUMNS.split(", ") if c != gone))
                self.assertEqual(self.chats(), ({}, {}, {}, True))
        self.write(self.row(folder), columns="id, cwd, thread_source, source")
        self.assertEqual(self.chats(), ({"a": [found("", None)]}, {}, {}, False))

    def test_too_many_chats_is_not_a_partial_answer(self) -> None:
        folder = self.work("a")
        self.write(*(self.row(folder, i) for i in (ONE, TWO)))
        with mock.patch.object(chat_folders, "ROWS", 1):
            self.assertTrue(self.chats().unread)
        with mock.patch.object(chat_folders, "ROWS", 2):
            self.assertFalse(self.chats().unread)

    def test_unexpected_failures_say_nothing_private(self) -> None:
        self.write(self.row(self.work("a")))
        said = mock.Mock()
        with mock.patch.object(chat_folders, "read_folders", side_effect=RuntimeError(SECRET)), mock.patch("builtins.print", said):
            self.assertTrue(self.chats().unread)
        self.assertNotIn(SECRET, str(said.call_args_list))

    def test_private_text_is_never_asked_for(self) -> None:
        self.write(self.row(self.work("a")))
        asked: list[str] = []
        real = sqlite3.connect

        def connect(*args, **kwargs):
            database = real(*args, **kwargs)
            database.set_authorizer(lambda act, table, column, *_: asked.append(column) or 0 if act == sqlite3.SQLITE_READ else 0)
            return database

        with mock.patch.object(sqlite3, "connect", connect):
            self.assertEqual(len(self.chats().shown), 1)
        self.assertIn("cwd", asked)
        self.assertFalse({"title", "first_user_message", "preview", "git_branch"} & set(asked))
        html = self.page()
        self.assertNotIn(SECRET, html)
        self.assertNotIn(ONE, html)

    def test_database_in_use_is_not_touched(self) -> None:
        folder = self.work("a")
        self.write(self.row("/x"))
        script = (
            "import sqlite3, sys; w = sqlite3.connect(sys.argv[1]); w.execute('PRAGMA journal_mode=WAL');"
            "w.execute('UPDATE threads SET cwd = ?', (sys.argv[2],)); w.commit(); print(flush=True); sys.stdin.read(); w.close()"
        )
        files = lambda: {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.codex.iterdir()}  # noqa: E731
        with subprocess.Popen([sys.executable, "-c", script, str(self.state), str(folder)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
            writer.stdout.readline()
            for left in (3, 1):
                before = files()
                self.assertEqual(len(before), left)
                self.assertEqual(self.chats().shown, {"a": [found("Dates")]})
                self.assertEqual(files(), before)
                if left == 3:
                    writer.communicate(b"")


class ShowTests(FolderCase):
    def test_name_column(self) -> None:
        for chats, expected in (
            ((found(),), "Fix checkout dates | in this folder"), ((found(archived=True),), "Fix checkout dates | in this folder · archived"),
            ((found("Old"), found()), "Fix checkout dates | in this folder · 1 more chat"),
            ((found(""),), "Chat name not found | in this folder"),
            ((found("", True),), "Chat name not found | in this folder · archived"),
            ((chat(), found("New")), "Fix checkout dates | 1 more chat"),
        ):
            with self.subTest(chats=chats):
                self.assertEqual(column(*chats), expected)

    def test_clean_up_card(self) -> None:
        self.assertEqual(map_clean.chat_words({"chats": [found(archived=True)]}), "Fix checkout dates · in this folder · archived")

    def test_map_and_live_updates(self) -> None:
        folder = self.work("a")
        path = self.common / "traffic-control-dashboard.html"
        self.assertIn("Chat not linked", self.page())
        stamps = [dashboard.saved_stamp(path)]
        for rows in ((self.row(folder),), (self.row(folder, name="New name"),), (self.row(folder, archived=1),)):
            self.write(*rows)
            self.assertIn("in this folder", self.page())
            stamps.append(dashboard.saved_stamp(path))
        self.assertEqual(len(set(stamps)), 4)
        self.page()
        self.assertEqual(dashboard.saved_stamp(path), stamps[-1])


class CleanTests(FolderCase):
    def test_reasons(self) -> None:
        for chats, expected in (
            ([found("X")], 'The chat "X" is open in its folder'), ([found("")], "A Codex chat is open in its folder"),
            ([found("X", None)], 'The chat "X" may be open in its folder'), ([found("", None)], "A Codex chat may be open in its folder"),
            ([found("X", True)], ""), ([found("X"), chat("Y")], 'Its chat "Y" is open'),
        ):
            self.assertEqual(clean_check.chat_reason(chats), expected)

    def test_words(self) -> None:
        self.assertEqual(clean_up.chat_words({"chats": [found("X", True)]}), '"X" (Codex, in this folder, archived)')
        self.assertEqual(clean_up.chat_words({"chats": [found("", True)]}), "Codex chat with no name, in this folder, archived")
        self.assertEqual(clean_up.chat_words({"chats": [chat("X", archived=True)]}), '"X" (Codex, archived)')

    def test_open_chat_holds_and_archived_does_not(self) -> None:
        folder = self.done("a")
        self.write(self.row(folder))
        self.assertEqual(self.reason("a"), 'The chat "Dates" is open in its folder')
        self.assertIn("is open in its folder", self.page())
        self.write(self.row(folder, archived=1))
        listed = self.preview("a")
        self.assertIn('Chat: "Dates" (Codex, in this folder, archived)', clean_up.render(listed))
        self.assertNotIn(ONE, json.dumps(listed))
        self.assertEqual(self.preview("a")["plan"], listed["plan"])
        self.apply(listed["plan"], "a")
        self.assertFalse(folder.exists())

    def test_new_chat_after_the_plan(self) -> None:
        folder = self.done("a")
        plan = self.preview("a")["plan"]
        self.write(self.row(folder))
        self.assertIn('The chat "Dates" is open in its folder', self.apply(plan, "a", success=False)["error"])
        self.assertTrue(folder.is_dir())

    def race(self, change, expected: str) -> None:
        """Something changes after the plan matched, just before the deleting."""
        folder = self.done("a")
        self.write()
        plan, real = self.preview("a")["plan"], clean_up.delete

        def late(*args):
            with change(folder):
                return real(*args)

        with mock.patch.object(clean_up, "delete", late), self.assertRaisesRegex(tc.TrafficError, expected):
            self.direct(["a"], plan)
        self.assertTrue(folder.is_dir())
        self.assertIn("a", self.branches())

    def test_chat_opened_during_apply(self) -> None:
        self.race(lambda folder: contextlib.nullcontext(self.write(self.row(folder))), "is open in its folder")

    def test_list_unreadable_during_apply(self) -> None:
        self.race(lambda folder: self.locked(), clean_up.NO_CHAT_LIST.rstrip("."))

    def test_warning(self) -> None:
        self.bare("b")
        folder = self.done("a")
        clear = self.preview("a")["plan"]
        for spoil in (lambda: self.state.write_text("x"), lambda: (self.state.unlink(), self.write(columns="id, name"))):
            spoil()
            listed = self.preview("a")
            self.assertEqual(listed["warnings"], [clean_up.NO_CHAT_LIST])
            self.assertIn(clean_up.NO_CHAT_LIST, clean_up.render(listed))
            self.assertNotEqual(listed["plan"], clear)
            self.assertEqual(self.preview("b")["warnings"], [])  # It has no folder.
        self.apply(clear, "a", success=False)
        with mock.patch.object(clean_check, "working_folders", side_effect=[[(1, "x", "/nowhere")], None]):  # A different check may not fail unseen.
            with self.assertRaisesRegex(tc.TrafficError, "using these folders"):
                self.direct(["a"], listed["plan"])
        self.apply(listed["plan"], "a")
        self.assertFalse(folder.exists())


if __name__ == "__main__":
    unittest.main()

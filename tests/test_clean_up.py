"""Tests for finding and deleting finished branches. Only ever in throwaway projects."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import argparse
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"
sys.path.insert(0, str(SCRIPTS))
import clean_check  # noqa: E402
import clean_up  # noqa: E402
import dashboard  # noqa: E402
import traffic_control as tc  # noqa: E402
from test_traffic_control import SCRIPT, GitFixture  # noqa: E402

ONE, TWO = "01a23cf4-0000-71b3-9834-a8bb2c5e0001", "01a23cf4-0000-71b3-9834-a8bb2c5e0002"


class CleanFixture(GitFixture):
    def setUp(self) -> None:
        super().setUp()
        self.base = self.base.resolve()
        self.repo = self.repo.resolve()
        self.git(self.base, "init", "--bare", "-b", "main", str(self.base / "remote.git"))
        self.git(self.repo, "remote", "add", "origin", str(self.base / "remote.git"))
        (self.repo / ".gitignore").write_text(".env\n")
        self.git(self.repo, "add", ".gitignore")
        self.git(self.repo, "commit", "-m", "Ignore")
        self.git(self.repo, "push", "origin", "main")
        self.git(self.repo, "fetch", "origin")
        self.common = self.repo / ".git"
        clean_check._SCANS.clear()

    def work(self, name: str) -> Path:
        folder = self.base / f"folder-{name.replace('/', '-')}"
        self.git(self.repo, "worktree", "add", "-b", name, str(folder))
        self.commit(folder, f"{name.replace('/', '-')}.txt", f"{name}\n", f"Work on {name}")
        return folder

    def ship(self, *names: str) -> None:
        for name in names:
            self.git(self.repo, "merge", "--no-ff", "-m", f"Merge {name}", name)
        self.git(self.repo, "push", "origin", "main")

    def done(self, name: str) -> Path:
        folder = self.work(name)
        self.ship(name)
        return folder

    def bare(self, name: str) -> str:
        """A finished branch with no folder."""
        folder = self.done(name)
        self.git(self.repo, "worktree", "remove", str(folder))
        return name

    def sha(self, name: str) -> str:
        return self.git(self.repo, "rev-parse", name).stdout.strip()

    def branches(self) -> set[str]:
        return set(self.git(self.repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").stdout.split())

    def remote_refs(self) -> str:
        return self.git(self.base / "remote.git", "for-each-ref").stdout

    def data(self, chats: dict | None = None, tasks: dict | None = None) -> dict:
        return dashboard.collect(self.repo, tasks or {}, tc.worktrees(self.repo), "main", None, chats)

    def preview(self, *names: str) -> dict:
        return self.cli(self.repo, "clean", *names)

    def apply(self, plan: str, *names: str, success: bool = True) -> dict:
        return self.cli(self.repo, "clean", *names, "--apply", "--plan", plan, success=success)

    def ready(self, result: dict) -> list[str]:
        return [item["branch"] for item in result["ready"]]

    def reason(self, name: str, result: dict | None = None) -> str:
        held = (result or self.preview(name))["held"]
        return next(item["reason"] for item in held if item["branch"] == name)

    def registry(self, data: dict | None = None) -> dict:
        path = self.common / "traffic-control.json"
        if data is not None:
            path.write_text(json.dumps(data))
        return json.loads(path.read_text()) if path.exists() else {}

    def direct(self, names: list[str], plan: str) -> dict:
        args = argparse.Namespace(branches=names, apply=True, plan=plan)
        return clean_up.run(tc, args, self.repo, self.common)


class MapDataTests(CleanFixture):
    def test_shape_and_order(self) -> None:
        for name in ("b", "a"):
            self.done(name)
        self.bare("c")
        self.work("open")
        self.git(self.repo, "branch", "spare", "open")
        chat = {"app": "codex", "title": "Dates", "archived": False}
        data = self.data({"b": [chat], "spare": [chat]}, {"t": {"branch": "c", "title": "Sea", "folder": "/x", "target": "main"}})
        self.assertEqual(data["clean"]["ready"], [
            {"name": "Sea", "branch": "c", "folder": None, "chats": [], "reason": ""},
            {"name": "a", "branch": "a", "folder": str(self.base / "folder-a"), "chats": [], "reason": ""},
        ])
        self.assertEqual([(i["name"], i["reason"]) for i in data["clean"]["held"]], [("b", 'Its chat "Dates" is open')])
        self.assertEqual(data["loose"], [{"branch": "spare", "ahead": 1, "behind": 0, "chats": [chat]}])
        safe = sorted(p["branch"] for p in data["planes"] if p["safe"])
        self.assertEqual(safe, ["a", "b"])

    def test_not_finished(self) -> None:
        self.git(self.repo, "branch", "empty")
        squash = self.work("squash")
        self.git(self.repo, "merge", "--squash", "squash")
        self.git(self.repo, "commit", "-m", "Squashed")
        self.ship()
        self.git(self.repo, "worktree", "remove", str(squash))
        self.commit(self.repo, "local.txt", "x\n", "Only on this Mac")
        self.git(self.repo, "branch", "local")
        data = self.data()
        self.assertEqual([(i["branch"], i["reason"]) for i in data["clean"]["held"]], [("empty", clean_check.NEW)])
        self.assertEqual([i["branch"] for i in data["clean"]["check"]], ["squash"])
        self.assertEqual(data["clean"]["ready"], [])
        self.assertEqual([i["branch"] for i in data["loose"]], ["local"])
        self.assertEqual(self.reason("empty"), clean_check.NEW)
        self.assertIn("isn't finished", self.reason("local"))
        self.assertIn("main branch", self.reason("main"))

    def test_squashed_with_a_folder_is_not_finished(self) -> None:
        self.work("squash")
        self.git(self.repo, "merge", "--squash", "squash")
        self.git(self.repo, "commit", "-m", "Squashed")
        self.ship()
        found = self.preview()
        self.assertEqual((self.ready(found), found["plan"]), ([], None))
        self.assertEqual([i["branch"] for i in found["check"]], ["squash"])

    def test_branch_in_a_rebase_or_bisect(self) -> None:
        folder = self.done("a")
        self.git(folder, "switch", "--detach")
        own = clean_check.git_dir(folder)
        (own / "rebase-merge").mkdir()
        (own / "rebase-merge/head-name").write_text("refs/heads/a\n")
        data = self.data()
        self.assertEqual([(i["branch"], i["reason"]) for i in data["clean"]["held"]], [("a", "A rebase is in progress")])
        self.assertEqual((data["clean"]["ready"], data["loose"]), ([], []))
        self.assertEqual(self.reason("a"), "A rebase is in progress")
        (own / "rebase-merge/head-name").unlink()
        (own / "BISECT_START").write_text("a\n")
        self.assertEqual(self.reason("a"), "A bisect is in progress")
        self.git(self.repo, "branch", "spare", "main")
        (own / "BISECT_START").write_text("spare\n")
        self.assertIn(("spare", "A bisect is in progress"), [(i["branch"], i["reason"]) for i in self.data()["clean"]["held"]])

    def test_same_names_are_told_apart(self) -> None:
        self.bare("x"), self.bare("y")
        tasks = {n: {"branch": n, "title": "Same", "folder": "/none", "target": "main"} for n in "xy"}
        self.assertEqual([i["name"] for i in self.data(tasks=tasks)["clean"]["ready"]], ["Same (x)", "Same (y)"])

    def test_nothing_is_written(self) -> None:
        folder = self.done("a")
        self.bare("b")

        def state() -> list:
            paths = [p for where in (self.common, folder) for p in where.rglob("*") if p.is_file()]
            return sorted((str(p), p.stat().st_mtime_ns) for p in paths)

        before = state()
        self.data()
        self.assertEqual(state(), before)

    def test_a_scan_is_reused_only_by_the_map(self) -> None:
        folder = self.done("a")
        self.data()
        (folder / ".env").write_text("x")
        self.assertEqual(len(self.data()["clean"]["ready"]), 1)
        snap = clean_check.snapshot(self.repo, tc.worktrees(self.repo), "main", {})
        self.assertIn(".env", clean_check.hold_reason(snap, "a", str(folder), [], fresh=True))

    def test_without_origin_nothing_is_finished(self) -> None:
        self.done("a")
        self.git(self.repo, "remote", "remove", "origin")
        self.assertEqual(self.data()["clean"], {"ready": [], "held": [], "check": []})


class HeldTests(CleanFixture):
    def test_private_files(self) -> None:
        folder = self.done("a")
        (folder / ".env").write_text("secret")
        self.assertEqual(self.reason("a"), "It has files Git ignores (.env)")
        (self.repo / ".env").write_text("secret")
        self.assertEqual(self.ready(self.preview("a")), ["a"])

    def test_chats(self) -> None:
        chat = {"app": "claude", "title": "Fix dates", "archived": True}
        for chats, expected in (
            ([], ""), ([chat], ""), ([{**chat, "archived": False}, chat], 'Its chat "Fix dates" is open'),
            ([{**chat, "archived": None}], 'Its chat "Fix dates" may be open'),
            ([{**chat, "archived": None, "title": ""}], "Its Claude chat may be open"),
        ):
            self.assertEqual(clean_check.chat_reason(chats), expected)
        self.bare("b")
        self.registry({"version": 1, "tasks": {}, "chats": {"b": [{"app": "codex", "id": ONE}]}})
        self.assertEqual(self.reason("b"), "Its Codex chat may be open")

    def test_locked(self) -> None:
        self.git(self.repo, "worktree", "lock", "--reason", "mine", str(self.done("a")))
        self.assertEqual(self.reason("a"), "Its folder is locked")

    def test_submodule(self) -> None:
        folder = self.work("a")
        head = self.sha("main")
        self.git(folder, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
        self.git(folder, "commit", "-m", "Sub")
        (folder / "sub").mkdir()
        self.ship("a")
        self.assertIn("submodule", self.reason("a"))

    def test_hidden_edits(self) -> None:
        folder = self.done("a")
        self.git(folder, "update-index", "--assume-unchanged", "a.txt")
        (folder / "a.txt").write_text("unseen\n")
        self.assertIn("told to ignore changes", self.reason("a"))
        other = self.done("b")
        self.git(other, "update-index", "--skip-worktree", "b.txt")
        self.assertIn("told to ignore changes", self.reason("b"))

    def test_preview(self) -> None:
        folder = self.done("a")
        states = self.common / "traffic-control-previews"
        states.mkdir()
        server = subprocess.Popen(["sleep", "60"])
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        state = {"version": 1, "pid": server.pid, "identity": tc.process_identity(server.pid), "folder": str(folder), "branch": "a"}
        (states / "a.json").write_text(json.dumps(state))
        self.assertEqual(self.reason("a"), "A preview of it is running")
        (states / "a.json").write_text(json.dumps({**state, "identity": "someone else"}))
        self.assertEqual(self.ready(self.preview("a")), ["a"])
        (states / "a.json").write_text("{")
        self.registry({"version": 1, "chats": {}, "tasks": {"a": {"branch": "a", "title": "A", "folder": str(folder), "target": "main"}}})
        self.assertEqual(self.reason("a"), "A preview of it is running")

    def test_operations_in_progress(self) -> None:
        folder = self.done("a")
        own = clean_check.git_dir(folder)
        for file, words in (
            ("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
            ("BISECT_LOG", "bisect"),
        ):
            with self.subTest(file):
                (own / file).write_text(self.sha("a") + "\n")
                self.assertEqual(self.reason("a", self.data()["clean"]), f"A {words} is in progress in its folder")
                (own / file).unlink()
        (own / "index.lock").write_text("")
        self.assertEqual(self.reason("a", self.data()["clean"]), "Git is busy in its folder")

    def test_missing_main_and_moved_folders(self) -> None:
        folder = self.done("a")
        snap = clean_check.snapshot(self.repo, tc.worktrees(self.repo), "main", {})
        self.assertEqual(clean_check.hold_reason(snap, "a", str(self.repo), []), "Its folder is the main project folder")
        self.assertEqual(clean_check.hold_reason(snap, "b", str(folder), []), "Its folder is on a different branch now")
        folder.rename(self.base / "elsewhere")
        self.assertEqual(self.reason("a"), clean_check.MISSING)
        self.assertEqual(clean_check.hold_reason(snap, "a", str(folder), []), clean_check.MISSING)
        self.git(self.repo, "switch", "-c", "in-main")
        self.commit(self.repo, "m.txt", "m\n", "m")
        self.git(self.repo, "push", "origin", "in-main:main")
        self.assertEqual(self.reason("in-main"), "Its folder is the main project folder")

    def test_current_folder(self) -> None:
        folder = self.done("a")
        (folder / "sub").mkdir()
        result = self.cli(folder / "sub", "clean", "a")
        self.assertIn("You are in its folder", self.reason("a", result))
        raw = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.repo), "--json", "clean"], cwd=folder, capture_output=True, text=True, check=True)
        self.assertIn("You are in its folder", self.reason("a", json.loads(raw.stdout)))

    def test_program_in_the_folder(self) -> None:
        folder = self.done("aé")
        program = subprocess.Popen(["sleep", "60"], cwd=folder)
        self.addCleanup(program.wait)
        self.addCleanup(program.kill)
        self.assertEqual(self.reason("aé"), 'A program ("sleep") is using its folder')

    def test_lsof_missing_is_said(self) -> None:
        self.done("a")
        with mock.patch.object(clean_check.subprocess, "run", side_effect=OSError):
            self.assertIsNone(clean_check.working_folders())
        with mock.patch.object(clean_check, "working_folders", return_value=None):
            found = clean_up.look(tc, {"tasks": {}, "version": 1}, self.repo, [])
        self.assertEqual(found["warnings"], [clean_up.NO_LSOF])
        self.assertNotEqual(found["plan"], self.preview()["plan"])  # Agreeing to one is not agreeing to the other.
        self.assertIn(clean_up.NO_LSOF, clean_up.render({"action": "clean_preview", **found}))

    def test_another_folder_inside(self) -> None:
        folder = self.done("a")
        with (self.common / "info/exclude").open("a") as out:
            out.write("dist/\n")
        self.git(self.repo, "worktree", "add", "-b", "inner", str(folder / "dist/inner"))
        self.assertEqual(self.reason("a"), "Another branch's folder is inside its folder")

    def test_local_main_behind(self) -> None:
        self.work("a")
        self.git(self.repo, "push", "origin", "a:main")
        self.assertEqual(self.reason("a"), "Update main on your Mac first")
        self.git(self.repo, "merge", "--ff-only", "origin/main")
        self.assertEqual(self.ready(self.preview()), ["a"])

    def test_upstream_that_lacks_the_work(self) -> None:
        self.git(self.repo, "push", "origin", "main:release")
        folder = self.done("a")
        self.git(self.repo, "fetch", "origin")
        self.git(folder, "branch", "--set-upstream-to", "origin/release")
        self.assertIn('follow "origin/release"', self.reason("a"))
        self.assertNotEqual(self.git(self.repo, "worktree", "remove", str(folder)).returncode, 1)
        self.assertNotEqual(self.git(self.repo, "branch", "-d", "a", success=False).returncode, 0)  # As predicted.

    def test_no_folder_on_main(self) -> None:
        self.done("a")
        self.git(self.repo, "switch", "-c", "other", "main~1")
        self.assertIn("no folder is on main", self.reason("a"))

    def test_branches_other_work_goes_to(self) -> None:
        self.done("develop")
        self.registry({"version": 1, "tasks": {"t": {"branch": "t", "title": "T", "folder": "/none", "target": "develop"}}})
        self.assertEqual(self.reason("develop"), "Other work is added to this branch")

    def test_uncommitted(self) -> None:
        folder = self.done("a")
        (folder / "new.txt").write_text("new")
        self.assertEqual(self.reason("a"), "It has changes that are not committed")
        self.git(self.repo, "config", "status.showUntrackedFiles", "no")
        self.assertEqual(clean_up.local_reason(self.repo, str(folder), []), clean_up.NOT_COMMITTED)


class CommandTests(CleanFixture):
    def test_preview_deletes_nothing(self) -> None:
        folder = self.done("a")
        self.bare("b")
        before = self.branches()
        found = self.preview()
        self.assertEqual(self.ready(found), ["a", "b"])
        self.assertTrue(re.fullmatch("[0-9a-f]{16}", found["plan"]))
        self.assertEqual((self.branches(), folder.is_dir()), (before, True))
        text = clean_up.render(found)
        for words in (str(folder), "no chat linked, so I can't tell", found["plan"], "nothing has been deleted"):
            self.assertIn(words, text)
        self.assertNotIn("--apply", text)

    def test_apply(self) -> None:
        folder = self.done("a")
        self.bare("b")
        kept = self.done("keep")
        self.git(self.repo, "push", "origin", "a", "b")
        shas = {name: self.sha(name) for name in ("a", "b")}
        remote, main = self.remote_refs(), self.sha("main")
        found = self.preview("a", "b", "a")
        result = self.apply(found["plan"], "b", "a")
        self.assertEqual({i["branch"]: i["sha"] for i in result["deleted"]}, shas)
        self.assertEqual(self.branches(), {"main", "keep"})
        self.assertFalse(folder.exists())
        self.assertTrue(kept.is_dir())
        self.assertEqual((self.remote_refs(), self.sha("main")), (remote, main))
        self.git(self.repo, "branch", "a", shas["a"])
        text = clean_up.render(result)
        self.assertIn(shas["a"], text)
        self.assertIn(f"git branch -- b {shas['b']}", text)

    def test_options_before_names(self) -> None:
        self.bare("a")
        found = self.preview()
        self.cli(self.repo, "clean", "--apply", "--plan", found["plan"], "--", "a")
        self.assertEqual(self.branches(), {"main"})

    def test_apply_needs_names_and_a_plan(self) -> None:
        self.bare("a")
        plan = self.preview()["plan"]
        for args in (("--apply",), ("--apply", "--plan", plan), ("a", "--apply"), ("a", "--plan", plan)):
            self.cli(self.repo, "clean", *args, success=False)
        self.assertIn("a", self.branches())

    def test_plan_mismatch(self) -> None:
        self.bare("a"), self.bare("b")
        plan = self.preview()["plan"]
        for names in (("a",), ("a", "b", "main")):
            self.assertIn("nothing was deleted", self.apply(plan, *names, success=False)["error"])
        self.assertIn("nothing was deleted", self.apply("0" * 16, "a", "b", success=False)["error"])
        self.commit(self.repo, "more.txt", "more\n", "Main moved")
        self.ship()
        self.assertIn("nothing was deleted", self.apply(plan, "a", "b", success=False)["error"])
        self.assertEqual(self.branches(), {"main", "a", "b"})

    def test_changes_after_the_plan(self) -> None:
        folder, other = self.done("a"), self.done("b")
        plan = self.preview()["plan"]
        (folder / "new.txt").write_text("new")
        self.assertIn("not committed", self.apply(plan, "a", "b", success=False)["error"])
        self.commit(folder, "new.txt", "new", "More work")
        self.assertIn('"a": It isn\'t finished', self.apply(plan, "a", "b", success=False)["error"])
        self.assertTrue(folder.is_dir() and other.is_dir())
        self.assertEqual(self.branches(), {"main", "a", "b"})

    def test_new_chat_after_the_plan(self) -> None:
        self.bare("a")
        plan = self.preview()["plan"]
        self.registry({"version": 1, "tasks": {}, "chats": {"a": [{"app": "codex", "id": TWO}]}})
        self.assertIn("may be open", self.apply(plan, "a", success=False)["error"])

    def test_race_inside_apply(self) -> None:
        """Something changes after the plan matched, just before the deleting."""
        folder = self.done("a")
        for change, expected in (
            (lambda: (folder / "new.txt").write_text("new"), "not committed"),
            (lambda: (folder / ".env").write_text("new"), "files Git ignores"),
            (lambda: self.commit(folder, "a.txt", "new", "New"), "changed while"),
            (lambda: self.git(folder, "switch", "--detach"), "changed while"),
        ):
            with self.subTest(expected):
                plan, real = self.preview("a")["plan"], clean_up.recheck
                with mock.patch.object(clean_up, "recheck", side_effect=lambda *a: (change(), real(*a))[1]):
                    with self.assertRaises(tc.TrafficError) as caught:
                        self.direct(["a"], plan)
                self.assertIn(expected, str(caught.exception))
                self.assertTrue(folder.is_dir())
                self.assertIn("a", self.branches())
                self.git(folder, "switch", "a", success=False)
                self.git(folder, "reset", "--hard", "main^2" if expected != "changed while" else "HEAD")
                for name in ("new.txt", ".env"):
                    (folder / name).unlink(missing_ok=True)
                self.ship("a")

    def test_git_itself_still_refuses(self) -> None:
        """Even if every check here were wrong, Git is asked without force."""
        folder = self.done("a")
        plan = self.preview()["plan"]
        (folder / "new.txt").write_text("new")
        self.git(self.repo, "config", "status.showUntrackedFiles", "no")
        item = {"name": "a", "branch": "a", "folder": str(folder), "sha": self.sha("a"), "unchecked": False, "trash": []}
        snap = clean_check.snapshot(self.repo, tc.worktrees(self.repo), "main", {})
        with mock.patch.object(clean_up, "recheck", return_value=snap), self.assertRaises(clean_up.Stop):
            clean_up.delete(tc, {"tasks": {}}, self.repo, "main", item, [])
        self.assertTrue((folder / "new.txt").exists())
        self.assertIn("a", self.branches())
        self.assertTrue(plan)

    def test_partial_failure(self) -> None:
        folders = {name: self.done(name) for name in ("a", "b", "c")}
        self.registry({"version": 1, "chats": {}, "tasks": {
            n: {"branch": n, "title": n, "folder": str(f), "target": "main"} for n, f in folders.items()
        }})
        plan = self.preview()["plan"]
        real = clean_up.attempt

        def fail(tools, home, *args):
            return "no thanks" if args[:2] == ("branch", "-d") and args[-1] == "b" else real(tools, home, *args)

        with mock.patch.object(clean_up, "attempt", side_effect=fail), self.assertRaises(tc.TrafficError) as caught:
            self.direct(["a", "b", "c"], plan)
        error = caught.exception
        self.assertEqual([i["branch"] for i in error.details["deleted"]], ["a"])
        self.assertEqual([i["branch"] for i in error.details["left"]], ["c"])
        self.assertEqual(error.details["failed"], {"branch": "b", "reason": "Git said: no thanks", "folder_deleted": True, "branch_deleted": False, "trashed": []})
        self.assertIn("folder is gone, but its branch is still there", str(error))
        plan = self.preview("c")["plan"]
        with mock.patch.object(clean_up, "attempt", side_effect=lambda t, h, *a: "no" if a[0] == "branch" else real(t, h, *a)):
            with self.assertRaises(tc.TrafficError) as caught:
                self.direct(["c"], plan)
        self.assertNotIn("Nothing else was deleted", str(caught.exception))
        self.assertIn("No branch was deleted", str(caught.exception))
        self.assertEqual(self.branches(), {"main", "b", "c"})
        self.assertEqual(sorted(self.registry()["tasks"]), ["b", "c"])
        self.assertEqual(self.ready(self.preview()), ["b", "c"])  # And it can be finished later.

    def test_task_list_is_cleaned(self) -> None:
        folder, other = self.done("a"), self.work("b")
        task = {"title": "Quiz", "target": "main", "state": "open"}
        link = {"app": "claude", "id": ONE}
        self.registry({"version": 1, "extra": 1, "tasks": {
            "quiz": {**task, "branch": "a", "folder": str(folder), "handoff": "Remember the dates"},
            "b": {**task, "title": "B", "branch": "b", "folder": str(other)},
        }, "chats": {"a": [link], "b": [link]}})
        named = [{"app": "claude", "title": "Old", "archived": True}]
        with mock.patch("chat_names.named", side_effect=lambda found, names: named):
            with tc.locked_registry(self.common) as data:
                found = clean_up.look(tc, data, self.repo, ["Quiz"])
            self.assertEqual(found["ready"][0]["handoff"], "Remember the dates")
            result = self.direct(["Quiz"], found["plan"])
        saved = self.registry()
        self.assertEqual((sorted(saved["tasks"]), sorted(saved["chats"]), saved["extra"]), (["b"], ["b"], 1))
        self.assertIn("Remember the dates", clean_up.render(result))
        self.assertIn('"Old" (Claude, archived)', clean_up.render({"action": "clean_preview", **found}))
        self.assertNotIn(ONE, json.dumps([found, result]))

    def test_waits_for_the_task_list(self) -> None:
        self.bare("a")
        plan = self.preview()["plan"]
        with tc.locked_registry(self.common):
            process = subprocess.Popen(
                [sys.executable, str(SCRIPT), "--repo", str(self.repo), "--json", "clean", "a", "--apply", "--plan", plan],
                stdout=subprocess.PIPE, text=True,
            )
            time.sleep(1.5)
            self.assertIsNone(process.poll())
            self.assertIn("a", self.branches())
        output, _ = process.communicate(timeout=60)
        self.assertEqual(json.loads(output)["action"], "cleaned")
        self.assertNotIn("a", self.branches())

    def test_two_at_once(self) -> None:
        self.bare("a")
        plan = self.preview()["plan"]
        command = [sys.executable, str(SCRIPT), "--repo", str(self.repo), "--json", "clean", "a", "--apply", "--plan", plan]
        running = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for _ in range(2)]
        results = [json.loads(p.communicate(timeout=60)[0]) for p in running]
        self.assertEqual(sum(r.get("action") == "cleaned" for r in results), 1, results)

    def test_fetch_failure_stops(self) -> None:
        self.bare("a")
        plan = self.preview()["plan"]
        (self.base / "remote.git").rename(self.base / "gone.git")
        self.assertIn("Nothing was deleted", self.cli(self.repo, "clean", success=False)["error"])
        self.assertIn("Nothing was deleted", self.apply(plan, "a", success=False)["error"])
        self.assertIn("a", self.branches())

    def test_stale_copy_of_main_stops(self) -> None:
        self.bare("a")
        self.git(self.repo, "config", "remote.origin.fetch", "+refs/heads/other:refs/remotes/origin/other")
        self.git(self.repo, "push", "origin", "main:other")
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "main~1")
        self.assertIn("could not confirm", self.cli(self.repo, "clean", success=False)["error"])

    def test_redirected_git_stops(self) -> None:
        self.bare("a")
        with mock.patch.dict(os.environ, {"GIT_OBJECT_DIRECTORY": "/nowhere"}), self.assertRaises(tc.TrafficError):
            clean_up.run(tc, argparse.Namespace(branches=[], apply=False, plan=None), self.repo, self.common)

    def test_names(self) -> None:
        self.bare("a"), self.bare("b")
        task = {"title": "a", "folder": "/none", "target": "main", "branch": "b"}
        self.registry({"version": 1, "tasks": {"t": task}})
        self.assertIn("More than one branch", self.cli(self.repo, "clean", "a", success=False)["error"])
        self.assertEqual(self.ready(self.preview("t", "b")), ["b"])
        self.assertIn("could not find", self.cli(self.repo, "clean", "nope", success=False)["error"])
        self.registry({"version": 1, "tasks": {"t": {**task, "title": "Gone", "branch": "gone"}}})
        self.assertIn("does not exist any more", self.cli(self.repo, "clean", "Gone", success=False)["error"])
        self.registry({"version": 1, "tasks": {n: {**task, "title": "Same", "branch": n} for n in "ab"}})
        self.assertIn("More than one task", self.cli(self.repo, "clean", "same", success=False)["error"])
        self.assertEqual(self.ready(self.preview("Same (a)")), ["a"])  # The name on the map.

    def test_odd_branch_names(self) -> None:
        names = ("-x", "$(id);x", "@", "HEAD", "a'b")
        for number, name in enumerate(names):
            tmp = self.bare(f"tmp{number}")
            for where, text in (("refs", self.sha(f"refs/heads/{tmp}")), ("logs", (self.common / f"logs/refs/heads/{tmp}").read_text())):
                path = self.common / ("refs/heads" if where == "refs" else "logs/refs/heads") / name
                path.write_text(text + ("\n" if where == "refs" else ""))
            self.git(self.repo, "branch", "-D", tmp)
            found = self.cli(self.repo, "clean", "--", name)
            self.assertEqual(self.ready(found), [name], found)
            self.cli(self.repo, "clean", "--apply", "--plan", found["plan"], "--", name)
            self.assertFalse((self.common / "refs/heads" / name).exists())
        self.assertEqual(self.branches(), {"main"})


class AwkwardProjectTests(CleanFixture):
    def test_nested_project_in_a_tool_folder(self) -> None:
        folder = self.done("a")
        with (self.common / "info/exclude").open("a") as out:
            out.write("node_modules/\n")
        (folder / "node_modules").mkdir()
        plan = self.preview()["plan"]
        self.git(self.base, "init", str(folder / "node_modules/pkg"))
        self.assertEqual(self.reason("a"), "It has a separate Git project inside (node_modules/pkg)")
        item = {"name": "a", "branch": "a", "folder": str(folder), "sha": self.sha("a"), "unchecked": False, "trash": []}
        with self.assertRaises(clean_up.Stop) as caught:
            clean_up.recheck(tc, {"tasks": {}}, self.repo, "main", item)
        self.assertIn("separate Git project", str(caught.exception))
        self.apply(plan, "a", success=False)
        self.assertTrue((folder / "node_modules/pkg/.git").is_dir())

    def test_local_branch_named_like_the_remote_one(self) -> None:
        self.work("a")  # Not on GitHub.
        self.git(self.repo, "update-ref", "refs/heads/origin/main", "a")
        self.done("b")
        found = self.data()
        self.assertEqual([i["branch"] for i in found["clean"]["ready"]], ["b"])
        self.assertEqual(found["remote"], (0, 0))
        self.git(self.repo, "remote", "set-head", "origin", "main")
        self.assertEqual(tc.choose_base(self.repo, None)[1], "main")
        self.assertEqual(self.ready(self.preview()), ["b"])
        started = self.cli(self.repo, "start", "Fresh")
        self.assertEqual(self.sha("traffic/fresh"), self.sha("refs/remotes/origin/main"))
        self.assertFalse((Path(started["folder"]) / "a.txt").exists())

    def test_folder_deleted_by_hand(self) -> None:
        folder = self.done("a")
        folder.rename(self.base / "moved")
        data = self.data()
        self.assertEqual((data["clean"], data["loose"]), ({"ready": [], "held": [], "check": []}, []))
        self.assertEqual([p["branch"] for p in data["planes"] if p["missing"]], ["a"])
        found = self.preview()
        self.assertEqual([i["branch"] for i in found["held"]], ["a"])
        self.assertIn("Its folder is missing", self.reason("a", found))
        self.assertIn("a", self.git(self.repo, "worktree", "list").stdout)

    def test_left_out_for_uncommitted_changes(self) -> None:
        (self.done("a") / "new.txt").write_text("x")
        (self.work("b") / "new.txt").write_text("x")
        found = self.preview()
        self.assertEqual(found["left_out"], 1)
        self.assertIn("1 more finished branch was left out because it has changes that are not committed", clean_up.render(found))

    def test_force_pushed_origin(self) -> None:
        self.bare("a")
        plan = self.preview()["plan"]
        self.git(self.repo, "push", "--force", "origin", "main~1:main")
        found = self.preview()
        self.assertEqual(self.ready(found), [])
        self.assertIn("isn't finished", self.reason("a"))
        self.apply(plan, "a", success=False)
        self.assertIn("a", self.branches())

    def test_other_remotes_do_not_count(self) -> None:
        self.git(self.base, "init", "--bare", "-b", "main", str(self.base / "fork.git"))
        self.git(self.repo, "remote", "add", "fork", str(self.base / "fork.git"))
        folder = self.work("a")
        self.git(self.repo, "push", "fork", "a:main")
        self.git(self.repo, "fetch", "fork")
        self.git(folder, "branch", "--set-upstream-to", "fork/main")
        self.assertIn("isn't finished", self.reason("a"))
        self.ship("a")
        self.assertEqual(self.ready(self.preview()), ["a"])
        self.git(self.repo, "push", "--force", "fork", "main~1:main")
        self.git(self.repo, "fetch", "fork")
        self.assertIn("a", {i["branch"] for i in self.data()["clean"]["held"]} | {i["branch"] for i in self.data()["clean"]["ready"]})
        forked = self.remote_refs()
        self.git(self.repo, "update-ref", "refs/remotes/fork/main", "a~1")
        self.assertIn('follow "fork/main"', self.reason("a"))
        self.assertEqual(self.remote_refs(), forked)

    def test_names_that_differ_only_in_capitals(self) -> None:
        self.bare("work")
        self.git(self.repo, "pack-refs", "--all")
        with (self.common / "packed-refs").open("a") as out:
            out.write(f"{self.sha('main')} refs/heads/zork\n")
        text = (self.common / "packed-refs").read_text().replace("refs/heads/zork", "refs/heads/Work")
        rows = sorted((r for r in text.splitlines() if r and r[0] not in "#^"), key=lambda r: r.split(" ")[1])
        (self.common / "packed-refs").write_text("# pack-refs with: sorted\n" + "\n".join(rows) + "\n")
        self.assertEqual(self.reason("work"), 'Another branch has almost the same name ("Work")')

    def test_many_tracked_branches_are_quick(self) -> None:
        sha = self.sha("main")
        self.git(self.repo, "push", "origin", "main:shared")
        self.git(self.repo, "fetch", "origin")
        rows, config = [], []
        for number in range(300):
            rows.append(f"{sha} refs/heads/b{number}\n")
            rows.append(f"{sha} refs/remotes/origin/b{number}\n")
            config.append(f'[branch "b{number}"]\n\tremote = origin\n\tmerge = refs/heads/b{number}\n')
        process = subprocess.run(["git", "-C", str(self.repo), "update-ref", "--stdin"], input="".join(
            f"create {row.split()[1]} {sha}\n" for row in rows), text=True, check=True)
        self.assertEqual(process.returncode, 0)
        with (self.common / "config").open("a") as out:
            out.write("".join(config))
        real, calls = clean_check.subprocess.run, []

        def counted(*args, **kwargs):
            calls.append(args)
            return real(*args, **kwargs)

        with mock.patch.object(clean_check.subprocess, "run", side_effect=counted):
            started = time.monotonic()
            clean_check.snapshot(self.repo, tc.worktrees(self.repo), "main", {})
            spent = time.monotonic() - started
        self.assertLess(len(calls), 15)
        self.assertLess(spent, 3)


class NeverUsedTests(CleanFixture):
    """Branches that never had commits of their own, on GitHub's main, so plain `git branch -d` loses nothing."""

    def aged(self, *args: str, days: float = 2) -> None:
        """Run Git as if it were some days ago, so the branch's history says it was made then."""
        when = f"@{int(time.time() - days * 86400)} +0000"
        env = {**os.environ, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, check=True, env=env)

    def test_old_unused_branches_are_ready(self) -> None:
        self.aged("branch", "empty")
        folder = self.base / "folder-unused"
        self.aged("worktree", "add", "-b", "unused", str(folder))
        data = self.data()
        self.assertEqual([i["branch"] for i in data["clean"]["ready"]], ["empty", "unused"])
        self.assertEqual((data["clean"]["held"], data["clean"]["check"], data["loose"]), ([], [], []))
        found = self.preview()
        self.assertEqual(self.ready(found), ["empty", "unused"])
        self.apply(found["plan"], "empty", "unused")
        self.assertEqual(self.branches(), {"main"})
        self.assertFalse(folder.exists())

    def test_new_unused_branch_is_held(self) -> None:
        self.git(self.repo, "branch", "fresh")
        self.git(self.repo, "worktree", "add", "-b", "started", str(self.base / "started"))
        data = self.data()
        held = {i["branch"]: i["reason"] for i in data["clean"]["held"]}
        self.assertEqual(held, {"fresh": clean_check.NEW, "started": clean_check.NEW})
        self.assertEqual((data["clean"]["ready"], data["loose"]), ([], []))
        self.assertEqual(self.reason("fresh"), clean_check.NEW)
        self.assertEqual(clean_check.NEW, "It was made in the last day and has no commits yet")

    def test_unknown_age_is_held(self) -> None:
        self.aged("branch", "empty")
        (self.common / "logs/refs/heads/empty").unlink()
        self.assertEqual(self.reason("empty", self.data()["clean"]), clean_check.NO_AGE)

    def test_unused_branch_not_on_github_is_loose(self) -> None:
        self.commit(self.repo, "local.txt", "x\n", "Only here")
        self.aged("branch", "here")
        data = self.data()
        self.assertEqual([i["branch"] for i in data["loose"]], ["here"])
        self.assertEqual(data["clean"]["ready"], [])

    def test_held_for_usual_reasons_too(self) -> None:
        self.aged("branch", "empty")
        self.registry({"version": 1, "tasks": {}, "chats": {"empty": [{"app": "codex", "id": ONE}]}})
        self.assertEqual(self.reason("empty"), "Its Codex chat may be open")


class CopyTests(CleanFixture):
    """Branches whose work reached main as separate copies (a squash merge), so only `git branch -D` deletes them."""

    def squashed(self, name: str, keep_folder: bool = True) -> Path:
        folder = self.work(name)
        self.git(self.repo, "merge", "--squash", name)
        self.git(self.repo, "commit", "-m", f"Squashed {name}")
        self.ship()
        if not keep_folder:
            self.git(self.repo, "worktree", "remove", str(folder))
        return folder

    def test_copies_are_listed_to_check(self) -> None:
        folder = self.squashed("squash")
        self.squashed("bare", keep_folder=False)
        data = self.data()
        self.assertEqual(data["clean"]["check"], [
            {"name": "bare", "branch": "bare", "folder": None, "chats": [], "sha": self.sha("bare"), "ahead": 1, "reason": ""},
            {"name": "squash", "branch": "squash", "folder": str(folder), "chats": [], "sha": self.sha("squash"), "ahead": 1, "reason": ""},
        ])
        self.assertEqual((data["clean"]["ready"], data["clean"]["held"], data["loose"]), ([], [], []))

    def test_copies_are_not_in_the_usual_plan(self) -> None:
        self.bare("a")
        self.squashed("squash")
        found = self.preview()
        self.assertEqual(self.ready(found), ["a"])
        self.assertEqual([(i["branch"], i["in_plan"]) for i in found["check"]], [("squash", False)])
        self.assertEqual(found["plan"], self.preview("a")["plan"])
        text = clean_up.render(found)
        self.assertIn("Already in main as separate copies (check first, then delete):", text)
        self.assertIn("confirm nothing is left to add", text)
        self.assertIn("nothing was deleted", self.apply(found["plan"], "a", "squash", success=False)["error"])
        self.assertIn("squash", self.branches())
        alone = self.preview()
        alone_plan = self.apply(alone["plan"], "a")
        self.assertEqual([i["branch"] for i in alone_plan["deleted"]], ["a"])
        self.assertIsNone(self.preview()["plan"])  # A copy alone is never in the plan unless named.
        self.assertIn("squash", self.branches())

    def test_named_copy_is_deleted_with_a_way_back(self) -> None:
        folder = self.squashed("squash")
        sha = self.sha("squash")
        remote = self.remote_refs()
        found = self.preview("squash")
        self.assertEqual(found["ready"], [])
        self.assertEqual([(i["branch"], i["sha"], i["ahead"], i["in_plan"]) for i in found["check"]], [("squash", sha, 1, True)])
        self.assertTrue(found["plan"])
        text = clean_up.render(found)
        self.assertIn(f"git branch -- squash {sha}", text)
        self.assertIn("recoverable", text)
        result = self.apply(found["plan"], "squash")
        self.assertEqual([i["branch"] for i in result["deleted"]], ["squash"])
        self.assertNotIn("squash", self.branches())
        self.assertFalse(folder.exists())
        self.assertEqual(self.remote_refs(), remote)
        text = clean_up.render(result)
        self.assertIn(f"git branch -- squash {sha}", text)
        self.assertIn("recoverable", text)
        self.git(self.repo, "branch", "squash", sha)  # And it really can be brought back.

    def test_copy_that_moved_after_the_list_is_kept(self) -> None:
        folder = self.squashed("squash")
        plan = self.preview("squash")["plan"]
        self.commit(folder, "squash.txt", "squash\nmore\n", "More")
        self.assertIn("nothing was deleted", self.apply(plan, "squash", success=False)["error"])
        self.assertIn("squash", self.branches())
        self.assertTrue(folder.is_dir())

    def test_copy_that_moves_during_apply_is_kept(self) -> None:
        folder = self.squashed("squash", keep_folder=False)
        self.git(self.repo, "worktree", "add", str(folder), "squash")
        plan, real = self.preview("squash")["plan"], clean_up.recheck_copy
        change = lambda: self.commit(folder, "late.txt", "late\n", "Late")  # noqa: E731
        with mock.patch.object(clean_up, "recheck_copy", side_effect=lambda *a: (change(), real(*a))[1]):
            with self.assertRaises(tc.TrafficError) as caught:
                self.direct(["squash"], plan)
        self.assertIn("changed while", str(caught.exception))
        self.assertIn("squash", self.branches())
        self.assertTrue(folder.is_dir())

    def test_copy_with_more_to_add_is_not_listed(self) -> None:
        folder = self.squashed("squash")
        self.commit(folder, "extra.txt", "extra\n", "Extra")
        data = self.data()
        self.assertEqual(data["clean"]["check"], [])
        self.assertIn("isn't finished", self.reason("squash"))
        self.git(self.repo, "worktree", "remove", str(folder))
        data = self.data()
        self.assertEqual((data["clean"]["check"], [i["branch"] for i in data["loose"]]), ([], ["squash"]))

    def test_copy_held_for_usual_reasons(self) -> None:
        folder = self.squashed("squash")
        self.registry({"version": 1, "tasks": {}, "chats": {"squash": [{"app": "codex", "id": ONE}]}})
        data = self.data({"squash": [{"app": "codex", "title": "Q", "archived": False}]})
        self.assertEqual([(i["branch"], i["reason"]) for i in data["clean"]["held"]], [("squash", 'Its chat "Q" is open')])
        self.assertEqual(data["clean"]["check"], [])
        self.assertEqual(self.reason("squash"), "Its Codex chat may be open")
        self.registry({"version": 1, "tasks": {}, "chats": {}})
        (folder / "new.txt").write_text("new")
        self.assertEqual(self.reason("squash"), clean_up.NOT_COMMITTED)
        self.assertIn("squash", self.branches())

    def test_main_is_never_a_copy(self) -> None:
        self.squashed("squash")
        self.git(self.repo, "branch", "-f", "release", "squash")
        self.registry({"version": 1, "tasks": {"t": {"branch": "t", "title": "T", "folder": "/none", "target": "release"}}})
        self.assertEqual([i["branch"] for i in self.preview()["check"]], ["squash"])
        self.assertIn("other work is added to it", self.reason("release"))


class CodeTests(unittest.TestCase):
    def test_no_force_anywhere(self) -> None:
        for path in sorted(SCRIPTS.glob("clean_*.py")):
            text = path.read_text(encoding="utf-8")
            for banned in (
                "--force", '"-f"', '"-M"', "rmtree", "shutil", "os.remove", "unlink", "rmdir", '"rm"', '"push"', '"reset"', "shell=True",
                '"update-ref"', '"prune"', '"clean"]',
            ):
                self.assertNotIn(banned, text.replace('found["clean"]', ""), path.name)

    def test_force_only_for_copies_checked_again(self) -> None:
        """`git branch -D` is written once, and only after the copy was checked again just before."""
        for path in sorted(SCRIPTS.glob("clean_*.py")):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count('"-D"'), 1 if path.name == "clean_up.py" else 0, path.name)
        text = (SCRIPTS / "clean_up.py").read_text(encoding="utf-8")
        self.assertIn('COPY_DELETE = ("branch", "-D", "--")', text)
        self.assertEqual(text.count("COPY_DELETE"), 2)


if __name__ == "__main__":
    unittest.main()

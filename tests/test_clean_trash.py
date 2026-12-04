"""Tests for moving dist folders to the Trash. Every test uses a pretend Trash in a temporary folder."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import clean_files  # noqa: E402
import clean_trash  # noqa: E402
import clean_up  # noqa: E402
import traffic_control as tc  # noqa: E402
from test_clean_up import CleanFixture  # noqa: E402

# Stands in for /usr/bin/trash: the same options, the same words, and never overwrites.
FAKE = """#!{python}
import os, sys
options, (path,) = sys.argv[1:-1], sys.argv[-1:]
assert options == ["-s", "-v"] and os.path.isabs(path), sys.argv
at, number = os.path.join({bin!r}, os.path.basename(path)), 1
while os.path.lexists(at):
    number += 1
    at = os.path.join({bin!r}, os.path.basename(path) + " " + str(number))
os.rename(path, at)
print('# Moved "' + path + '" to "' + at + '"')
"""


class TrashFixture(CleanFixture):
    def setUp(self) -> None:
        super().setUp()
        self.bin = self.base / "Pretend Trash"
        self.bin.mkdir()
        self.tool = self.base / "trash-tool"
        self.tool.write_text(FAKE.format(python=sys.executable, bin=str(self.bin)))
        self.tool.chmod(0o755)
        for name, value in (("TOOL", str(self.tool)), ("PLATFORM", "darwin")):
            patch = mock.patch.object(clean_trash, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        (self.repo / ".gitignore").write_text(".env\ndist/\nnode_modules/\npart/dist/*\n")
        self.git(self.repo, "commit", "-am", "Ignore")
        self.ship()

    def dist(self, folder: Path, where: str = "dist", text: str = "built") -> Path:
        path = folder / where
        path.mkdir(parents=True)
        (path / "app.js").write_text(text)
        return path

    def look(self, *names: str) -> dict:
        with tc.locked_registry(self.common) as data:
            return clean_up.look(tc, data, self.repo, list(names))

    def stopped(self, names: list[str], plan: str) -> tc.TrafficError:
        with self.assertRaises(tc.TrafficError) as caught:
            self.direct(names, plan)
        return caught.exception

    def in_bin(self) -> list[str]:
        return sorted(p.name for p in self.bin.iterdir())


class ChatWarningTests(TrashFixture):
    def test_says_chats_lose_a_deleted_folder(self) -> None:
        item = {"name": "a", "branch": "a", "sha": "0" * 40, "folder": "/f", "chats": [], "trash": [], "handoff": ""}
        result = {"action": "clean_preview", "ready": [item], "held": [], "warnings": [], "left_out": 0, "plan": None}
        self.assertIn(clean_up.CHATS_STAY, clean_up.render(result))
        self.assertNotIn(clean_up.CHATS_STAY, clean_up.render({**result, "ready": [{**item, "folder": None}]}))


class TrashTests(TrashFixture):
    def test_preview_says_so_and_moves_nothing(self) -> None:
        dist = self.dist(self.done("a"))
        self.done("plain")
        self.assertEqual([i["branch"] for i in self.data()["clean"]["ready"]], ["a", "plain"])
        self.assertEqual(sorted(self.data()["clean"]["ready"][0]), ["branch", "chats", "folder", "name", "reason"])
        found = self.look()
        self.assertEqual([i["trash"] for i in found["ready"]], [["dist"], []])
        text = clean_up.render({"action": "clean_preview", **found})
        self.assertEqual(text.count("Its `dist` folder goes to the Trash"), 1)
        self.assertTrue(dist.is_dir())

    def test_moved_then_deleted(self) -> None:
        folder = self.done("a")
        self.dist(folder)
        result = self.direct(["a"], self.look("a")["plan"])
        self.assertEqual(result["deleted"][0]["trashed"], [{"path": "dist", "now": str(self.bin / "dist")}])
        self.assertEqual((self.bin / "dist/app.js").read_text(), "built")
        self.assertFalse(folder.exists())
        self.assertNotIn("a", self.branches())
        text = clean_up.render(result)
        self.assertIn("Its dist folder is in the Trash until you empty it.", text)
        self.assertIn(str(self.bin / "dist"), text)

    def test_two_and_nested(self) -> None:
        folder = self.work("a")
        (folder / "-p").mkdir()
        (folder / "-p/kept").write_text("x")
        self.git(folder, "add", "--", "-p")
        self.git(folder, "commit", "-m", "P")
        self.ship("a")
        self.dist(folder), self.dist(folder, "-p/dist", "other")
        found = self.look("a")
        self.assertEqual(found["ready"][0]["trash"], ["-p/dist", "dist"])
        self.assertIn("Its `-p/dist` folder goes to the Trash", clean_up.render({"action": "clean_preview", **found}))
        result = self.direct(["a"], found["plan"])
        self.assertEqual(len(result["deleted"][0]["trashed"]), 2)
        self.assertEqual(self.in_bin(), ["dist", "dist 2"])
        self.assertIn("Its dist folders are in the Trash until you empty it.", clean_up.render(result))

    def test_a_name_already_in_the_trash_is_not_overwritten(self) -> None:
        self.dist(self.bin, text="older")
        self.dist(self.done("a"))
        result = self.direct(["a"], self.look("a")["plan"])
        self.assertEqual((self.bin / "dist/app.js").read_text(), "older")
        self.assertEqual(result["deleted"][0]["trashed"][0]["now"], str(self.bin / "dist 2"))

    def test_the_same_dist_in_main_goes_to_the_trash_too(self) -> None:
        self.dist(self.repo)
        self.dist(self.done("a"))
        self.assertEqual(self.look("a")["ready"][0]["trash"], ["dist"])


class TrashHeldTests(TrashFixture):
    def test_partly_ignored(self) -> None:
        folder = self.done("a")
        self.dist(folder, "part/dist")
        self.assertIn("files Git ignores", self.reason("a"))

    def test_only_its_contents_are_ignored(self) -> None:
        (self.repo / ".gitignore").write_text(".env\n")
        self.git(self.repo, "commit", "-am", "Less")
        folder = self.done("a")
        (folder / "dist").mkdir()
        (folder / "dist/.env").write_text("x")
        self.assertIn("files Git ignores (dist)", self.reason("a"))

    def test_folder_that_ignores_itself(self) -> None:
        (self.repo / ".gitignore").write_text(".env\n")
        self.git(self.repo, "commit", "-am", "Less")
        folder = self.done("a")
        (self.dist(folder) / ".gitignore").write_text("*")
        self.assertIn("files Git ignores (dist)", self.reason("a"))

    def test_tracked_file_inside(self) -> None:
        folder = self.work("a")
        (self.dist(folder) / "kept.js").write_text("x")
        self.git(folder, "add", "-f", "dist/kept.js")
        self.git(folder, "commit", "-m", "Kept")
        self.ship("a")
        self.assertIn("files Git ignores (dist/app.js)", self.reason("a"))

    def test_links_and_plain_files_are_not_folders(self) -> None:
        for kind in ("link", "file"):
            (self.repo / ".gitignore").write_text("dist\n")
            self.git(self.repo, "commit", "-am", kind, "--allow-empty")
            folder = self.done(kind)
            if kind == "link":
                (folder / "dist").symlink_to(self.base)
                self.assertEqual(self.look(kind)["ready"][0]["trash"], [])  # Only the link goes.
            else:
                (folder / "dist").write_text("x")
                self.assertIn("files Git ignores (dist)", self.reason(kind))

    def test_git_project_inside(self) -> None:
        folder = self.done("a")
        dist = self.dist(folder)
        self.git(self.base, "init", str(dist))
        self.assertIn("separate Git project inside (dist)", self.reason("a"))
        (dist / ".git").rename(self.base / "moved")
        self.git(self.base, "init", str(dist / "deep/one"))
        self.assertIn("separate Git project inside (dist/deep/one)", self.reason("a"))

    def test_walk_that_cannot_finish(self) -> None:
        self.dist(self.done("a"))
        with mock.patch.object(clean_files, "WALK_SECONDS", -1):
            self.assertIn("couldn't look through", self.look("a")["held"][0]["reason"])

    def test_other_private_file(self) -> None:
        folder = self.done("a")
        self.dist(folder)
        (folder / ".env").write_text("x")
        self.assertEqual(self.reason("a"), "It has files Git ignores (.env)")

    def test_no_trash_here(self) -> None:
        self.dist(self.done("a"))
        for name, value in (("TOOL", str(self.base / "none")), ("PLATFORM", "linux")):
            with mock.patch.object(clean_trash, name, value):
                self.assertEqual(self.look("a")["held"][0]["reason"], clean_trash.NO_TRASH)
        real = os.lstat
        with mock.patch.object(clean_trash, "home_device", return_value=real(self.base).st_dev + 1):
            self.assertEqual(self.look("a")["held"][0]["reason"], clean_trash.NO_TRASH)

    def test_plan_follows_dist(self) -> None:
        folder = self.done("a")
        without = self.look("a")["plan"]
        dist = self.dist(folder)
        plan = self.look("a")["plan"]
        self.assertNotEqual(plan, without)
        self.assertIn("nothing was deleted", str(self.stopped(["a"], without)))
        dist.rename(self.base / "away")
        self.assertIn("nothing was deleted", str(self.stopped(["a"], plan)))
        self.assertTrue(folder.is_dir())
        self.assertEqual(self.in_bin(), [])


class TrashFailureTests(TrashFixture):
    def test_move_fails(self) -> None:
        folder, other = self.done("a"), self.done("b")
        dist = self.dist(folder)
        self.tool.write_text("#!/bin/sh\necho no room >&2\nexit 1\n")
        error = self.stopped(["a", "b"], self.look()["plan"])
        self.assertIn("no room", str(error))
        self.assertTrue(dist.is_dir() and other.is_dir())
        self.assertEqual(self.branches(), {"main", "a", "b"})
        self.assertEqual(error.details["failed"]["trashed"], [])

    def test_a_tool_that_claims_success_is_checked(self) -> None:
        dist = self.dist(self.done("a"))
        self.tool.write_text("#!/bin/sh\nexit 0\n")
        error = self.stopped(["a"], self.look("a")["plan"])
        self.assertEqual(error.details["failed"]["trashed"], [])
        self.assertTrue(dist.is_dir())
        self.tool.write_text(f'#!/bin/sh\nmv "$3" "{self.bin}/x"\necho \'Moved "a" to "/nowhere/dist"\'\n')
        error = self.stopped(["a"], self.look("a")["plan"])
        self.assertEqual(error.details["failed"]["trashed"], [{"path": "dist", "now": None}])
        self.assertIn("a", self.branches())

    def test_moved_but_the_tool_failed_afterwards(self) -> None:
        self.dist(self.done("a"))
        self.tool.write_text(f'#!/bin/sh\nmv "$3" "{self.bin}/x"\nexit 1\n')
        error = self.stopped(["a"], self.look("a")["plan"])
        self.assertEqual(error.details["failed"]["trashed"], [{"path": "dist", "now": None}])

    def test_second_move_fails(self) -> None:
        folder = self.work("a")
        (folder / "p").mkdir()
        (folder / "p/kept").write_text("x")
        self.git(folder, "add", "p")
        self.git(folder, "commit", "-m", "P")
        self.ship("a")
        self.dist(folder), self.dist(folder, "p/dist")
        real = clean_trash.send

        def send(path: Path) -> str | None:
            if path.parent.name == "p":
                raise clean_trash.TrashError("stuck")
            return real(path)

        with mock.patch.object(clean_trash, "send", side_effect=send):
            error = self.stopped(["a"], self.look("a")["plan"])
        self.assertEqual(error.details["failed"]["trashed"], [{"path": "dist", "now": str(self.bin / "dist")}])
        for words in ("stuck", str(self.bin / "dist"), "Put Back", "build"):
            self.assertIn(words, str(error))
        self.assertTrue((folder / "p/dist").is_dir())
        self.assertIn("a", self.branches())

    def test_removing_the_folder_fails_after_the_move(self) -> None:
        folder = self.done("a")
        self.dist(folder)
        for stage, gone in (("worktree", False), ("branch", True)):
            plan, real = self.look("a")["plan"], clean_up.attempt
            fail = lambda t, h, *a: "no thanks" if stage in a else real(t, h, *a)  # noqa: B023,E731
            with mock.patch.object(clean_up, "attempt", side_effect=fail):
                error = self.stopped(["a"], plan)
            self.assertEqual(error.details["failed"]["folder_deleted"], gone)
            self.assertEqual(error.details["failed"]["trashed"][0]["path"], "dist")
            self.assertIn("Trash", str(error))
            if not gone:
                self.dist(folder)

    def test_change_between_the_move_and_the_removal(self) -> None:
        for number, name in enumerate(("new.txt", ".env", "dist")):
            folder = self.done(f"a{number}")
            self.dist(folder)
            real = clean_trash.send

            def send(path: Path) -> str | None:
                now = real(path)
                self.dist(folder) if name == "dist" else (folder / name).write_text("x")  # noqa: B023
                return now

            plan = self.look(f"a{number}")["plan"]
            with mock.patch.object(clean_trash, "send", side_effect=send):
                error = self.stopped([f"a{number}"], plan)
            self.assertEqual(len(error.details["failed"]["trashed"]), 1)
            self.assertTrue((folder / name).exists())
            self.assertIn(f"a{number}", self.branches())

    def test_dist_made_again_during_the_last_checks(self) -> None:
        for start_with_dist in (True, False):
            with self.subTest(start_with_dist):
                name = f"again-{start_with_dist}".lower()
                folder = self.done(name)
                if start_with_dist:
                    self.dist(folder)
                plan, real = self.look(name)["plan"], clean_up.recheck

                def late(tools, data, root, target, item):
                    found = real(tools, data, root, target, item)
                    if not item["trash"] and not (folder / "dist").exists():
                        self.dist(folder, text="new")
                    return found

                with mock.patch.object(clean_up, "recheck", late):
                    error = self.stopped([name], plan)
                self.assertIn(clean_up.MOVED, str(error))
                self.assertEqual((folder / "dist/app.js").read_text(), "new")
                self.assertEqual(len(error.details["failed"]["trashed"]), int(start_with_dist))

    def test_dist_made_again_right_after_the_move_is_still_reported(self) -> None:
        self.tool.write_text(self.tool.read_text() + "os.mkdir(path)\n")
        folder = self.done("a")
        self.dist(folder)
        error = self.stopped(["a"], self.look("a")["plan"])
        self.assertIn(clean_trash.CHANGED, str(error))
        self.assertEqual([t["path"] for t in error.details["failed"]["trashed"]], ["dist"])
        self.assertTrue(folder.exists())

    def test_last_look_before_each_move(self) -> None:
        folder = self.done("a")
        dist = self.dist(folder)
        self.git(self.base, "init", str(dist))
        with self.assertRaises(clean_trash.TrashError):
            clean_trash.check(folder, "dist")
        (dist / ".git").rename(self.base / "g")
        clean_trash.check(folder, "dist")
        dist.rename(self.base / "d")
        dist.symlink_to(self.base / "d")
        with self.assertRaises(clean_trash.TrashError):
            clean_trash.check(folder, "dist")
        (folder / "up").symlink_to(self.base)
        (self.base / "dist").mkdir()
        with self.assertRaises(clean_trash.TrashError):
            clean_trash.check(folder, "up/dist")

    def test_list_must_still_match(self) -> None:
        folder = self.done("a")
        self.dist(folder)
        item = {"name": "a", "branch": "a", "folder": str(folder), "sha": self.sha("a"), "unchecked": False, "trash": []}
        with self.assertRaises(clean_up.Stop) as caught:
            clean_up.recheck(tc, {"tasks": {}}, self.repo, "main", item)
        self.assertEqual(str(caught.exception), clean_up.MOVED)

    def test_trouble_running_the_tool(self) -> None:
        dist = self.dist(self.done("a"))
        for problem in (OSError("x"), subprocess.TimeoutExpired("trash", 1)):
            with mock.patch.object(clean_trash.subprocess, "run", side_effect=problem), self.assertRaises(clean_trash.TrashError):
                clean_trash.send(dist)
        self.assertTrue(dist.is_dir())

    def test_only_the_system_tool(self) -> None:
        source = Path(clean_trash.__file__).read_text(encoding="utf-8")
        self.assertIn('TOOL = "/usr/bin/trash"', source)
        self.assertNotIn("os.rename", source)


if __name__ == "__main__":
    unittest.main()

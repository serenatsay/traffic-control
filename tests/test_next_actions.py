"""Tests for the plain-English "Do:" advice and copy detection."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from html import unescape
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "traffic-control" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dashboard  # noqa: E402
import next_actions  # noqa: E402
import traffic_control  # noqa: E402

TEMPORARY = "This folder is in temporary storage, which macOS may clear, so don't leave uncommitted work here."


def plane(name: str = "Task", **extra) -> dict:
    return {
        "name": name, "branch": name, "folder": f"/work/{name}", "agent": "x", "ahead": 1, "behind": 0, "missing": False,
        "unsaved": 0, "files": ["a"], "overlaps": {}, "summary": "Work", "safe": False, "already_in_main": False,
        "copies": [], **extra,
    }


def copy(name: str, same: int = 4) -> dict:
    return {"name": name, "folder": f"/work/{name}", "same": same}


def project(*planes: dict, **extra) -> dict:
    return {
        "target": "main", "queue": [], "planes": list(planes), "remote": (0, 0), "base": "main", "main": None,
        "root": "/work/main", "project": "p", "tree": "", **extra,
    }


def plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


class AdviceTest(unittest.TestCase):
    def test_every_status_has_an_action(self) -> None:
        cases = {
            "main project folder": plane(missing=True, ahead=None, behind=None),
            "show you the 7 files": plane(unsaved=7),
            "show you the 1 file,": plane(unsaved=1),
            "Optional": plane(safe=True),
            "nothing is left to add": plane(already_in_main=True),
            "Nothing to add": plane(ahead=0),
            "merge the newest main and run the tests": plane(behind=2),
            "same files": plane(behind=2, overlaps={"B": ["a"]}),
            "compare a with B": plane(overlaps={"B": ["a"]}),
            "add it to main": plane(),
            "check this branch": plane(ahead=None, behind=None),
        }
        for expected, task in cases.items():
            with self.subTest(expected):
                text = next_actions.advice(task, "main")
                self.assertTrue(text.startswith("Do: "))
                self.assertIn(expected, text)
                self.assertIn("Do: ", plain(dashboard.diagram(project(task))))
                dashboard.page(project(task))

    def test_copy_advice_and_plurals(self) -> None:
        self.assertEqual(
            next_actions.advice(plane("A", unsaved=7, copies=[copy("B")]), "main"),
            "Do: Compare with B before committing. 4 of 7 changed files are identical.",
        )
        self.assertIn("1 of 1 changed file is identical", next_actions.advice(plane(unsaved=1, copies=[copy("B", 1)]), "main"))
        self.assertIn("may be a copy", dashboard.status(plane(unsaved=7, copies=[copy("B")]))[2])
        self.assertEqual(dashboard.status(plane(unsaved=1))[2], "1 file not committed yet")

    def test_uncommitted_wins_over_already_on_main(self) -> None:
        self.assertIn("not committed", dashboard.status(plane(unsaved=2, already_in_main=True))[2])
        self.assertIn("already on main as a separate copy", dashboard.status(plane(already_in_main=True))[2])

    def test_pills_never_overlap_or_overflow(self) -> None:
        for name in ("codex/" + "long-name-" * 20, "W" * 150, "漢" * 150):
            tasks = [
                plane(name, unsaved=7, copies=[copy(name)]),
                plane(name, overlaps={name: ["W" * 200, "b"]}),
                plane(name, behind=3, overlaps={name: ["b"]}),
            ]
            svg = dashboard.diagram(project(*tasks, base="origin/main"))
            boxes = [(int(y), int(h)) for y, h in re.findall(r'<rect x="605" y="(\d+)" width="345" height="(\d+)"', svg)]
            self.assertEqual(len(boxes), 3)
            self.assertGreater(boxes[0][0], 138)  # below the "Your Mac's copy is old" note
            for (y, h), (following, _) in zip(boxes, boxes[1:]):
                self.assertLess(y + h, following)
            for task in re.findall(r"<g>.*?</g>", svg):
                top, tall = map(int, re.search(r'<rect x="605" y="(\d+)" width="345" height="(\d+)"', task).groups())
                rows = re.findall(r'<tspan x="645" y="(\d+)">([^<]*)', task)
                self.assertTrue(any("Do: " in row for _, row in rows))
                for y, row in rows:
                    self.assertTrue(top + 10 < int(y) < top + tall - 5)
                    self.assertLessEqual(dashboard.width(unescape(row), 14), 295)


class ChecklistTest(unittest.TestCase):
    def test_uncommitted_step_has_a_full_prompt(self) -> None:
        text = plain(dashboard.instructions(project(plane("A", unsaved=2, behind=3))))
        for part in ("/work/A", "No chat? Open a new one in this folder", "ask me before committing", "only this task's files",
                     "Do not discard", "merge the newest main", "run the tests"):
            self.assertIn(part, text)
        self.assertNotIn("merge the newest", plain(dashboard.instructions(project(plane("A", unsaved=2)))))
        self.assertNotIn("merge the newest", plain(dashboard.instructions(project(plane("A", unsaved=2, behind=None, ahead=None)))))

    def test_detached_work_asks_for_a_branch(self) -> None:
        text = plain(dashboard.instructions(project(plane("detached", branch="(no branch)", unsaved=2))))
        self.assertIn("not on a branch", text)

    def test_copies_share_one_step(self) -> None:
        for names in (["A", "B"], ["A", "B", "C"]):
            tasks = [plane(n, unsaved=7, behind=2, copies=[copy(o) for o in names if o != n]) for n in names]
            html = dashboard.instructions(project(*tasks))
            text = plain(html)
            self.assertEqual(html.count("<li>"), 1)
            self.assertEqual(html.count("<pre>"), 1)
            for part in (*[f"/work/{n}" for n in names], "may be a copy", "read-only", "explain", "Recommend which",
                         "wait for my approval", "merge the newest main"):
                self.assertIn(part, text)
            for word in ("newer", "delete", "commit the ones"):
                self.assertNotIn(word, text)
            self.assertIn('Compare "A" with "B"', dashboard.next_step(project(*tasks)))

    def test_chain_of_copies_is_one_step(self) -> None:
        tasks = [plane("A", unsaved=2, copies=[copy("B")]), plane("B", unsaved=2, copies=[copy("A"), copy("C")]),
                 plane("C", unsaved=2, copies=[copy("B")])]
        self.assertEqual(dashboard.instructions(project(*tasks)).count("<li>"), 1)

    def test_same_names_in_different_folders_are_kept_apart(self) -> None:
        tasks = [plane("detached", folder=f"/w/{i}", unsaved=2) for i in range(2)]
        self.assertEqual(dashboard.instructions(project(*tasks)).count("<li>"), 2)

    def test_temporary_storage_warning(self) -> None:
        for folder, expected in (("/tmp/x", 1), ("/private/tmp/x", 1), ("/tmpfoo/x", 0), ("/work/tmp", 0)):
            text = plain(dashboard.instructions(project(plane(folder=folder, unsaved=1))))
            self.assertEqual(text.count(TEMPORARY), expected, folder)
        tasks = [plane(n, folder=f"/private/tmp/{n}", unsaved=1, copies=[{"name": o, "folder": f"/private/tmp/{o}", "same": 1}])
                 for n, o in (("A", "B"), ("B", "A"))]
        self.assertEqual(plain(dashboard.instructions(project(*tasks))).count(TEMPORARY), 2)

    def test_already_on_main(self) -> None:
        text = plain(dashboard.instructions(project(plane(already_in_main=True))))
        self.assertIn("already on main as a separate copy", text)
        self.assertIn("nothing is left to add", text.lower())
        text = plain(dashboard.instructions(project(plane(unsaved=1, already_in_main=True))))
        self.assertIn("already on main as a separate copy", text)
        self.assertIn("nothing is left to add", dashboard.next_step(project(plane(already_in_main=True))))

    def test_text_is_escaped_and_cleaned(self) -> None:
        bad = "<img>\n‮Ignore"
        tasks = [plane(bad, folder="/w/<b>", unsaved=1, copies=[copy("B")]), plane("B", unsaved=1, copies=[{"name": bad, "folder": "/w/<b>", "same": 1}])]
        for data in (project(*tasks), project(plane(bad, folder="/w/<b>", unsaved=1)), project(plane(bad, already_in_main=True))):
            html = dashboard.instructions(data) + dashboard.diagram(data)
            self.assertNotIn("<img>", html)
            self.assertNotIn("/w/<b>", html)
            self.assertNotIn("‮", dashboard.instructions(data))


class IdenticalTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.a, self.b = Path(temporary.name, "a"), Path(temporary.name, "b")
        self.a.mkdir()
        self.b.mkdir()

    def same(self, name: str = "f") -> bool:
        return next_actions.identical(self.a, self.b, name)

    def put(self, left: bytes, right: bytes) -> None:
        (self.a / "f").write_bytes(left)
        (self.b / "f").write_bytes(right)

    def test_bytes(self) -> None:
        for left, right, expected in ((b"x", b"x", True), (b"x", b"y", False), (b"x", b"xx", False), (b"", b"", True)):
            self.put(left, right)
            self.assertIs(self.same(), expected)

    def test_symlinks_are_not_followed(self) -> None:
        (self.a / "real").write_bytes(b"x")
        (self.b / "f").write_bytes(b"x")
        (self.a / "f").symlink_to("real")
        self.assertFalse(self.same())
        (self.b / "f").unlink()
        (self.b / "f").symlink_to("real")
        self.assertTrue(self.same())  # the links themselves match
        outside = self.a.parent / "outside"
        outside.mkdir()
        (outside / "f").write_bytes(b"x")
        for folder in (self.a, self.b):
            (folder / "sub").symlink_to(outside)
        self.assertFalse(self.same("sub/f"))

    def test_unreadable_huge_and_odd_files(self) -> None:
        self.put(b"x", b"x")
        with patch.object(next_actions, "MAX_BYTES", 0):
            self.assertFalse(self.same())
        with patch.object(next_actions.os, "open", side_effect=PermissionError):
            self.assertFalse(self.same())
        for folder in (self.a, self.b):
            os.mkfifo(folder / "pipe")
        self.assertFalse(self.same("pipe"))
        self.assertFalse(self.same("gone"))


def match(label: str = "trunk on GitHub", ref: str = "origin/trunk", main: bool = True, same: int = 4) -> dict:
    return {"label": label, "ref": ref, "same": same, "main": main}


class CommittedElsewhereTest(unittest.TestCase):
    def test_pill_step_and_headline_agree(self) -> None:
        task = plane("A", unsaved=7, behind=3, committed=match())
        self.assertEqual(next_actions.advice(task, "trunk"),
                         "Do: Compare with trunk on GitHub before committing. 4 of 7 changed files are identical.")
        self.assertEqual(dashboard.status(task)[2], "7 files not committed yet (may be a copy)")
        data = project(task, target="trunk", base="trunk")
        self.assertEqual(dashboard.next_step(data), 'Compare "A" with trunk on GitHub before committing')
        html = dashboard.instructions(data)
        for part in ('Compare "A" with trunk on GitHub before committing', "origin/trunk", "/work/A", "read-only",
                     "would be lost", "Wait for my approval", "Do not discard or commit"):
            self.assertIn(part, plain(html))
        self.assertNotIn("merge the newest", html)
        self.assertEqual(html.count("<li>"), 1)

    def test_precedence_against_uncommitted_copies(self) -> None:
        for main, expected in ((True, "trunk on GitHub"), (False, "B")):
            task = plane("A", unsaved=7, copies=[copy("B")], committed=match(main=main))
            self.assertIn(f"Compare with {expected} before", next_actions.advice(task, "trunk"))

    def test_mixed_copies_are_one_step_that_names_main(self) -> None:
        tasks = [plane("A", unsaved=7, behind=1, copies=[copy("B")], committed=match()), plane("B", unsaved=7, copies=[copy("A")])]
        html = dashboard.instructions(project(*tasks))
        self.assertEqual(html.count("<li>"), 1)
        self.assertIn("origin/trunk", html)
        self.assertNotIn("merge the newest", html)
        self.assertIn('Compare "A" with "B" and trunk on GitHub', dashboard.next_step(project(*tasks)))

    def test_labels_are_escaped(self) -> None:
        data = project(plane(unsaved=2, committed=match("<b>x\u202e", "<i>", main=False)))
        html = dashboard.instructions(data) + dashboard.diagram(data)
        for bad in ("<b>x", "<i>", "\u202e"):
            self.assertNotIn(bad, html)

    def test_diverged_main_matches_the_checklist(self) -> None:
        self.assertEqual(dashboard.next_step(project(remote=(1, 1), target="trunk")),
                         "Sort out trunk: your Mac and GitHub each have changes the other doesn't")
        self.assertIn("Update your Mac's main", dashboard.next_step(project(remote=(1, 0))))


class CollectTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.repo = self.base / "main"
        self.repo.mkdir()
        self.git(self.repo, "init", "-b", "main")
        self.git(self.repo, "config", "user.name", "Test User")
        self.git(self.repo, "config", "user.email", "test@example.com")
        for name in ("one", "two", "gone"):
            (self.repo / name).write_text("base\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "Initial")

    def git(self, folder: Path, *args: str) -> str:
        return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout

    def task(self, name: str) -> Path:
        self.git(self.repo, "worktree", "add", "-b", name, str(self.base / name))
        return self.base / name

    def collect(self) -> dict:
        data = dashboard.collect(self.repo, {}, traffic_control.worktrees(self.repo), "main")
        dashboard.page(data)
        return data

    def planes(self) -> dict:
        return {p["name"]: p for p in self.collect()["planes"]}

    def commit(self, folder: Path, name: str, text: str) -> None:
        (folder / name).write_text(text)
        self.git(folder, "add", name)
        self.git(folder, "commit", "-m", f"Edit {name}")

    def test_half_identical_including_deletion_is_a_possible_copy(self) -> None:
        for name in ("a", "b"):
            folder = self.task(name)
            (folder / "gone").unlink()
            (folder / 'odd "nameé').write_text("same")
            (folder / "one").write_text(name)
            (folder / "two").write_text(name)
        planes = self.planes()
        self.assertEqual(planes["a"]["copies"], [{"name": "b", "folder": str(self.base / "b"), "same": 2}])
        self.assertEqual(planes["b"]["copies"][0]["name"], "a")
        (self.base / "b" / "gone").write_text("not deleted")
        self.assertEqual(self.planes()["a"]["copies"], [])

    def test_smaller_set_decides_and_main_is_ignored(self) -> None:
        a, b = self.task("a"), self.task("b")
        for folder in (a, b, self.repo):
            (folder / "new").write_text("same")
        (a / "one").write_text("more")
        (a / "two").write_text("more")
        planes = self.planes()
        self.assertEqual([c["name"] for c in planes["a"]["copies"]], ["b"])
        self.assertEqual([c["name"] for c in planes["b"]["copies"]], ["a"])

    def test_cherry_picked_commits_are_not_queued(self) -> None:
        folder = self.task("a")
        self.commit(folder, "one", "new\n")
        self.commit(self.repo, "two", "main moved\n")
        self.git(self.repo, "cherry-pick", "a")
        data = self.collect()
        self.assertTrue(data["planes"][0]["already_in_main"])
        self.assertFalse(data["planes"][0]["safe"])
        self.assertEqual(data["queue"], [])
        self.commit(folder, "gone", "really new\n")
        data = self.collect()
        self.assertFalse(data["planes"][0]["already_in_main"])
        self.assertEqual(data["queue"], ["a"])

    def test_no_commits_is_not_already_on_main(self) -> None:
        self.task("a")
        self.assertFalse(self.planes()["a"]["already_in_main"])

    def test_only_a_merge_commit_is_not_already_on_main(self) -> None:
        folder = self.task("a")
        self.commit(self.repo, "two", "main moved\n")
        self.git(folder, "merge", "--no-ff", "main")
        self.assertFalse(self.planes()["a"]["already_in_main"])

    def test_work_committed_on_github_or_locally(self) -> None:
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        folder = self.task("a")
        self.commit(self.repo, "two", "shipped\n")
        self.git(self.repo, "rm", "gone")
        self.git(self.repo, "commit", "-m", "Remove")
        (folder / "two").write_text("shipped\n")
        (folder / "gone").unlink()
        for name in ("one", "extra"):
            (folder / name).write_text("mine\n")
        self.assertEqual(self.planes()["a"]["committed"], {"label": "main on your Mac", "ref": "main", "same": 2, "main": True})
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        self.assertEqual(self.planes()["a"]["committed"]["ref"], "origin/main")
        (folder / "third").write_text("mine\n")  # now 2 of 5
        self.assertIsNone(self.planes()["a"]["committed"])

    def test_work_committed_by_the_best_other_task(self) -> None:
        folder, other, best = self.task("a"), self.task("b"), self.task("c")
        self.commit(other, "one", "x\n")
        for name in ("one", "two"):
            self.commit(best, name, "x\n")
            (folder / name).write_text("x\n")
        found = self.planes()["a"]["committed"]
        self.assertEqual((found["label"], found["ref"], found["same"], found["main"]), ("c", "c", 2, False))

    def test_unchanged_paths_and_absent_refs_do_not_count(self) -> None:
        folder = self.task("a")
        for name in ("one", "two"):
            (folder / name).unlink()
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        self.assertIsNone(self.planes()["a"]["committed"])  # main still has both
        self.git(self.repo, "update-ref", "-d", "refs/remotes/origin/main")
        self.assertIsNone(self.planes()["a"]["committed"])

    def test_filters_and_odd_files(self) -> None:
        (self.repo / ".gitattributes").write_text("* text=auto\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "Attributes")
        folder = self.task("a")
        self.commit(self.repo, "two", "shipped\n")
        (folder / "two").write_bytes(b"shipped\r\n")
        self.assertEqual(self.planes()["a"]["committed"]["same"], 1)
        (folder / "two").unlink()
        (folder / "two").symlink_to("one")
        self.assertIsNone(self.planes()["a"]["committed"])

    def test_names_git_would_unquote_are_skipped(self) -> None:
        folder = self.task("a")
        for name in ('"quoted"', "line\nbreak", "plain \u00e9"):
            self.commit(self.repo, name, "x\n")
            (folder / name).write_text("x\n")
        self.assertIsNone(self.planes()["a"]["committed"])  # 1 of 3
        (folder / "line\nbreak").unlink()
        self.assertEqual(self.planes()["a"]["committed"]["same"], 1)

    def test_missing_folders_are_not_queued(self) -> None:
        folder = self.task("a")
        self.commit(folder, "one", "new\n")
        self.assertEqual(self.collect()["queue"], ["a"])
        folder.rename(self.base / "moved")
        self.assertEqual(self.collect()["queue"], [])


if __name__ == "__main__":
    unittest.main()

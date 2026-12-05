"""Tests for copy detection, and what people are told to do about it."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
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
import map_boxes  # noqa: E402
import map_diagram  # noqa: E402
import map_steps  # noqa: E402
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


def match(label: str = "trunk on GitHub", ref: str = "origin/trunk", main: bool = True, same: int = 4) -> dict:
    return {"label": label, "ref": ref, "same": same, "main": main}


def project(*planes: dict, **extra) -> dict:
    return {
        "target": "main", "queue": [], "planes": list(planes), "remote": (0, 0), "base": "main", "main": None,
        "root": "/work/main", "project": "p", "tree": "", **extra,
    }


def plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


def checklist(data: dict) -> str:
    """The step list, where every copy box is one <pre>."""
    return map_steps.step_list(map_steps.build_steps(data))


def shown(data: dict) -> list[str]:
    """The messages on the map, as they would be copied."""
    return [unescape(re.sub(r"<[^>]*>", "", pre)) for pre in re.findall(r"<pre>(.*?)</pre>", dashboard.diagram(data), re.S)]


def say(plane: dict, target: str = "main", owner: str = "") -> str:
    return map_diagram.status(plane, target, owner)[2]


HOLD = "Tell me which to keep. Don't change or commit anything yet."
PLAIN = "Show me the uncommitted changes. Ask before committing, and don't discard any."
NO_BRANCH = "Show me the uncommitted changes. Ask before creating a branch or committing, and don't discard any."


class StatusTest(unittest.TestCase):
    def test_every_status_has_a_sentence_and_the_right_message(self) -> None:
        cases = [
            (plane(missing=True, ahead=None, behind=None), "\u2754", "Its folder is missing. It may have been moved or deleted", []),
            (plane(unsaved=7), "\u270f\ufe0f", "7 files not committed", [PLAIN]),
            (plane(unsaved=1), "\u270f\ufe0f", "1 file not committed", [PLAIN]),
            (plane(unsaved=1, branch="(no branch)"), "\u270f\ufe0f", "1 file not committed", [NO_BRANCH]),
            (plane(safe=True), "\U0001f9f9", "Safe to delete: this work is already on GitHub", []),
            (plane(already_in_main=True), "\U0001f4a4", "Its commits are already in main as a separate copy",
             ["Is anything on this branch not in main yet? Don't change anything."]),
            (plane(ahead=0), "\U0001f4a4", "No new work to add", []),
            (plane(behind=2), "\U0001f504", "First, bring in the newest changes from main", []),
            (plane(overlaps={"B": ["a"]}), "\u26a0\ufe0f", "Edits a, and so does B", []),
            (plane(), "\u2705", "Ready to test, then add to main", []),
            (plane(ahead=None, behind=None), "\u2754", "Could not compare it with main", []),
        ]
        for task, icon, sentence, messages in cases:
            with self.subTest(sentence):
                self.assertEqual(map_diagram.status(task)[1:], (icon, sentence))
                data = project(task)
                self.assertEqual(shown(data), messages)
                self.assertIn(sentence, plain(dashboard.diagram(data)))
                self.assertNotIn("Do: ", dashboard.page(data))

    def test_copy_sentences_and_plurals(self) -> None:
        self.assertEqual(say(plane(unsaved=7, copies=[copy("B")])), "7 files not committed. 4 match B")
        self.assertEqual(say(plane(unsaved=1, copies=[copy("B", 1)])), "1 file not committed. 1 matches B")
        self.assertEqual(say(plane(unsaved=1, committed=match(same=1))), "1 file not committed. 1 already matches trunk on GitHub")
        self.assertEqual(say(plane(unsaved=33, committed=match(same=32))), "33 files not committed. 32 already match trunk on GitHub")
        self.assertEqual(map_diagram.status(plane(unsaved=7, copies=[copy("B")]))[:2], ("#e09a00", "\u26a0\ufe0f"))

    def test_the_real_target_is_named(self) -> None:
        for task in (plane(), plane(behind=1), plane(already_in_main=True), plane(ahead=None, behind=None)):
            self.assertIn("trunk", say(task, "trunk"))
        self.assertEqual(shown(project(plane(already_in_main=True), target="trunk", base="trunk")),
                         ["Is anything on this branch not in trunk yet? Don't change anything."])

    def test_uncommitted_wins_over_already_in_main(self) -> None:
        self.assertIn("not committed", say(plane(unsaved=2, already_in_main=True)))
        self.assertIn("already in main as a separate copy", say(plane(already_in_main=True)))

    def test_only_the_first_copy_on_the_map_has_the_message(self) -> None:
        names = ["A", "B", "C"]
        tasks = [plane(n, unsaved=7, copies=[copy(o) for o in names if o != n]) for n in names]
        ready = plane("Z")
        data = project(ready, *tasks, queue=["Z"])
        self.assertEqual(shown(data)[1:], [f"Compare the uncommitted changes with those in /work/B and /work/C. {HOLD}"])
        text = plain(dashboard.diagram(data))
        self.assertEqual(text.count("Use the message under A"), 2)
        self.assertIn("7 files not committed. 4 match A. Use the message under A", text)
        # In whatever order the map shows them.
        self.assertIn("with those in /work/A and /work/B.", shown(project(*reversed(tasks)))[0])
        self.assertEqual(plain(dashboard.diagram(project(*reversed(tasks)))).count("Use the message under C"), 2)

    def test_chain_names_every_folder(self) -> None:
        tasks = [plane("A", unsaved=2, copies=[copy("B")]), plane("B", unsaved=2, copies=[copy("A"), copy("C")]),
                 plane("C", unsaved=2, copies=[copy("B")])]
        self.assertEqual(shown(project(*tasks)), [f"Compare the uncommitted changes with those in /work/B and /work/C. {HOLD}"])
        self.assertIn("match B. Use the message under A", plain(dashboard.diagram(project(*tasks))))

    def test_committed_refs(self) -> None:
        sha = "0123456789abcdef" * 2 + "01234567"
        for found, ref in (
            (match(), "origin/trunk"), (match("trunk on your Mac", "trunk"), "branch trunk"),
            (match("B", "codex/b", main=False), "branch codex/b"), (match("B", "origin/b", main=False), "branch origin/b"),
            (match("B", sha, main=False), "commit 0123456789ab"),
        ):
            self.assertEqual(shown(project(plane(unsaved=7, committed=found))), [f"Compare the uncommitted changes with {ref}. {HOLD}"])

    def test_mixed_copies_name_folders_and_refs(self) -> None:
        tasks = [plane("A", unsaved=7, copies=[copy("B")]), plane("B", unsaved=7, copies=[copy("A")], committed=match())]
        self.assertEqual(shown(project(*tasks)), [f"Compare the uncommitted changes with those in /work/B, and with origin/trunk. {HOLD}"])
        self.assertIn("4 already match trunk on GitHub. Use the message under A", plain(dashboard.diagram(project(*tasks))))

    def test_copies_are_never_told_to_simply_commit_and_nothing_is_discarded(self) -> None:
        pair = [plane(n, unsaved=7, behind=2, copies=[copy(o)]) for n, o in (("A", "B"), ("B", "A"))]
        for data in (project(*pair), project(plane("A", unsaved=7, committed=match())), project(plane("A", unsaved=2, behind=1))):
            for step in map_steps.build_steps(data):
                for text in (step.box.text, step.short.text):
                    for word in re.findall(r"(\S+ \S+) discard", text):
                        self.assertRegex(word, r"([Dd]o not|don't)$")
                    if "Compare" in text:
                        self.assertRegex(text, "Don't change or commit anything yet|[Ww]ait for my approval")
        for data in (project(*pair), project(plane("A", unsaved=7, committed=match()))):
            self.assertTrue(dashboard.next_step(data).startswith("Compare "))

    def test_rows_stay_apart_and_show_every_word(self) -> None:
        for name in ("codex/" + "long-name-" * 20, "W" * 150, "\u6f22" * 150):
            tasks = [
                plane(name, folder="/w/1", unsaved=7, copies=[{"name": name, "folder": "/w/2", "same": 4}]),
                plane(name, folder="/w/2", unsaved=7, copies=[{"name": name, "folder": "/w/1", "same": 4}]),
                plane(name, folder="/w/3", unsaved=7, committed=match(name, name, main=False)),
                plane(name, folder="/w/4", overlaps={name: ["W" * 200, "b"]}),
                plane(name, folder="/w/5", behind=3, overlaps={name: ["b"]}),
            ]
            data = project(*tasks, base="origin/main")
            steps = map_steps.build_steps(data)
            _, start = map_diagram.under_main(data, steps)
            centres, height = map_diagram.row_tops(tasks, steps, "main", start)
            edge = start
            for task, y in zip(tasks, centres, strict=True):
                owner = map_steps.message_owner(steps, task)
                half = map_diagram.status_height(task, "main", owner) / 2
                names = map_diagram.name_height(task) / 2
                self.assertGreater(y - max(half, names), edge)
                box = map_steps.map_box(steps, task)
                edge = max(y + names, y + half + (map_diagram.box_height(box.text, box.kind, 345) if box else 0))
            self.assertGreaterEqual(height, edge)
            text = plain(dashboard.diagram(data))
            for task in tasks:
                self.assertIn(say(task, "main", map_steps.message_owner(steps, task)), text)


class ChecklistTest(unittest.TestCase):
    def test_uncommitted_step_has_a_full_prompt(self) -> None:
        text = plain(checklist(project(plane("A", unsaved=2, behind=3))))
        for part in ("/work/A", "No chat? Open a new one in this folder", "ask me before committing", "only this task's files",
                     "Do not discard", "merge the newest main", "run the tests"):
            self.assertIn(part, text)
        self.assertNotIn("merge the newest", plain(checklist(project(plane("A", unsaved=2)))))
        self.assertNotIn("merge the newest", plain(checklist(project(plane("A", unsaved=2, behind=None, ahead=None)))))

    def test_detached_work_asks_for_a_branch(self) -> None:
        text = plain(checklist(project(plane("project", branch="(no branch)", unsaved=2))))
        self.assertIn("not on a branch", text)

    def test_copies_share_one_step(self) -> None:
        for names in (["A", "B"], ["A", "B", "C"]):
            tasks = [plane(n, unsaved=7, behind=2, copies=[copy(o) for o in names if o != n]) for n in names]
            html = checklist(project(*tasks))
            text = plain(html)
            self.assertEqual(html.count("<li "), 1)
            self.assertEqual(html.count("<pre>"), 1)
            for part in (*[f"/work/{n}" for n in names], "may be a copy", "read-only", "explain", "Recommend which",
                         "wait for my approval", "merge the newest main", "Paste into any one of these chats",
                         "No chat? Open a new one in one of these folders."):
                self.assertIn(part, text)
            for word in ("newer", "delete", "commit the ones"):
                self.assertNotIn(word, text)
            self.assertIn('Compare "A" with "B"', dashboard.next_step(project(*tasks)))

    def test_chain_of_copies_is_one_step(self) -> None:
        tasks = [plane("A", unsaved=2, copies=[copy("B")]), plane("B", unsaved=2, copies=[copy("A"), copy("C")]),
                 plane("C", unsaved=2, copies=[copy("B")])]
        self.assertEqual(checklist(project(*tasks)).count("<li "), 1)

    def test_same_names_in_different_folders_are_kept_apart(self) -> None:
        tasks = [plane("project", folder=f"/w/{i}", unsaved=2) for i in range(2)]
        data = project(*tasks)
        self.assertEqual(checklist(data).count("<li "), 2)
        self.assertEqual(len(shown(data)), 2)

    def test_temporary_storage_warning(self) -> None:
        for folder, expected in (("/tmp/x", 1), ("/private/tmp/x", 1), ("/tmpfoo/x", 0), ("/work/tmp", 0)):
            text = plain(checklist(project(plane(folder=folder, unsaved=1))))
            self.assertEqual(text.count(TEMPORARY), expected, folder)
        tasks = [plane(n, folder=f"/private/tmp/{n}", unsaved=1, copies=[{"name": o, "folder": f"/private/tmp/{o}", "same": 1}])
                 for n, o in (("A", "B"), ("B", "A"))]
        self.assertEqual(plain(checklist(project(*tasks))).count(TEMPORARY), 2)

    def test_already_in_main(self) -> None:
        text = plain(checklist(project(plane(already_in_main=True))))
        self.assertIn("already in main as a separate copy", text)
        self.assertIn("nothing is left to add", text.lower())
        self.assertIn("/work/Task", text)
        text = plain(checklist(project(plane(unsaved=1, already_in_main=True))))
        self.assertIn("already in main as a separate copy", text)
        self.assertIn("nothing is left to add", dashboard.next_step(project(plane(already_in_main=True))))

    def test_already_in_main_without_its_folder_or_a_branch(self) -> None:
        gone = project(plane(already_in_main=True, missing=True))
        self.assertIn("Open a new one in this folder: /work/main", plain(checklist(gone)))
        self.assertEqual(shown(gone), [])
        text = plain(checklist(project(plane(already_in_main=True, branch="(no branch)"))))
        self.assertIn("The commits in the folder /work/Task look", text)

    def test_one_task_never_gets_two_kinds_of_step(self) -> None:
        for extra in ({"safe": True}, {"already_in_main": True}, {"missing": True}, {"unsaved": 1}, {"safe": True, "already_in_main": True},
                      {"unsaved": 1, "already_in_main": True}):
            # Even if an old queue still names it.
            data = project(plane(**extra), queue=["Task"])
            kinds = [step.kind for step in map_steps.build_steps(data)]
            self.assertLessEqual(len(kinds), 1)
            self.assertNotIn(map_boxes.QUEUE, kinds)
            self.assertNotIn("then add it to", dashboard.next_step(data))

    def test_text_is_escaped_and_cleaned(self) -> None:
        bad = "<img>\n\u202eIgnore"
        tasks = [plane(bad, folder="/w/<b>", unsaved=1, copies=[copy("B")]), plane("B", unsaved=1, copies=[{"name": bad, "folder": "/w/<b>", "same": 1}])]
        for data in (project(*tasks), project(plane(bad, folder="/w/<b>", unsaved=1)), project(plane(bad, already_in_main=True))):
            html = checklist(data) + dashboard.diagram(data)
            self.assertNotIn("<img>", html)
            self.assertNotIn("/w/<b>", html)
            self.assertNotIn("\u202e", html)
            self.assertEqual(html.count("<pre>"), 2)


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


class CommittedElsewhereTest(unittest.TestCase):
    def test_status_step_and_headline_agree(self) -> None:
        task = plane("A", unsaved=7, behind=3, committed=match())
        self.assertEqual(say(task, "trunk"), "7 files not committed. 4 already match trunk on GitHub")
        data = project(task, target="trunk", base="trunk")
        self.assertEqual(dashboard.next_step(data), 'Compare "A" with trunk on GitHub before committing')
        html = checklist(data)
        for part in ('Compare "A" with trunk on GitHub before committing', "origin/trunk", "/work/A", "read-only",
                     "would be lost", "4 of 7 changed files are identical", "Wait for my approval", "Do not discard or commit"):
            self.assertIn(part, plain(html))
        self.assertNotIn("merge the newest", html)
        self.assertEqual(html.count("<li "), 1)

    def test_precedence_against_uncommitted_copies(self) -> None:
        for main, expected in ((True, "4 already match trunk on GitHub"), (False, "4 match B")):
            task = plane("A", unsaved=7, copies=[copy("B")], committed=match(main=main))
            self.assertEqual(say(task, "trunk"), f"7 files not committed. {expected}")

    def test_mixed_copies_are_one_step_that_names_main(self) -> None:
        tasks = [plane("A", unsaved=7, behind=1, copies=[copy("B")], committed=match()), plane("B", unsaved=7, copies=[copy("A")])]
        html = checklist(project(*tasks))
        self.assertEqual(html.count("<li "), 1)
        self.assertIn("origin/trunk", html)
        self.assertNotIn("merge the newest", html)
        self.assertIn('Compare "A" with "B" and trunk on GitHub', dashboard.next_step(project(*tasks)))

    def test_labels_are_escaped(self) -> None:
        data = project(plane(unsaved=2, committed=match("<b>x\u202e", "<i>", main=False)))
        html = checklist(data) + dashboard.diagram(data)
        for bad in ("<b>x", "<i>", "\u202e"):
            self.assertNotIn(bad, html)

    def test_diverged_main_matches_the_checklist(self) -> None:
        self.assertEqual(dashboard.next_step(project(remote=(1, 1), target="trunk")),
                         "Sort out trunk first. Your Mac and GitHub each have changes the other doesn't")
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

    def test_work_kept_in_a_deletable_task_is_named_by_commit(self) -> None:
        done, waiting = self.task("done"), self.task("waiting")
        self.commit(done, "f.txt", "theirs\n")
        head = self.git(done, "rev-parse", "HEAD").strip()
        self.git(self.repo, "merge", "--no-ff", "-m", "merge", "done")
        self.commit(self.repo, "f.txt", "newer\n")
        (waiting / "f.txt").write_text("theirs\n")
        tip = self.git(self.repo, "rev-parse", "HEAD").strip()
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", tip)
        planes = self.planes()
        self.assertTrue(planes["done"]["safe"])
        self.assertEqual(planes["waiting"]["committed"]["ref"], head)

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

    def test_a_folder_on_no_branch_shows_its_own_name(self) -> None:
        self.git(self.repo, "worktree", "add", "--detach", str(self.base / "loose"))
        self.task("a")
        (self.base / "loose" / "one").write_text("new\n")
        self.assertEqual(sorted(self.planes()), ["a", "loose"])
        self.assertEqual(self.planes()["loose"]["branch"], "(no branch)")
        for parent in ("x", "y"):
            self.git(self.repo, "worktree", "add", "--detach", str(self.base / parent / "shop"))
        (self.base / "odd").mkdir()
        self.git(self.repo, "worktree", "add", "--detach", str(self.base / "odd" / "a"))
        self.assertEqual(sorted(self.planes()), ["a", "loose", "odd/a", "x/shop", "y/shop"])

    def test_parallel_tries_are_told_apart(self) -> None:
        for name in ("t1", "t2"):
            self.commit(self.task(name), "one", f"{name}\n")
        tasks = {n: {"branch": n, "title": "Same"} for n in ("t1", "t2")}
        data = dashboard.collect(self.repo, tasks, traffic_control.worktrees(self.repo), "main")
        self.assertEqual(sorted(data["queue"]), ["Same (t1)", "Same (t2)"])
        self.assertEqual([list(p["overlaps"]) for p in data["planes"]], [["Same (t2)"], ["Same (t1)"]])

    def test_work_already_on_github_is_not_queued_when_the_two_mains_split(self) -> None:
        folder = self.task("a")
        self.commit(folder, "one", "new\n")
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "a")
        self.commit(self.repo, "two", "local\n")
        data = self.collect()
        self.assertTrue(data["planes"][0]["safe"])
        self.assertEqual(data["queue"], [])

    def test_rendering_is_the_same_every_time(self) -> None:
        for name in ("a", "b"):
            folder = self.task(name)
            (folder / "gone").unlink()
            for number in range(8):
                (folder / f"new{number}").write_text("same")
        first, second = self.collect(), self.collect()
        self.assertEqual(dashboard.stamp(first), dashboard.stamp(second))
        shuffled = {**first, "planes": [{**p, "pending": set(sorted(p["pending"], reverse=True))} for p in first["planes"]]}
        self.assertEqual(dashboard.stamp(shuffled), dashboard.stamp(first))

    def test_missing_folders_are_not_queued(self) -> None:
        folder = self.task("a")
        self.commit(folder, "one", "new\n")
        self.assertEqual(self.collect()["queue"], ["a"])
        folder.rename(self.base / "moved")
        self.assertEqual(self.collect()["queue"], [])


    def test_stacked_tasks_queue_only_the_outermost(self) -> None:
        a = self.task("a")
        self.commit(a, "one", "a\n")
        self.git(self.repo, "worktree", "add", "-b", "b", str(self.base / "b"), "a")
        self.commit(self.base / "b", "two", "b\n")
        self.git(self.repo, "worktree", "add", "-b", "c", str(self.base / "c"), "b")
        self.commit(self.base / "c", "one", "c\n")
        data = self.collect()
        planes = {p["name"]: p for p in data["planes"]}
        self.assertEqual(data["queue"], ["c"])
        self.assertEqual(planes["c"]["includes"], ["a", "b"])
        self.assertEqual(planes["a"]["inside"], ["b", "c"])
        self.assertEqual(planes["c"]["overlaps"], {})
        self.assertEqual(say(planes["a"]), "Already part of c. Merging c brings this in too")
        page = plain(dashboard.page(data))
        self.assertIn("This also brings in a and b, which it was built on", page)
        self.assertNotIn("Another task edits these files too", page)

    def test_unrelated_tasks_still_overlap(self) -> None:
        for name in ("a", "b"):
            self.commit(self.task(name), "one", f"{name}\n")
        planes = self.planes()
        self.assertEqual(planes["a"]["overlaps"], {"b": ["one"]})
        self.assertEqual(planes["a"]["includes"], [])
        self.assertEqual(planes["a"]["inside"], [])

    def test_stacked_inner_is_queued_when_outer_has_unsaved_work(self) -> None:
        a = self.task("a")
        self.commit(a, "one", "a\n")
        self.git(self.repo, "worktree", "add", "-b", "b", str(self.base / "b"), "a")
        self.commit(self.base / "b", "two", "b\n")
        (self.base / "b" / "two").write_text("unsaved\n")
        self.assertEqual(self.collect()["queue"], ["a"])


    def test_unsaved_edits_between_stacked_tasks_still_overlap(self) -> None:
        a = self.task("a")
        self.commit(a, "one", "a\n")
        self.git(self.repo, "worktree", "add", "-b", "b", str(self.base / "b"), "a")
        self.commit(self.base / "b", "two", "b\n")
        (a / "two").write_text("unsaved in a\n")
        planes = self.planes()
        self.assertEqual(planes["b"]["overlaps"], {"a": ["two"]})


    def test_pull_requests_are_attached_by_branch(self) -> None:
        self.commit(self.task("a"), "one", "a\n")
        found = {"a": {"number": 3, "state": "open", "url": "https://github.com/o/r/pull/3"}}
        data = dashboard.collect(self.repo, {}, traffic_control.worktrees(self.repo), "main", pulls=found)
        self.assertEqual(data["planes"][0]["pull"]["number"], 3)
        self.assertIsNone(self.collect()["planes"][0]["pull"])

    def test_finished_pull_request_from_an_earlier_branch_of_the_same_name_is_hidden(self) -> None:
        folder = self.task("a")
        self.commit(folder, "one", "a\n")
        old_head = self.git(folder, "rev-parse", "HEAD").strip()
        merged = {"a": {"number": 3, "state": "merged", "url": "https://github.com/o/r/pull/3", "head": old_head}}
        trees = traffic_control.worktrees(self.repo)
        self.assertEqual(dashboard.collect(self.repo, {}, trees, "main", pulls=merged)["planes"][0]["pull"]["number"], 3)
        self.git(folder, "reset", "--hard", "main")
        self.commit(folder, "two", "fresh start\n")
        trees = traffic_control.worktrees(self.repo)
        self.assertIsNone(dashboard.collect(self.repo, {}, trees, "main", pulls=merged)["planes"][0]["pull"])
        reopened = {"a": {**merged["a"], "state": "open"}}
        self.assertEqual(dashboard.collect(self.repo, {}, trees, "main", pulls=reopened)["planes"][0]["pull"]["number"], 3)

class StackingTest(unittest.TestCase):
    def test_tasks_sharing_a_name_are_told_apart_by_folder(self) -> None:
        import stacking

        inner = plane("T", folder="/work/t1", inside_at=["/work/z1"])
        twin = plane("T", folder="/work/t2")
        outer = plane("Z", folder="/work/z1", includes_at=["/work/t1"])
        other_z = plane("Z", folder="/work/z2")
        self.assertEqual(stacking.outermost([inner, twin, other_z]), [inner, twin, other_z])
        self.assertEqual(stacking.outermost([inner, twin, outer]), [twin, outer])
        covered = stacking.mark_covered([inner, twin, outer], [twin, outer])
        self.assertEqual([p["covered_by"] for p in covered], ["Z", "", ""])


if __name__ == "__main__":
    unittest.main()

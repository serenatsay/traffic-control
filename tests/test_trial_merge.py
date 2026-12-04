"""Tests for branches that would change nothing if they were merged."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"
sys.path.insert(0, str(SCRIPTS))
import dashboard  # noqa: E402
import map_diagram  # noqa: E402
import map_steps  # noqa: E402
import map_text  # noqa: E402
import next_actions  # noqa: E402
import traffic_control as tc  # noqa: E402
import trial_merge  # noqa: E402
from test_clean_up import CleanFixture  # noqa: E402
from test_next_actions import checklist, plain, plane, project  # noqa: E402

NOTHING = "Nothing left to add to main"


class TrialFixture(CleanFixture):
    def plane(self, name: str) -> dict:
        data = self.data()
        dashboard.page(data)
        return next(p for p in data["planes"] if p["branch"] == name)

    def on_main(self, name: str, text: str) -> None:
        self.commit(self.repo, name, text, f"Edit {name}")

    def squash(self, name: str) -> None:
        self.git(self.repo, "merge", "--squash", name)
        self.git(self.repo, "commit", "-m", f"Squash {name}")

    def squashed(self, name: str) -> Path:
        """Two commits, so no single one matches the commit on main."""
        folder = self.work(name)
        self.commit(folder, f"{name}.txt", "better\n", "Improve")
        self.squash(name)
        self.on_main("later.txt", "later\n")
        return folder

    def updated(self, name: str) -> Path:
        """A branch whose only commit of its own is a merge of main."""
        folder = self.done(name)
        self.git(folder, "merge", "--ff-only", "main")
        self.git(folder, "commit", "--allow-empty", "-m", "Trigger checks")
        return folder

    def empty_merge(self, name: str) -> Path:
        folder = self.base / f"folder-{name}"
        self.git(self.repo, "worktree", "add", "-b", name, str(folder))
        self.on_main("moved.txt", "moved\n")
        self.git(folder, "merge", "--no-ff", "-m", "Merge latest main", "main")
        return folder

    def assert_nothing(self, name: str) -> dict:
        found = self.plane(name)
        self.assertTrue(found["nothing_to_add"])
        self.assertFalse(found["safe"])
        self.assertEqual(found["files"], [])
        self.assertEqual(map_diagram.status(found)[1:], ("\U0001f4a4", NOTHING))
        self.assertIn("No new changes", map_text.count_line(found))
        self.assertEqual(self.data()["queue"], [])
        return found

    def assert_real(self, name: str, queue: list[str]) -> dict:
        found = self.plane(name)
        self.assertFalse(found["nothing_to_add"])
        self.assertEqual(self.data()["queue"], queue)
        return found


class CollectTests(TrialFixture):
    def test_only_a_merge_of_main(self) -> None:
        self.empty_merge("a")
        found = self.assert_nothing("a")
        self.assertEqual((found["ahead"], found["behind"], found["already_in_main"]), (1, 0, False))

    def test_squashed_and_main_moved_on(self) -> None:
        self.squashed("a")
        found = self.assert_nothing("a")
        self.assertFalse(found["already_in_main"])
        self.assertEqual(map_text.count_line(found), "No new changes · missing 2 from main")

    def test_merged_then_an_empty_commit(self) -> None:
        self.updated("a")
        self.assert_nothing("a")
        self.on_main("later.txt", "later\n")
        self.assertEqual(self.assert_nothing("a")["behind"], 1)

    def test_compared_with_github_when_the_macs_main_is_old(self) -> None:
        old = self.sha("main")
        self.squashed("a")
        self.git(self.repo, "push", "origin", "main")
        self.git(self.repo, "reset", "--hard", old)
        self.assertEqual(self.data()["base"], "origin/main")
        self.assert_nothing("a")

    def test_a_branch_named_like_githubs_main_is_not_mistaken_for_it(self) -> None:
        self.work("a")
        self.git(self.repo, "branch", "origin/main", "a")
        self.assert_real("a", ["a"])

    def test_detached_folder(self) -> None:
        folder = self.empty_merge("a")
        self.git(folder, "switch", "--detach")
        self.assertTrue(self.plane("(no branch)")["nothing_to_add"])

    def test_real_change_is_still_queued(self) -> None:
        folder = self.empty_merge("a")
        self.commit(folder, "new.txt", "new\n", "Real")
        found = self.assert_real("a", ["a"])
        self.assertEqual(found["files"], ["new.txt"])
        self.assertEqual(map_text.count_line(found), "2 new")

    def test_mode_change_is_real(self) -> None:
        folder = self.empty_merge("a")
        (folder / "moved.txt").chmod(0o755)
        self.git(folder, "commit", "-am", "Make it runnable")
        self.assert_real("a", ["a"])

    def test_conflict_is_not_flagged(self) -> None:
        folder = self.work("a")
        self.on_main("a.txt", "theirs\n")
        found = self.assert_real("a", ["a"])
        self.assertEqual(found["files"], ["a.txt"])
        self.assertEqual(map_diagram.status(found)[1], "\U0001f504")
        self.assertTrue(folder.is_dir())

    def test_reverted_squash_is_real(self) -> None:
        self.work("a")
        self.squash("a")
        self.on_main("later.txt", "later\n")
        self.git(self.repo, "revert", "--no-edit", "HEAD~1")
        found = self.plane("a")
        self.assertFalse(found["nothing_to_add"])

    def test_unrelated_history(self) -> None:
        folder = self.base / "folder-a"
        self.git(self.repo, "worktree", "add", "--detach", str(folder))
        self.git(folder, "checkout", "--orphan", "a")
        self.git(folder, "commit", "-m", "Same files, other history")
        self.assertFalse(self.plane("a")["nothing_to_add"])

    def test_no_commits_and_the_target_are_not_tried(self) -> None:
        self.git(self.repo, "worktree", "add", "-b", "a", str(self.base / "folder-a"))
        self.on_main("later.txt", "x\n")
        with mock.patch.object(trial_merge, "adds_nothing") as tried:
            data = self.data()
        tried.assert_not_called()
        self.assertEqual([p["nothing_to_add"] for p in [*data["planes"], data["main"]]], [False, False])

    def test_the_target_itself_is_not_tried_when_its_mac_copy_is_old(self) -> None:
        self.on_main("later.txt", "x\n")
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
        with mock.patch.object(trial_merge, "adds_nothing") as tried:
            self.data()
        tried.assert_not_called()

    def test_no_overlap_is_reported_either_way(self) -> None:
        self.squashed("a")
        other = self.base / "folder-b"
        self.git(self.repo, "worktree", "add", "-b", "b", str(other))
        self.commit(other, "a.txt", "mine\n", "Real")
        self.assertEqual((self.plane("a")["overlaps"], self.plane("b")["overlaps"]), ({}, {}))
        (self.base / "folder-a" / "a.txt").write_text("unsaved\n")
        self.assertEqual(self.plane("b")["overlaps"], {"a": ["a.txt"]})

    def test_unsaved_work_wins(self) -> None:
        folder = self.squashed("a")
        (folder / "fresh.txt").write_text("x\n")
        found = self.plane("a")
        self.assertTrue(found["nothing_to_add"])
        self.assertEqual(found["files"], ["fresh.txt"])
        self.assertEqual(map_diagram.status(found)[2], "1 file not committed")

    def test_already_in_main_too_has_no_step(self) -> None:
        self.work("a")
        self.on_main("later.txt", "later\n")
        self.git(self.repo, "cherry-pick", "a")
        data = self.data()
        found = self.assert_nothing("a")
        self.assertTrue(found["already_in_main"])
        self.assertNotIn("folder-a", [Path(s.folder).name for s in map_steps.build_steps(data)])
        self.assertNotIn("Ask the chat", dashboard.next_step(data))

    def test_a_cherry_pick_main_changed_again_still_asks(self) -> None:
        folder = self.work("a")
        self.commit(folder, "a.txt", "two\n", "Second")
        self.on_main("later.txt", "later\n")
        self.git(self.repo, "cherry-pick", "a~1", "a")
        self.on_main("a.txt", "three\n")
        found = self.plane("a")
        self.assertEqual((found["already_in_main"], found["nothing_to_add"]), (True, False))
        self.assertIn("Ask the chat", dashboard.next_step({**self.data(), "remote": (0, 0)}))


class NeverDeletedTests(TrialFixture):
    def test_listed_to_check_but_never_in_the_usual_plan(self) -> None:
        self.empty_merge("a")
        self.squashed("c")
        self.git(self.repo, "push", "origin", "main")
        data = self.data()
        self.assertTrue(all(p["nothing_to_add"] and not p["safe"] for p in data["planes"]))
        self.assertEqual((data["clean"]["ready"], data["clean"]["held"]), ([], []))
        self.assertEqual([i["branch"] for i in data["clean"]["check"]], ["a", "c"])
        found = self.preview()
        self.assertEqual((self.ready(found), found["plan"]), ([], None))
        self.assertEqual([(i["branch"], i["in_plan"]) for i in found["check"]], [("a", False), ("c", False)])
        named = self.preview("c")
        self.assertEqual([(i["branch"], i["in_plan"]) for i in named["check"]], [("c", True)])
        self.assertTrue(named["plan"])
        self.assertIn("as separate copies below", dashboard.next_step({**data, "remote": (0, 0)}))

    def test_the_check_request_is_not_shown_twice(self) -> None:
        folder = self.work("a")
        self.commit(folder, "a.txt", "two\n", "Second")
        self.on_main("later.txt", "later\n")
        self.git(self.repo, "cherry-pick", "a~1", "a")
        self.git(self.repo, "push", "origin", "main")
        data = {**self.data(), "remote": (0, 0)}
        copied = self.plane("a")
        self.assertTrue(copied["already_in_main"])
        self.assertEqual([i["branch"] for i in data["clean"]["check"]], ["a"])
        unsure = {**copied, "nothing_to_add": False}  # As if the map's own trial merge had said otherwise.
        self.assertEqual(next_actions.copied_commits([unsure]), [unsure])
        self.assertEqual(next_actions.copied_commits([unsure], next_actions.to_check(data)), [])
        self.assertNotIn("Ask the chat", dashboard.next_step(data))

    def test_a_merged_branch_is_still_safe(self) -> None:
        self.done("a")
        self.assertTrue(self.plane("a")["safe"])


class SafetyTests(TrialFixture):
    def tried(self, name: str = "a", root: Path | None = None) -> bool:
        return trial_merge.adds_nothing(root or self.repo, "refs/heads/main", self.sha(name))

    def test_custom_merge_driver_is_never_run(self) -> None:
        self.squashed("a")
        self.assertTrue(self.tried())
        ran = self.base / "ran"
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/attributes").write_text("* merge=mine\n")
        folder = self.work("b")  # Both sides edit one file, so a driver would be asked.
        self.on_main("b.txt", "main\n")
        self.commit(folder, "b.txt", "branch\n", "Edit")
        self.git(self.repo, "config", "merge.mine.driver", f"touch '{ran}'; true")
        self.assertFalse(self.tried("a"))
        self.assertFalse(self.tried("b"))
        self.assertFalse(self.plane("b")["nothing_to_add"])
        self.assertFalse(ran.exists())

    def test_the_project_is_not_changed(self) -> None:
        self.squashed("a")
        folder = self.work("b")
        (folder / "big.txt").write_text("".join(f"{n}\n" for n in range(20)))
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-m", "More")
        self.on_main("last.txt", "x\n")  # So the merged folder is one Git has never stored.
        before = [self.git(self.repo, *args).stdout for args in (("count-objects", "-v"), ("for-each-ref",), ("status", "--porcelain"))]
        files = sorted(p for p in (self.repo / ".git").rglob("*"))
        for name in ("a", "b"):
            self.plane(name)
        after = [self.git(self.repo, *args).stdout for args in (("count-objects", "-v"), ("for-each-ref",), ("status", "--porcelain"))]
        self.assertEqual(before, after)
        self.assertEqual(files, sorted(p for p in (self.repo / ".git").rglob("*")))

    def test_paths_with_colons_quotes_and_backslashes(self) -> None:
        self.squashed("a")
        head = self.sha("a")
        for name in ("a:b", '"odd"', "back\\slash", "café x", "line\nbreak"):
            with self.subTest(name):
                copy = self.base / name / "project"
                self.git(self.base, "clone", str(self.repo), str(copy))
                before = self.git(copy, "count-objects", "-v").stdout
                self.assertTrue(trial_merge.adds_nothing(copy, "refs/heads/main", head))
                self.assertEqual(self.git(copy, "count-objects", "-v").stdout, before)

    def test_borrowed_objects_are_found(self) -> None:
        self.squashed("a")
        head = self.sha("a")
        shared = self.base / "shared"
        self.git(self.base, "clone", "--shared", str(self.repo), str(shared))
        self.assertTrue(trial_merge.adds_nothing(shared, "refs/heads/main", head))
        with mock.patch.dict(os.environ, {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(self.repo / ".git/objects")}):
            (shared / ".git/objects/info/alternates").unlink()
            self.assertTrue(trial_merge.adds_nothing(shared, "refs/heads/main", head))
        self.assertFalse(trial_merge.adds_nothing(shared, "refs/heads/main", head))

    def test_unsure_means_no(self) -> None:
        self.squashed("a")
        head = self.sha("a")
        for base, tip in (("refs/heads/none", head), ("refs/heads/main", "0" * 40), ("refs/heads/main", ""), ("", head)):
            self.assertFalse(trial_merge.adds_nothing(self.repo, base, tip))
        self.assertFalse(trial_merge.adds_nothing(self.base / "nowhere", "refs/heads/main", head))
        real = subprocess.run
        for error in (subprocess.TimeoutExpired("git", 1), OSError("no git")):
            with mock.patch.object(trial_merge.subprocess, "run", side_effect=error):
                self.assertFalse(trial_merge.adds_nothing(self.repo, "refs/heads/main", head))
        for word, code in (("merge-tree", 129), ("merge-tree", 1), ("config", 3), ("config", 0), ("rev-parse", 128)):
            def broken(args: list[str], **kwargs):
                done = real(args, **kwargs)
                return subprocess.CompletedProcess(args, code, done.stdout, "") if word in args else done
            with self.subTest(word=word, code=code), mock.patch.object(trial_merge.subprocess, "run", broken):
                self.assertFalse(trial_merge.adds_nothing(self.repo, "refs/heads/main", head))


class WordsTests(unittest.TestCase):
    def test_status(self) -> None:
        for extra, said in (({}, NOTHING), ({"already_in_main": True}, NOTHING), ({"behind": 3}, NOTHING), ({"unsaved": 1}, "1 file not committed")):
            self.assertEqual(map_diagram.status(plane(nothing_to_add=True, **extra))[2], said)
        self.assertEqual(map_diagram.status(plane(nothing_to_add=True), "trunk"), ("#5b7cfa", "\U0001f4a4", "Nothing left to add to trunk"))

    def test_no_step_even_if_an_old_queue_names_it(self) -> None:
        for extra in ({}, {"already_in_main": True}):
            data = project(plane(nothing_to_add=True, **extra), queue=["Task"])
            self.assertEqual(map_steps.build_steps(data), [])
            self.assertEqual(dashboard.next_step(data), "Nothing waiting. Start something new")

    def test_uncommitted_note(self) -> None:
        for extra in ({}, {"already_in_main": True}):
            text = plain(checklist(project(plane(unsaved=1, nothing_to_add=True, **extra))))
            self.assertIn("The commits in this task have nothing left to add to main, so only the uncommitted work matters.", text)
            self.assertNotIn("separate copy", text)

    def test_key_explains_it(self) -> None:
        self.assertIn("nothing left to add", dashboard.KEY)


if __name__ == "__main__":
    unittest.main()

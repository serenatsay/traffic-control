"""Tests for a task chat's rules and its end-of-task report."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import os
import subprocess
import sys
import unittest
from pathlib import Path

from test_chat_links import CODEX, RegistryCase  # noqa: E402
from test_traffic_control import SCRIPT  # noqa: E402


class ReportCase(RegistryCase):
    def setUp(self) -> None:
        super().setUp()
        self.one = Path(self.cli(self.repo, "start", "One")["folder"])
        self.two = Path(self.cli(self.repo, "start", "Two")["folder"])
        self.three = Path(self.cli(self.repo, "start", "Three")["folder"])
        self.commit(self.one, "a.txt", "a\n", "A")
        self.commit(self.one, "shared.txt", "one\n", "Shared from one")
        self.commit(self.two, "shared.txt", "two\n", "Shared from two")
        (self.two / "b.txt").write_text("new\n")
        (self.two / "feature.txt").write_text("changed\n")
        (self.three / "a.txt").write_text("three\n")

    def report(self, *args: str, folder: Path | None = None, success: bool = True) -> dict:
        return self.cli(folder or self.repo, "report", *args, success=success)

    def text(self, folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(folder), *args], capture_output=True, text=True, check=False)


class ReportTests(ReportCase):
    def test_committed_files_and_overlaps(self) -> None:
        found = self.report("One")
        self.assertEqual(found["action"], "report")
        self.assertEqual((found["branch"], found["target"], found["title"]), ("traffic/one", "main", "One"))
        self.assertEqual(found["committed"], ["a.txt", "shared.txt"])
        self.assertEqual(found["uncommitted"], [])
        self.assertEqual(found["folder"], str(self.one))
        shared = {o["branch"]: o["files"] for o in found["overlaps"]}
        self.assertEqual(shared, {"traffic/two": ["shared.txt"], "traffic/three": ["a.txt"]})
        self.assertEqual({o["name"] for o in found["overlaps"]}, {"Two", "Three"})

    def test_uncommitted_files_from_the_current_folder(self) -> None:
        found = self.report(folder=self.two)
        self.assertEqual(found["branch"], "traffic/two")
        self.assertEqual(found["committed"], ["shared.txt"])
        self.assertEqual(found["uncommitted"], ["b.txt", "feature.txt"])
        self.assertEqual({o["branch"]: o["files"] for o in found["overlaps"]}, {"traffic/one": ["shared.txt"]})

    def test_by_id_and_branch(self) -> None:
        for reference in ("one", "traffic/one", "ONE"):
            self.assertEqual(self.report(reference)["branch"], "traffic/one")

    def test_a_branch_with_no_folder(self) -> None:
        self.git(self.repo, "branch", "loose", "traffic/one")
        found = self.report("loose")
        self.assertIsNone(found["folder"])
        self.assertEqual(found["committed"], ["a.txt", "shared.txt"])
        self.assertEqual(found["uncommitted"], [])
        self.assertIn("traffic/one", {o["branch"] for o in found["overlaps"]})

    def test_refusals(self) -> None:
        self.assertIn("main branch", self.report("main", success=False)["error"])
        self.assertIn("main branch", self.report(success=False)["error"])
        self.assertIn("could not find", self.report("nope", success=False)["error"])

    def test_changes_nothing(self) -> None:
        self.git(self.repo, "remote", "add", "origin", str(self.base / "missing.git"))
        registry = self.registry.read_bytes()
        refs = self.git(self.repo, "for-each-ref").stdout
        states = [self.git(f, "status", "--porcelain").stdout for f in (self.repo, self.one, self.two, self.three)]
        self.report("Two")
        self.text(self.repo, "report", "Two")
        self.assertEqual(self.registry.read_bytes(), registry)
        self.assertEqual(self.git(self.repo, "for-each-ref").stdout, refs)
        self.assertEqual([self.git(f, "status", "--porcelain").stdout for f in (self.repo, self.one, self.two, self.three)], states)
        self.assertFalse((self.repo / ".git/FETCH_HEAD").exists())

    def test_plain_words(self) -> None:
        said = self.text(self.two, "report")
        self.assertEqual(said.returncode, 0, said.stderr)
        for words in ('"Two"', "traffic/two", "Committed", "shared.txt", "Not committed yet", "b.txt", '"One": shared.txt'):
            self.assertIn(words, said.stdout)
        alone = self.text(self.repo, "start", "Alone")
        self.assertEqual(alone.returncode, 0)
        self.assertIn("No other task changes the same files.", self.text(self.repo, "report", "Alone").stdout)

    def test_report_does_its_git_work_outside_the_lock(self) -> None:
        import argparse
        from unittest import mock

        import dashboard
        import traffic_control as tc
        from test_integration import lock_is_free

        seen = []
        real = dashboard.base_refs
        with mock.patch.object(dashboard, "base_refs", side_effect=lambda *a: seen.append(lock_is_free(self.repo / ".git")) or real(*a)):
            found = tc.report(argparse.Namespace(task="One"), self.repo, self.repo / ".git")
        self.assertEqual(found["branch"], "traffic/one")
        self.assertEqual(seen, [True])

    def test_uses_the_same_target_as_the_map(self) -> None:
        self.git(self.repo, "branch", "dev")
        self.commit(self.repo, "main-only.txt", "m\n", "Main only")
        self.git(self.repo, "switch", "dev")
        self.commit(self.repo, "dev.txt", "d\n", "Dev")
        self.git(self.repo, "switch", "main")
        task = Path(self.cli(self.repo, "start", "Dev", "--base", "dev")["folder"])
        self.assertEqual({t["title"]: t["target"] for t in self.cli(self.repo, "status")["tasks"]}["Dev"], "dev")
        self.commit(task, "x.txt", "x\n", "X")
        found = self.report("Dev")
        self.assertEqual(found["target"], "main")
        self.assertEqual(found["committed"], ["dev.txt", "x.txt"])

    def test_compares_with_github_when_local_main_is_behind(self) -> None:
        remote = self.base / "remote.git"
        self.git(self.base, "init", "--bare", "-b", "main", str(remote))
        self.git(self.repo, "remote", "add", "origin", str(remote))
        self.git(self.repo, "push", "origin", "main")
        other = self.base / "other"
        self.git(self.base, "clone", str(remote), str(other))
        self.git(other, "config", "user.name", "O")
        self.git(other, "config", "user.email", "o@example.com")
        self.commit(other, "remote.txt", "remote\n", "Remote")
        self.git(other, "push", "origin", "main")
        task = Path(self.cli(self.repo, "start", "Fresh")["folder"])  # Starts from GitHub's newer main.
        self.commit(task, "fresh.txt", "x\n", "Fresh")
        self.assertEqual(self.report("Fresh")["committed"], ["fresh.txt"])


class RulesTests(ReportCase):
    def test_start_and_resume_give_rules(self) -> None:
        for result in (self.cli(self.repo, "start", "Four"), self.cli(self.repo, "resume", "Four"), self.cli(self.repo, "start", "Four")):
            rules = result["task_rules"]
            self.assertIn(result["branch"], rules[0])
            self.assertIn(result["folder"], rules[0])
            self.assertTrue(any("Do not merge into main" in r and "push main" in r and "release" in r for r in rules))
            self.assertTrue(any('report "Four"' in r for r in rules))

    def test_rules_when_nobody_brings_work_together(self) -> None:
        rules = self.cli(self.repo, "resume", "One")["task_rules"]
        self.assertIn(
            "No chat brings work together yet. Do not merge into main, push main, or release the site unless the user asks this chat to; "
            "if they do, run integrate --claim first.", rules)
        self.run_as(CODEX, self.repo, "integrate", "--claim")
        rules = self.cli(self.repo, "resume", "One")["task_rules"]
        self.assertTrue(any(r.startswith("Do not merge into main") for r in rules))

    def test_parallel_attempts_report_by_id(self) -> None:
        rules = self.cli(self.repo, "start", "One", "--parallel")["task_rules"]
        self.assertTrue(any('report "one-alt-2"' in r for r in rules))

    def test_the_integrating_chat_is_told_so(self) -> None:
        self.run_as(CODEX, self.repo, "integrate", "--claim")
        rules = self.run_as(CODEX, self.one, "resume", "One")["task_rules"]
        self.assertFalse(any("Do not merge" in r for r in rules))
        self.assertTrue(any("brings work together" in r for r in rules))
        others = self.run_as({}, self.one, "resume", "One")["task_rules"]
        self.assertTrue(any("Do not merge" in r for r in others))

    def test_rules_in_plain_text(self) -> None:
        said = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.repo), "resume", "One"], capture_output=True, text=True,
                              check=False, env={**os.environ})
        self.assertIn("Rules for the chat working on this task:", said.stdout)
        self.assertIn('report "One"', said.stdout)


if __name__ == "__main__":
    unittest.main()

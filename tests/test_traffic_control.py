"""Behavioral tests using throwaway Git repositories."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import argparse
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "traffic-control" / "scripts" / "traffic_control.py"


class GitFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.repo = self.base / "sample"
        self.repo.mkdir()
        self.git(self.repo, "init", "-b", "main")
        self.git(self.repo, "config", "user.name", "Test User")
        self.git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "feature.txt").write_text("base\n", encoding="utf-8")
        self.git(self.repo, "add", "feature.txt")
        self.git(self.repo, "commit", "-m", "Initial commit")

    def git(self, folder: Path, *args: str, success: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
        if success and result.returncode:
            self.fail(f"git {' '.join(args)} failed: {result.stderr}")
        return result

    def cli(self, folder: Path, *args: str, success: bool = True, env: dict[str, str] | None = None) -> dict:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(folder), "--json", *args],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            self.fail(f"invalid helper output: {result.stdout}\n{result.stderr}")
        if success and result.returncode:
            self.fail(f"helper failed: {payload}")
        if not success:
            self.assertNotEqual(result.returncode, 0)
        return payload

    def commit(self, folder: Path, filename: str, content: str, message: str) -> None:
        (folder / filename).write_text(content, encoding="utf-8")
        self.git(folder, "add", filename)
        self.git(folder, "commit", "-m", message)


class TrafficControlTests(GitFixture):

    def add_origin(self) -> None:
        remote = self.base / "remote.git"
        self.git(self.base, "init", "--bare", "-b", "main", str(remote))
        self.git(self.repo, "remote", "add", "origin", str(remote))
        self.git(self.repo, "push", "origin", "main")

    def push_from_elsewhere(self) -> None:
        other = self.base / "other"
        self.git(self.base, "clone", str(self.base / "remote.git"), str(other))
        self.git(other, "config", "user.name", "Other User")
        self.git(other, "config", "user.email", "other@example.com")
        self.commit(other, "remote.txt", "remote\n", "Remote work")
        self.git(other, "push", "origin", "main")

    def test_start_includes_unpushed_local_main_commits(self) -> None:
        self.add_origin()
        self.commit(self.repo, "local.txt", "local\n", "Local work")
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.assertTrue((Path(task["folder"]) / "local.txt").exists())

    def test_start_includes_newer_origin_commits(self) -> None:
        self.add_origin()
        self.push_from_elsewhere()
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.assertTrue((Path(task["folder"]) / "remote.txt").exists())

    def test_start_stops_when_local_and_origin_main_diverge(self) -> None:
        self.add_origin()
        self.push_from_elsewhere()
        self.commit(self.repo, "local.txt", "local\n", "Local work")
        blocked = self.cli(self.repo, "start", "Grammar quiz", success=False)
        self.assertIn("each have commits", blocked["error"])
        self.assertEqual(self.cli(self.repo, "status")["tasks"], [])
        chosen = self.cli(self.repo, "start", "Grammar quiz", "--base", "origin/main")
        self.assertTrue((Path(chosen["folder"]) / "remote.txt").exists())

    def test_dashboard_shows_overlapping_tasks(self) -> None:
        for name in ("One <b>", "Two"):
            task = self.cli(self.repo, "start", name)
            self.commit(Path(task["folder"]), "feature.txt", f"{name}\n", name)
        result = self.cli(self.repo, "map", "--once")
        html = Path(result["path"]).read_text(encoding="utf-8")
        self.assertIn("Edits feature.txt", html)
        self.assertIn("feature.txt", html)
        self.assertIn("One &lt;b&gt;", html)
        self.assertNotIn("One <b>", html)
        self.assertEqual(self.git(self.repo, "status", "--porcelain").stdout, "")

    def test_dashboard_counts_against_origin_when_local_main_is_behind(self) -> None:
        self.add_origin()
        self.push_from_elsewhere()
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.commit(Path(task["folder"]), "quiz.txt", "quiz\n", "Quiz")
        html = Path(self.cli(self.repo, "map", "--once")["path"]).read_text(encoding="utf-8")
        self.assertIn(">1 new</span>", html)
        self.assertNotIn("missing 0", html)
        self.assertIn("compared with GitHub", html)
        self.assertIn("pull --ff-only", html)
        self.assertIn("Run the tests and tell me", html)
        self.assertIn("<summary>Commands</summary>", html)
        self.assertIn("<summary>All 2 steps, in order</summary>", html)

    def test_dashboard_summarises_and_only_offers_cleanup_for_pushed_work(self) -> None:
        self.add_origin()
        done = Path(self.cli(self.repo, "start", "Done task")["folder"])
        self.cli(self.repo, "start", "Fresh task")
        self.commit(done, "done.txt", "done\n", "Add the done screen")
        html = Path(self.cli(self.repo, "map", "--once")["path"]).read_text(encoding="utf-8")
        self.assertIn("Add the done screen", html)
        self.assertNotIn('value="traffic/done-task"', html)
        # A task just started has no commits yet, so it is kept, and says why.
        self.assertIn("It was made in the last day and has no commits yet", html)
        self.cli(self.repo, "merge", "Done task", "--apply")
        self.git(self.repo, "push", "origin", "main")
        html = Path(self.cli(self.repo, "map", "--once")["path"]).read_text(encoding="utf-8")
        self.assertIn('id="clean"', html)
        self.assertIn("1 finished branch looks ready to delete", html)
        self.assertIn('value="traffic/done-task"', html)
        self.assertNotIn('value="traffic/fresh-task"', html)

    def test_dashboard_watch_rewrites_a_self_reloading_page_until_interrupted(self) -> None:
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), "map", "--watch", "--interval", "10"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        page = self.repo / ".git" / "traffic-control-dashboard.html"
        deadline = time.monotonic() + 15
        while not page.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        time.sleep(0.5)
        process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, err)
        self.assertIn("location.reload", page.read_text(encoding="utf-8"))
        self.cli(self.repo, "map", "--once")
        self.assertNotIn("location.reload", page.read_text(encoding="utf-8"))

    def test_map_runs_one_background_updater_and_stops_it(self) -> None:
        state = self.repo / ".git" / "traffic-control-map.json"
        self.addCleanup(lambda: self.cli(self.repo, "map", "--stop"))
        self.assertTrue(self.cli(self.repo, "map", "--no-open")["live"])
        first = json.loads(state.read_text(encoding="utf-8"))["pid"]
        self.cli(self.repo, "map", "--no-open")
        self.assertNotEqual(json.loads(state.read_text(encoding="utf-8"))["pid"], first)
        self.assertTrue(self.cli(self.repo, "map", "--stop")["was_running"])
        self.assertFalse(state.exists())
        self.assertFalse(self.cli(self.repo, "map", "--stop")["was_running"])

    def test_start_reuses_feature_across_conversations(self) -> None:
        first = self.cli(self.repo, "start", "Grammar quiz", "--agent", "codex")
        self.assertEqual(first["action"], "created")
        self.assertEqual(first["branch"], "traffic/grammar-quiz")
        self.assertTrue(Path(first["folder"]).is_dir())
        second = self.cli(self.repo, "start", "Grammar quiz", "--agent", "claude")
        self.assertEqual(second["action"], "reused")
        self.assertEqual(second["folder"], first["folder"])
        self.assertEqual(second["branch"], first["branch"])
        self.assertEqual(second["agents"], ["codex", "claude"])
        self.assertEqual(len(self.cli(self.repo, "status")["tasks"]), 1)

    def test_parallel_attempt_gets_its_own_branch_and_folder(self) -> None:
        first = self.cli(self.repo, "start", "Grammar quiz")
        second = self.cli(self.repo, "start", "Grammar quiz", "--parallel")
        self.assertEqual(second["id"], "grammar-quiz-alt-2")
        self.assertEqual(second["chat_title"], "Grammar quiz (alternative 2)")
        self.assertNotEqual(second["folder"], first["folder"])
        self.assertNotEqual(second["branch"], first["branch"])

    def test_start_preserves_uncommitted_changes_in_original_checkout(self) -> None:
        (self.repo / "feature.txt").write_text("my unfinished edit\n", encoding="utf-8")
        (self.repo / "private-notes.txt").write_text("keep this\n", encoding="utf-8")
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.assertEqual((self.repo / "feature.txt").read_text(encoding="utf-8"), "my unfinished edit\n")
        self.assertEqual((self.repo / "private-notes.txt").read_text(encoding="utf-8"), "keep this\n")
        self.assertEqual((Path(task["folder"]) / "feature.txt").read_text(encoding="utf-8"), "base\n")
        self.assertFalse((Path(task["folder"]) / "private-notes.txt").exists())

    def test_adopts_existing_linked_worktree_instead_of_creating_another(self) -> None:
        linked = self.base / "claude-worktree"
        self.git(self.repo, "worktree", "add", "--detach", str(linked), "main")
        adopted = self.cli(linked, "start", "Logo animation", "--agent", "claude")
        self.assertEqual(adopted["action"], "adopted")
        self.assertEqual(adopted["folder"], str(linked.resolve()))
        self.assertEqual(adopted["branch"], "traffic/logo-animation")
        self.assertEqual(len(self.git(self.repo, "worktree", "list", "--porcelain").stdout.split("worktree ")) - 1, 2)

    def test_adopting_a_worktree_built_on_unfinished_work_warns(self) -> None:
        self.git(self.repo, "switch", "-c", "dashboard-fix")
        self.commit(self.repo, "feature.txt", "unfinished\n", "Unfinished work")
        linked = self.base / "claude-worktree"
        self.git(self.repo, "worktree", "add", "-b", "claude/new-idea", str(linked), "dashboard-fix")
        adopted = self.cli(linked, "start", "New idea", "--agent", "claude")
        self.assertEqual(adopted["action"], "adopted")
        self.assertEqual(len(adopted["warnings"]), 2)
        self.assertIn("built on top of 'dashboard-fix'", adopted["warnings"][0])
        self.assertIn("main project folder", adopted["warnings"][1])
        self.assertIn("switch main", adopted["warnings"][1])
        text = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(linked), "resume", "New idea"], capture_output=True, text=True, check=True,
        ).stdout
        self.assertIn("Heads up: This folder is built on top of 'dashboard-fix'", text)

    def test_starting_from_main_has_no_warnings(self) -> None:
        created = self.cli(self.repo, "start", "Grammar quiz")
        self.assertEqual(created["warnings"], [])
        linked = self.base / "claude-worktree"
        self.git(self.repo, "worktree", "add", "-b", "claude/plain", str(linked), "main")
        self.assertEqual(self.cli(linked, "start", "Plain", "--agent", "claude")["warnings"], [])

    def test_main_folder_on_unfinished_branch_warns_when_creating(self) -> None:
        self.git(self.repo, "switch", "-c", "dashboard-fix")
        self.commit(self.repo, "feature.txt", "unfinished\n", "Unfinished work")
        created = self.cli(self.repo, "start", "Grammar quiz")
        self.assertEqual(created["action"], "created")
        self.assertEqual(self.git(Path(created["folder"]), "log", "-1", "--format=%s").stdout.strip(), "Initial commit")
        self.assertEqual(len(created["warnings"]), 1)
        self.assertIn("is on 'dashboard-fix', not main", created["warnings"][0])

    def test_invalid_base_does_not_change_detached_worktree_or_record_task(self) -> None:
        linked = self.base / "claude-worktree"
        self.git(self.repo, "worktree", "add", "--detach", str(linked), "main")
        before = self.git(linked, "rev-parse", "HEAD").stdout.strip()
        blocked = self.cli(linked, "start", "Logo animation", "--base", "missing-branch", success=False)
        self.assertIn("does not exist", blocked["error"])
        self.assertEqual(self.git(linked, "branch", "--show-current").stdout.strip(), "")
        self.assertEqual(self.git(linked, "rev-parse", "HEAD").stdout.strip(), before)
        self.assertNotEqual(self.git(self.repo, "show-ref", "--verify", "refs/heads/traffic/logo-animation", success=False).returncode, 0)
        self.assertEqual(self.cli(self.repo, "status")["tasks"], [])

    def test_handoff_note_is_available_when_resuming(self) -> None:
        self.cli(self.repo, "start", "Grammar quiz")
        self.cli(self.repo, "handoff", "Grammar quiz", "--note", "Quiz screen is done; verify the answers.")
        resumed = self.cli(self.repo, "resume", "Grammar quiz")
        self.assertEqual(resumed["handoff"], "Quiz screen is done; verify the answers.")

    def test_reuse_and_resume_refuse_a_task_folder_on_another_branch(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.git(folder, "switch", "-c", "other-work")
        reused = self.cli(self.repo, "start", "Grammar quiz", success=False)
        resumed = self.cli(self.repo, "resume", "Grammar quiz", success=False)
        self.assertIn("recorded branch", reused["error"])
        self.assertIn("recorded branch", resumed["error"])
        self.assertEqual(self.git(folder, "branch", "--show-current").stdout.strip(), "other-work")

    def test_reuse_and_resume_refuse_a_folder_replaced_by_another_repo(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.git(self.repo, "worktree", "remove", str(folder))
        folder.mkdir()
        self.git(folder, "init", "-b", "main")
        reused = self.cli(self.repo, "start", "Grammar quiz", success=False)
        resumed = self.cli(self.repo, "resume", "Grammar quiz", success=False)
        self.assertIn("different Git project", reused["error"])
        self.assertIn("different Git project", resumed["error"])

    def test_merge_requires_clean_folders_then_merges_locally(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        task_folder = Path(task["folder"])
        (task_folder / "unfinished.txt").write_text("not committed", encoding="utf-8")
        blocked = self.cli(self.repo, "merge", "Grammar quiz", "--apply", success=False)
        self.assertIn("unsaved", blocked["error"])
        (task_folder / "unfinished.txt").unlink()
        self.commit(task_folder, "quiz.txt", "quiz ready\n", "Add quiz")
        preview = self.cli(self.repo, "merge", "Grammar quiz")
        self.assertEqual(preview["action"], "ready_to_merge")
        self.assertFalse((self.repo / "quiz.txt").exists())
        merged = self.cli(self.repo, "merge", "Grammar quiz", "--apply")
        self.assertEqual(merged["action"], "merged")
        self.assertEqual((self.repo / "quiz.txt").read_text(encoding="utf-8"), "quiz ready\n")
        self.assertTrue(task_folder.is_dir())
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "merged")

    def test_merge_can_resume_and_merge_more_work_in_the_same_worktree(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "first.txt", "first round\n", "First round")
        self.cli(self.repo, "merge", task["id"], "--apply")

        resumed = self.cli(self.repo, "resume", task["id"])
        self.assertEqual(resumed["folder"], str(folder))
        self.assertEqual(resumed["branch"], task["branch"])
        self.assertEqual(resumed["state"], "open")
        self.commit(folder, "second.txt", "second round\n", "Second round")
        self.assertEqual(self.cli(self.repo, "merge", task["id"])["action"], "ready_to_merge")
        self.assertEqual(self.cli(self.repo, "merge", task["id"], "--apply")["action"], "merged")
        self.assertEqual((self.repo / "first.txt").read_text(encoding="utf-8"), "first round\n")
        self.assertEqual((self.repo / "second.txt").read_text(encoding="utf-8"), "second round\n")
        self.assertTrue(folder.is_dir())

        reused = self.cli(self.repo, "start", "Grammar quiz")
        self.assertEqual(reused["action"], "reused")
        self.assertEqual(reused["folder"], str(folder))
        self.assertEqual(reused["state"], "open")
        self.assertEqual(len(self.cli(self.repo, "status")["tasks"]), 1)

    def test_merge_detects_new_commits_without_an_explicit_resume(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "first.txt", "first round\n", "First round")
        self.cli(self.repo, "merge", task["id"], "--apply")
        self.commit(folder, "second.txt", "second round\n", "Second round")
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "open")
        self.assertEqual(self.cli(self.repo, "merge", task["id"])["action"], "ready_to_merge")
        self.assertEqual(self.cli(self.repo, "merge", task["id"], "--apply")["action"], "merged")
        self.assertEqual((self.repo / "second.txt").read_text(encoding="utf-8"), "second round\n")

    def test_merge_apply_refuses_a_branch_that_changed_after_preflight(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "first.txt", "first round\n", "First round")
        spec = importlib.util.spec_from_file_location("traffic_control_merge_test", SCRIPT)
        assert spec is not None and spec.loader is not None
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        real_preflight = helper.merge_preflight

        def advance_after_preflight(root: Path, recorded_task: dict) -> dict:
            plan = real_preflight(root, recorded_task)
            self.commit(folder, "late.txt", "late work\n", "Late task change")
            return plan

        with patch.object(helper, "merge_preflight", side_effect=advance_after_preflight):
            with self.assertRaises(helper.TrafficError) as caught:
                helper.merge(argparse.Namespace(task=task["id"], apply=True), self.repo, self.repo / ".git")
        self.assertIn("changed during the merge check", str(caught.exception))
        self.assertFalse((self.repo / "first.txt").exists())
        self.assertFalse((self.repo / "late.txt").exists())

    def test_repeating_a_merge_without_new_work_does_not_make_a_commit(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.commit(Path(task["folder"]), "first.txt", "first round\n", "First round")
        self.cli(self.repo, "merge", task["id"], "--apply")
        before = self.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(self.cli(self.repo, "merge", task["id"])["action"], "already_merged_in_git")
        self.assertEqual(self.cli(self.repo, "merge", task["id"], "--apply")["action"], "reconciled")
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD").stdout.strip(), before)
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "merged")

    def test_older_merged_registry_detects_new_commits(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "first.txt", "first round\n", "First round")
        self.cli(self.repo, "merge", task["id"], "--apply")
        registry = self.repo / ".git" / "traffic-control.json"
        data = json.loads(registry.read_text(encoding="utf-8"))
        del data["tasks"][task["id"]]["merged_branch_commit"]
        registry.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "merged")
        self.commit(folder, "second.txt", "second round\n", "Second round")
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "open")

    def test_merge_leaves_dirty_destination_untouched(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.commit(Path(task["folder"]), "quiz.txt", "quiz ready\n", "Add quiz")
        (self.repo / "my-notes.txt").write_text("keep me", encoding="utf-8")
        blocked = self.cli(self.repo, "merge", "Grammar quiz", "--apply", success=False)
        self.assertIn("unsaved", blocked["error"])
        self.assertEqual((self.repo / "my-notes.txt").read_text(encoding="utf-8"), "keep me")
        self.assertFalse((self.repo / "quiz.txt").exists())

    def test_merge_detects_conflict_without_touching_destination(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.commit(Path(task["folder"]), "feature.txt", "feature version\n", "Feature edit")
        self.commit(self.repo, "feature.txt", "main version\n", "Main edit")
        before = self.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        blocked = self.cli(self.repo, "merge", "Grammar quiz", success=False)
        self.assertIn("conflict", blocked["error"])
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD").stdout.strip(), before)
        self.assertEqual((self.repo / "feature.txt").read_text(encoding="utf-8"), "main version\n")

    def test_merge_refuses_when_local_main_is_behind_remote(self) -> None:
        origin = self.base / "origin.git"
        self.git(self.base, "init", "--bare", str(origin))
        self.git(self.repo, "remote", "add", "origin", str(origin))
        self.git(self.repo, "push", "-u", "origin", "main")
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.assertNotEqual(
            self.git(Path(task["folder"]), "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", success=False).returncode,
            0,
        )
        self.commit(Path(task["folder"]), "quiz.txt", "quiz ready\n", "Add quiz")

        other = self.base / "other"
        self.git(self.base, "clone", str(origin), str(other))
        self.git(other, "checkout", "main")
        self.git(other, "config", "user.name", "Other User")
        self.git(other, "config", "user.email", "other@example.com")
        self.commit(other, "new.txt", "remote edit\n", "Advance main")
        self.git(other, "push", "origin", "main")
        # The read-only preview uses already-fetched state. Apply fetches again.
        preview = self.cli(self.repo, "merge", "Grammar quiz")
        self.assertEqual(preview["action"], "ready_to_merge")
        blocked_apply = self.cli(self.repo, "merge", "Grammar quiz", "--apply", success=False)
        self.assertIn("behind", blocked_apply["error"])
        self.assertFalse((self.repo / "quiz.txt").exists())
        blocked = self.cli(self.repo, "merge", "Grammar quiz", success=False)
        self.assertIn("behind", blocked["error"])
        self.assertFalse((self.repo / "quiz.txt").exists())

    def test_externally_merged_branch_is_reconciled_without_new_commit(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        self.commit(Path(task["folder"]), "quiz.txt", "quiz ready\n", "Add quiz")
        self.git(self.repo, "merge", "--no-ff", "--no-edit", task["branch"])
        before = self.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        preview = self.cli(self.repo, "merge", "Grammar quiz")
        self.assertEqual(preview["action"], "already_merged_in_git")
        reconciled = self.cli(self.repo, "merge", "Grammar quiz", "--apply")
        self.assertEqual(reconciled["action"], "reconciled")
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD").stdout.strip(), before)
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "merged")

    def test_squash_merged_changes_are_reconciled_without_empty_merge_commit(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "quiz.txt", "quiz ready\n", "Add quiz")
        self.git(self.repo, "merge", "--squash", task["branch"])
        self.git(self.repo, "commit", "-m", "Squash grammar quiz")
        before = self.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assertFalse(self.git(self.repo, "merge-base", "--is-ancestor", task["branch"], "main", success=False).returncode == 0)
        reconciled = self.cli(self.repo, "merge", "Grammar quiz", "--apply")
        self.assertEqual(reconciled["action"], "reconciled")
        self.assertEqual(reconciled["reason"], "changes_already_present")
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD").stdout.strip(), before)
        self.assertEqual(self.git(self.repo, "merge-base", "--is-ancestor", "main", task["branch"]).returncode, 0)
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "merged")
        self.commit(folder, "quiz.txt", "quiz improved\n", "Continue quiz on the same line")
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "open")
        self.assertEqual(self.cli(self.repo, "merge", task["id"])["action"], "ready_to_merge")
        self.assertEqual(self.cli(self.repo, "merge", task["id"], "--apply")["action"], "merged")
        self.assertEqual((self.repo / "quiz.txt").read_text(encoding="utf-8"), "quiz improved\n")

    def test_squash_reconciliation_keeps_a_commit_added_during_alignment_open(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "quiz.txt", "quiz ready\n", "Add quiz")
        self.git(self.repo, "merge", "--squash", task["branch"])
        self.git(self.repo, "commit", "-m", "Squash grammar quiz")
        before = self.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        spec = importlib.util.spec_from_file_location("traffic_control_squash_race_test", SCRIPT)
        assert spec is not None and spec.loader is not None
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        real_verify = helper.verify_merge_plan_current

        def add_late_commit(root: Path, recorded_task: dict, plan: dict) -> None:
            real_verify(root, recorded_task, plan)
            self.commit(folder, "late.txt", "new work\n", "Commit during alignment")

        with patch.object(helper, "verify_merge_plan_current", side_effect=add_late_commit):
            with self.assertRaises(helper.TrafficError) as caught:
                helper.merge(argparse.Namespace(task=task["id"], apply=True), self.repo, self.repo / ".git")
        self.assertIn("changed while aligning", str(caught.exception))
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD").stdout.strip(), before)
        self.assertFalse((self.repo / "late.txt").exists())
        self.assertEqual((folder / "late.txt").read_text(encoding="utf-8"), "new work\n")
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "open")
        self.assertEqual(self.cli(self.repo, "merge", task["id"], "--apply")["action"], "merged")
        self.assertEqual((self.repo / "late.txt").read_text(encoding="utf-8"), "new work\n")

    def test_squash_reconciliation_detects_an_empty_commit_during_alignment(self) -> None:
        task = self.cli(self.repo, "start", "Grammar quiz")
        folder = Path(task["folder"])
        self.commit(folder, "quiz.txt", "quiz ready\n", "Add quiz")
        self.git(self.repo, "merge", "--squash", task["branch"])
        self.git(self.repo, "commit", "-m", "Squash grammar quiz")
        spec = importlib.util.spec_from_file_location("traffic_control_empty_race_test", SCRIPT)
        assert spec is not None and spec.loader is not None
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        real_verify = helper.verify_merge_plan_current

        def add_empty_commit(root: Path, recorded_task: dict, plan: dict) -> None:
            real_verify(root, recorded_task, plan)
            self.git(folder, "commit", "--allow-empty", "-m", "Concurrent empty commit")

        with patch.object(helper, "verify_merge_plan_current", side_effect=add_empty_commit):
            with self.assertRaises(helper.TrafficError) as caught:
                helper.merge(argparse.Namespace(task=task["id"], apply=True), self.repo, self.repo / ".git")
        self.assertIn("changed while aligning", str(caught.exception))
        self.assertEqual(self.cli(self.repo, "status")["tasks"][0]["state"], "open")


@unittest.skipIf(os.name == "nt", "managed preview uses POSIX process groups")
class PreviewTests(GitFixture):
    def setUp(self) -> None:
        super().setUp()
        (self.repo / "package.json").write_text('{"scripts":{"dev":"vite"}}\n', encoding="utf-8")
        (self.repo / "package-lock.json").write_text('{}\n', encoding="utf-8")
        (self.repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        self.git(self.repo, "add", "package.json", "package-lock.json", ".gitignore")
        self.git(self.repo, "commit", "-m", "Add Vite app")
        bindir = self.base / "bin"
        bindir.mkdir()
        npm = bindir / "npm"
        npm.write_text("""#!/usr/bin/env python3
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
if sys.argv[1] == 'ci':
    marker = Path('node_modules/.bin/vite')
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('fake vite')
    sys.exit(0)
if os.environ.get('FAKE_NPM_FAIL'):
    sys.exit(1)
if os.environ.get('FAKE_NPM_PID_FILE'):
    Path(os.environ['FAKE_NPM_PID_FILE']).write_text(str(os.getpid()))
port = int(sys.argv[sys.argv.index('--port') + 1])
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'preview ready')
    def log_message(self, *args):
        pass
HTTPServer(('127.0.0.1', port), Handler).serve_forever()
""", encoding="utf-8")
        npm.chmod(0o755)
        ps = bindir / "ps"
        ps.write_text("""#!/bin/sh
if [ -n "$FAKE_PS_FAIL" ]; then
    count=0
    while [ ! -f "$FAKE_NPM_PID_FILE" ] && [ "$count" -lt 50 ]; do
        sleep 0.02
        count=$((count + 1))
    done
    exit 1
fi
exec /bin/ps "$@"
""", encoding="utf-8")
        ps.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}

    def preview_task(self, name: str = "Grammar quiz") -> dict:
        task = self.cli(self.repo, "start", name)
        self.addCleanup(lambda: self.cli(self.repo, "preview", task["id"], "--stop", env=self.env))
        return task

    def test_preview_installs_in_worktree_and_reuses_running_server(self) -> None:
        task = self.preview_task()
        started = self.cli(self.repo, "preview", task["id"], env=self.env)
        self.assertEqual(started["action"], "preview_started")
        self.assertTrue((Path(task["folder"]) / "node_modules" / ".bin" / "vite").exists())
        self.assertFalse((self.repo / "node_modules").exists())
        again = self.cli(self.repo, "preview", task["id"], env=self.env)
        self.assertEqual(again["action"], "preview_running")
        self.assertEqual(again["url"], started["url"])
        self.assertEqual(self.cli(self.repo, "preview", task["id"], "--status", env=self.env)["action"], "preview_running")

    def test_preview_can_start_after_merge_while_worktree_remains(self) -> None:
        task = self.preview_task()
        self.commit(Path(task["folder"]), "finished.txt", "ready\n", "Finish feature")
        self.cli(self.repo, "merge", task["id"], "--apply")
        self.assertEqual(self.cli(self.repo, "preview", task["id"], env=self.env)["action"], "preview_started")

    def test_parallel_previews_get_different_ports_and_stop_separately(self) -> None:
        first = self.preview_task()
        second = self.cli(self.repo, "start", "Grammar quiz", "--parallel")
        self.addCleanup(lambda: self.cli(self.repo, "preview", second["id"], "--stop", env=self.env))
        one = self.cli(self.repo, "preview", first["id"], env=self.env)
        two = self.cli(self.repo, "preview", second["id"], env=self.env)
        self.assertNotEqual(one["url"], two["url"])
        self.cli(self.repo, "preview", first["id"], "--stop", env=self.env)
        first_port = int(one["url"].split(":")[-1].rstrip("/"))
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(("127.0.0.1", first_port)), 0)
        self.assertEqual(self.cli(self.repo, "preview", second["id"], "--status", env=self.env)["action"], "preview_running")

    def test_preview_skips_an_occupied_port(self) -> None:
        task = self.preview_task()
        with socket.socket() as occupied:
            try:
                occupied.bind(("127.0.0.1", 5173))
            except OSError:
                self.skipTest("port 5173 is already occupied")
            started = self.cli(self.repo, "preview", task["id"], env=self.env)
        self.assertNotEqual(started["url"], "http://127.0.0.1:5173/")

    def test_stale_identity_is_not_signalled(self) -> None:
        task = self.preview_task()
        self.cli(self.repo, "preview", task["id"], env=self.env)
        state = self.repo / ".git" / "traffic-control-previews" / f"{task['id']}.json"
        data = json.loads(state.read_text(encoding="utf-8"))
        data["identity"] = "old process"
        state.write_text(json.dumps(data), encoding="utf-8")
        pid = int(data["pid"])
        try:
            blocked = self.cli(self.repo, "preview", task["id"], "--stop", success=False, env=self.env)
            self.assertIn("no longer matches", blocked["error"])
            self.assertTrue(state.exists())
            os.kill(pid, 0)
        finally:
            # We know this PID came from this test. The helper correctly refused
            # to signal it after the saved identity was changed.
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for _ in range(30):
            state_now = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True, check=False)
            if state_now.returncode or state_now.stdout.strip().startswith("Z"):
                break
            time.sleep(0.1)
        self.assertEqual(self.cli(self.repo, "preview", task["id"], "--status", env=self.env)["action"], "preview_stopped")
        self.cli(self.repo, "preview", task["id"], "--stop", env=self.env)

    def test_status_and_stop_work_after_merged_worktree_removed(self) -> None:
        task = self.preview_task()
        self.cli(self.repo, "preview", task["id"], env=self.env)
        folder = Path(task["folder"])
        self.commit(folder, "finished.txt", "ready\n", "Finish feature")
        self.cli(self.repo, "merge", task["id"], "--apply")
        self.git(self.repo, "worktree", "remove", "--force", str(folder))
        self.assertEqual(self.cli(self.repo, "preview", task["id"], "--status", env=self.env)["action"], "preview_running")
        self.assertEqual(self.cli(self.repo, "preview", task["id"], "--stop", env=self.env)["action"], "preview_stopped")

    def test_missing_process_identity_does_not_leak_new_server(self) -> None:
        task = self.preview_task()
        pid_file = self.base / "preview.pid"
        env = {**self.env, "FAKE_PS_FAIL": "1", "FAKE_NPM_PID_FILE": str(pid_file)}
        failed = self.cli(self.repo, "preview", task["id"], success=False, env=env)
        self.assertIn("exited immediately", failed["error"])
        self.assertTrue(pid_file.exists(), "The mock server should have started before process inspection failed")
        pid = int(pid_file.read_text(encoding="utf-8"))
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(self.cli(self.repo, "preview", task["id"], "--status", env=self.env)["action"], "preview_stopped")

    def test_exit_between_check_and_signal_is_a_clean_stop(self) -> None:
        spec = importlib.util.spec_from_file_location("traffic_control_under_test", SCRIPT)
        assert spec and spec.loader
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        with patch.object(helper, "preview_alive", return_value=True), patch.object(helper.os, "killpg", side_effect=ProcessLookupError):
            self.assertTrue(helper.stop_preview({"pid": 12345}, {}))

    def test_failed_dev_command_does_not_claim_a_running_preview(self) -> None:
        task = self.preview_task()
        failed = self.cli(self.repo, "preview", task["id"], success=False, env={**self.env, "FAKE_NPM_FAIL": "1"})
        self.assertIn("exited immediately", failed["error"])
        self.assertEqual(self.cli(self.repo, "preview", task["id"], "--status", env=self.env)["action"], "preview_stopped")

    def test_unsupported_dev_script_is_not_started(self) -> None:
        (self.repo / "package.json").write_text('{"scripts":{"dev":"next dev"}}\n', encoding="utf-8")
        self.git(self.repo, "add", "package.json")
        self.git(self.repo, "commit", "-m", "Switch dev server")
        task = self.preview_task()
        failed = self.cli(self.repo, "preview", task["id"], success=False, env=self.env)
        self.assertIn("supports Vite", failed["error"])


if __name__ == "__main__":
    unittest.main()

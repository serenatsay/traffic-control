"""Pull request numbers on the map, read from GitHub through gh."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "traffic-control" / "scripts"))

import map_diagram  # noqa: E402
import map_text  # noqa: E402
import pull_requests  # noqa: E402


def pr(number: int, branch: str, state: str = "OPEN", updated: str = "2026-12-01T00:00:00Z", fork: bool = False) -> dict:
    return {
        "number": number, "headRefName": branch, "state": state, "updatedAt": updated, "isCrossRepository": fork,
        "url": f"https://github.com/o/r/pull/{number}",
    }


def plane(**extra) -> dict:
    return {
        "name": "Task", "branch": "task", "folder": "/work/task", "ahead": 2, "behind": 0, "missing": False, "unsaved": 0,
        "files": ["a"], "overlaps": {}, "summary": "Work", "safe": False, "already_in_main": False, "copies": [], **extra,
    }


class PickTest(unittest.TestCase):
    def test_open_pull_request_wins_over_a_newer_closed_one(self) -> None:
        found = pull_requests.by_branch([pr(3, "task", "CLOSED", "2026-12-04T00:00:00Z"), pr(2, "task")])
        self.assertEqual(found["task"], {"number": 2, "state": "open", "url": "https://github.com/o/r/pull/2", "head": ""})

    def test_newest_is_used_when_none_is_open(self) -> None:
        found = pull_requests.by_branch([pr(1, "task", "MERGED"), pr(5, "task", "CLOSED", "2026-12-04T00:00:00Z")])
        self.assertEqual(found["task"]["number"], 5)

    def test_branches_from_forks_are_ignored(self) -> None:
        self.assertEqual(pull_requests.by_branch([pr(9, "main", fork=True)]), {})

    def test_bad_entries_are_skipped(self) -> None:
        found = pull_requests.by_branch([{"number": "x"}, pr(4, "task", "MERGED"), "junk"])
        self.assertEqual(found, {"task": {"number": 4, "state": "merged", "url": "https://github.com/o/r/pull/4", "head": ""}})


class FetchTest(unittest.TestCase):
    def test_no_github_remote_means_no_lookup(self) -> None:
        with patch.object(pull_requests, "github_repo", return_value=None), patch("subprocess.run") as run:
            self.assertIsNone(pull_requests.fetch(Path("/work")))
        run.assert_not_called()

    def test_reads_gh_output(self) -> None:
        answer = subprocess.CompletedProcess([], 0, json.dumps([pr(7, "task")]), "")
        with patch.object(pull_requests, "github_repo", return_value="o/r"), patch("subprocess.run", return_value=answer) as run:
            self.assertEqual(pull_requests.fetch(Path("/work"))["task"]["number"], 7)
        self.assertIn("--repo", run.call_args.args[0])
        self.assertIn("o/r", run.call_args.args[0])

    def test_failure_or_missing_gh_is_none(self) -> None:
        with patch.object(pull_requests, "github_repo", return_value="o/r"):
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "auth")):
                self.assertIsNone(pull_requests.fetch(Path("/work")))
            with patch("subprocess.run", side_effect=FileNotFoundError):
                self.assertIsNone(pull_requests.fetch(Path("/work")))
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "not json", "")):
                self.assertIsNone(pull_requests.fetch(Path("/work")))


class RowTest(unittest.TestCase):
    def test_counts_line_names_the_pull_request(self) -> None:
        task = plane(pull={"number": 4, "state": "open", "url": "https://github.com/o/r/pull/4"})
        self.assertEqual(map_text.count_line(task), "2 new · PR #4 open")
        html = map_text.count_html(task)
        self.assertIn('<a href="https://github.com/o/r/pull/4"', html)
        self.assertIn("PR #4 open</a>", html)

    def test_no_pull_request_changes_nothing(self) -> None:
        self.assertEqual(map_text.count_line(plane()), "2 new")
        self.assertEqual(map_text.count_html(plane()), "2 new")

    def test_only_github_links_are_used(self) -> None:
        task = plane(pull={"number": 4, "state": "open", "url": "javascript:alert(1)"})
        self.assertNotIn("<a", map_text.count_html(task))
        self.assertIn("PR #4 open", map_text.count_html(task))

    def test_uncounted_commits_keep_their_message(self) -> None:
        task = plane(ahead=None, behind=None, pull={"number": 4, "state": "open", "url": "https://github.com/o/r/pull/4"})
        self.assertEqual(map_text.count_line(task), "Could not count its commits \u00b7 PR #4 open")
        self.assertTrue(map_text.count_html(task).startswith("Could not count its commits \u00b7 <a "))

    def test_row_shows_the_link(self) -> None:
        task = plane(pull={"number": 4, "state": "merged", "url": "https://github.com/o/r/pull/4"})
        self.assertIn("PR #4 merged</a>", map_diagram.row_words(task, [], "main", 1, (100, 0, 400)))


if __name__ == "__main__":
    unittest.main()

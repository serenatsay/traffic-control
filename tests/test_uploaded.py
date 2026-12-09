"""Tests for the "uploaded to GitHub" line inside each task's box."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import argparse
import html
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import dashboard  # noqa: E402
import map_diagram  # noqa: E402
import traffic_control as tc  # noqa: E402

CLEAN_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com",
}


class RepoCase(unittest.TestCase):
    def setUp(self) -> None:
        patch = mock.patch.dict(os.environ, CLEAN_ENV)
        patch.start()
        self.addCleanup(patch.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.repo, self.task, self.origin = self.base / "repo", self.base / "task", self.base / "origin.git"
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), at=self.base)
        self.git("init", "-q", "-b", "main", str(self.repo), at=self.base)
        self.commit("start", at=self.repo)
        self.git("remote", "add", "origin", str(self.origin), at=self.repo)
        self.git("push", "-q", "origin", "main", at=self.repo)
        self.git("worktree", "add", "-q", "-b", "task", str(self.task), at=self.repo)

    def git(self, *args: str, at: Path | None = None) -> str:
        return subprocess.run(
            ["git", "-C", str(at or self.task), *args], check=True, capture_output=True, text=True,
        ).stdout.strip()

    def commit(self, name: str, at: Path | None = None) -> None:
        folder = at or self.task
        (folder / name).write_text(name)
        self.git("add", name, at=folder)
        self.git("commit", "-qm", name, at=folder)

    def collect(self, heads="ask") -> dict:
        heads = tc.remote_heads(self.repo) if heads == "ask" else heads
        return dashboard.collect(self.repo, {}, tc.worktrees(self.repo), "main", heads)

    def uploaded(self, heads="ask"):
        (plane,) = self.collect(heads)["planes"]
        return plane["uploaded"]

    def elsewhere(self) -> Path:
        """A second clone, so GitHub can change without this one knowing."""
        other = self.base / "other"
        self.git("clone", "-q", str(self.origin), str(other), at=self.base)
        return other


class CollectTests(RepoCase):
    def test_all_some_and_none(self) -> None:
        for name in "ab":
            self.commit(name)
        self.assertIsNone(self.uploaded())  # Never pushed.
        self.git("push", "-q", "origin", "task")
        self.assertEqual(self.uploaded(), (2, 2))
        self.commit("c")
        self.assertEqual(self.uploaded(), (2, 3))

    def test_merged_on_github_since_the_last_fetch(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.assertEqual(self.uploaded(), (1, 1))
        # GitHub's main takes this very commit; our origin/main does not know yet.
        head = self.git("rev-parse", "HEAD", at=self.task)
        heads = {**tc.remote_heads(self.repo), "main": head}
        self.assertEqual(self.uploaded(heads), (0, 0))

    def test_newer_unfetched_main_on_github_means_unknown(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.assertIsNone(self.uploaded({**tc.remote_heads(self.repo), "main": "f" * 40}))

    def test_branch_on_github_without_its_own_commits(self) -> None:
        self.git("push", "-q", "origin", "task")
        self.assertEqual(self.uploaded(), (0, 0))
        self.commit("a")
        self.assertEqual(self.uploaded(), (0, 1))

    def test_deleted_on_github_with_a_stale_tracking_ref(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.git("update-ref", "-d", "refs/heads/task", at=self.origin)
        self.assertTrue(self.git("rev-parse", "refs/remotes/origin/task"))
        self.assertIsNone(self.uploaded())

    def test_remote_commit_that_is_not_on_this_mac(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        other = self.elsewhere()
        self.git("checkout", "-q", "task", at=other)
        self.commit("b", at=other)
        self.git("push", "-q", "origin", "task", at=other)
        self.assertIsNone(self.uploaded())
        # Fetched: GitHub is ahead, and everything here is on it.
        self.git("fetch", "-q")
        self.assertEqual(self.uploaded(), (1, 1))

    def test_a_remote_id_that_is_not_a_commit(self) -> None:
        self.commit("a")
        for bad in (self.git("rev-parse", "HEAD:a"), "f" * 40, "--all", ""):
            self.assertIsNone(self.uploaded({"task": bad}))

    def test_rewritten_branch(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.git("commit", "-q", "--amend", "-m", "changed")
        self.assertEqual(self.uploaded(), (0, 1))

    def test_merged_into_github_main_only(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task", "task:main")
        self.commit("local-only", at=self.repo)  # Local main has diverged.
        self.git("fetch", "-q")
        data = self.collect()
        self.assertEqual(data["remote"], (1, 1))
        self.assertEqual(data["planes"][0]["uploaded"], (0, 0))

    def test_merged_into_local_main_only(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.git("merge", "-q", "task", at=self.repo)
        self.assertEqual(self.uploaded(), (0, 0))

    def test_commits_brought_in_from_main_are_not_counted(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.commit("m", at=self.repo)
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.uploaded(), (1, 2))  # Its own commit and the merge.

    def test_no_copy_of_the_target_on_github(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertEqual(self.uploaded(), (1, 1))

    def test_target_only_on_github_or_nowhere(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.git("checkout", "-q", "--detach", at=self.repo)
        self.git("branch", "-q", "-D", "main", at=self.repo)
        planes = {p["branch"]: p for p in self.collect()["planes"]}
        self.assertEqual(planes["task"]["uploaded"], (1, 1))
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        planes = {p["branch"]: p for p in self.collect()["planes"]}
        self.assertIsNone(planes["task"]["uploaded"])

    def test_uncommitted_edits_do_not_matter(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        (self.task / "a").write_text("changed")
        (plane,) = self.collect()["planes"]
        self.assertEqual((plane["unsaved"], plane["uploaded"]), (1, (1, 1)))

    def test_detached_head_and_main(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        heads = {"": self.git("rev-parse", "HEAD"), **tc.remote_heads(self.repo)}
        self.git("checkout", "-q", "--detach")
        data = self.collect(heads)
        self.assertIsNone(data["planes"][0]["uploaded"])
        self.assertIsNone(data["main"]["uploaded"])

    def test_no_answer_from_github(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        self.assertIsNone(self.uploaded(None))
        self.assertIsNone(self.uploaded({}))
        (plane,) = dashboard.collect(self.repo, {}, tc.worktrees(self.repo), "main")["planes"]
        self.assertIsNone(plane["uploaded"])

    def test_names_must_match_exactly(self) -> None:
        self.commit("a")
        sha = self.git("rev-parse", "HEAD")
        self.assertIsNone(self.uploaded({"x/task": sha, "Task": sha, "task2": sha}))

    def test_branch_name_like_an_option(self) -> None:
        self.git("update-ref", "refs/heads/--all", "HEAD")
        self.git("symbolic-ref", "HEAD", "refs/heads/--all")
        self.commit("a")
        self.git("push", "-q", "origin", "refs/heads/--all:refs/heads/--all")
        self.assertEqual(self.uploaded(), (1, 1))

    def test_a_failed_count_is_never_a_guess(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        heads, real = tc.remote_heads(self.repo), dashboard.run
        for failing in (1, 2):
            calls = 0

            def run(path, *args):
                nonlocal calls
                if args[:2] == ("rev-list", "--count"):
                    calls += 1
                    if calls == failing:
                        return ""
                return real(path, *args)

            with mock.patch.object(dashboard, "run", side_effect=run):
                self.assertIsNone(self.uploaded(heads))
            self.assertGreaterEqual(calls, failing)


class RemoteHeadsTests(RepoCase):
    def test_reads_branches(self) -> None:
        self.git("push", "-q", "origin", "task:feature/x")
        sha = self.git("rev-parse", "HEAD")
        self.assertEqual(tc.remote_heads(self.repo), {"main": sha, "feature/x": sha})

    def test_no_branches_is_not_a_failure(self) -> None:
        self.git("update-ref", "-d", "refs/heads/main", at=self.origin)
        self.assertEqual(tc.remote_heads(self.repo), {})

    def test_no_origin_or_unreachable(self) -> None:
        self.git("remote", "set-url", "origin", str(self.base / "gone"), at=self.repo)
        self.assertIsNone(tc.remote_heads(self.repo))
        self.git("remote", "remove", "origin", at=self.repo)
        # A folder that happens to be called "origin" is not GitHub.
        self.git("clone", "-q", "--bare", str(self.origin), str(self.repo / "origin"), at=self.base)
        self.assertIsNone(tc.remote_heads(self.repo))

    def test_timeout_and_unreadable_output(self) -> None:
        for error in (tc.TrafficError("slow"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")):
            with mock.patch.object(tc, "git", side_effect=error):
                self.assertIsNone(tc.remote_heads(self.repo))

    def test_malformed_lines_are_skipped(self) -> None:
        sha = "a" * 40
        output = f"junk\n\n{sha}\tHEAD\n{sha} refs/heads/space\nzzz\trefs/heads/bad\n{sha}\trefs/heads/\n{sha}\trefs/heads/ok\n"
        with mock.patch.object(tc, "git_ok", return_value=True), mock.patch.object(
            tc, "git", return_value=subprocess.CompletedProcess([], 0, output, "")
        ):
            self.assertEqual(tc.remote_heads(self.repo), {"ok": sha})

    def test_never_prompts_and_gives_up_quickly(self) -> None:
        real = subprocess.run
        with mock.patch.object(tc.subprocess, "run", side_effect=real) as run:
            tc.remote_heads(self.repo)
            call = run.call_args
            tc.git(self.repo, "status")
        self.assertEqual(call.args[0][3:], ["ls-remote", "--heads", "origin"])
        self.assertEqual((call.kwargs["env"]["GIT_TERMINAL_PROMPT"], call.kwargs["timeout"]), ("0", 10))
        self.assertEqual(run.call_args.kwargs["env"], {**os.environ, "LC_ALL": "C"})


class WatchTests(unittest.TestCase):
    def watch(self, steps: list[tuple[float, dict | None]]) -> list[dict | None]:
        """Run one loop per (time, GitHub's answer); return the heads each page was given."""
        clock = iter([moment for moment, _ in steps])
        now = [0.0]
        drawn = []

        def sleep(_seconds):
            now[0] = next(clock, 1e9)

        def draw(_root, _common, _refresh, _live, heads):
            drawn.append(heads)

        now[0] = next(clock)
        with mock.patch.object(tc, "time", mock.Mock(monotonic=lambda: now[0], sleep=sleep)), \
                mock.patch.object(tc, "LiveSite"), mock.patch.object(tc, "git_ok", return_value=False), \
                mock.patch.object(tc, "remote_heads", side_effect=[answer for _, answer in steps]), \
                mock.patch.object(tc, "write_dashboard", side_effect=draw):
            tc.watch_dashboard(argparse.Namespace(interval=10), Path("."), Path("."))
        return drawn

    def test_keeps_the_last_answer_then_drops_it(self) -> None:
        a, b = {"t": "a"}, {"t": "b"}
        self.assertEqual(
            self.watch([(1, None), (10, a), (20, None), (190, None), (191, None), (200, None), (210, b), (220, {}), (230, None)]),
            [None, a, a, a, None, None, b, {}, {}],
        )

    def test_once_asks_github_and_the_first_page_does_not(self) -> None:
        with mock.patch.object(tc, "remote_heads", return_value={"t": "a"}) as ask, \
                mock.patch.object(tc, "check_live_site", return_value=None), \
                mock.patch.object(tc, "write_dashboard", return_value=Path("x")) as write:
            tc.show_map(argparse.Namespace(watch=False, once=True), Path("."), Path("."))
            self.assertEqual(write.call_args.kwargs["heads"], {"t": "a"})
            ask.reset_mock()
            write.side_effect = RuntimeError("stop here")
            with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(RuntimeError, "stop here"):
                tc.show_map(argparse.Namespace(watch=False, once=False, stop=False, interval=10), Path("."), Path(folder))
            ask.assert_not_called()
            self.assertEqual(write.call_args.args[2:], (10,))
            self.assertEqual(write.call_args.kwargs, {})


class WriteTests(RepoCase):
    def test_the_page_shows_it(self) -> None:
        self.commit("a")
        self.git("push", "-q", "origin", "task")
        for heads, expected in ((tc.remote_heads(self.repo), 1), (None, 0)):
            page = tc.write_dashboard(self.repo, tc.common_git_dir(self.repo), heads=heads).read_text(encoding="utf-8")
            self.assertEqual(page.count("Uploaded to GitHub, but not in main yet"), expected)
            self.assertIn("its work is in main on GitHub &nbsp; ☁️ uploaded to GitHub</p>", page)


def draw(target: str = "main", **extra) -> str:
    plane = {
        "name": "Task", "branch": "t", "folder": "/t", "ahead": 3, "behind": 0, "missing": False,
        "unsaved": 0, "files": ["a"], "overlaps": {}, "summary": "Work", "safe": False, **extra,
    }
    return dashboard.diagram({"target": target, "queue": ["Task"], "planes": [plane], "remote": (0, 0), "base": target, "root": "/r"})


def box(html: str) -> tuple[str, str, str, str]:
    """Colour, icon, sentence and everything after the sentence in the status box."""
    return re.search(
        r'<div class="st" style="--c:(#\w+)"><span class="ico" aria-hidden="true">([^<]*)</span><span class="say">([^<]*)(.*?)</div>', html,
    ).groups()


class DrawTests(unittest.TestCase):
    def test_note_sits_under_the_advice(self) -> None:
        colour, icon, sentence, rest = box(draw(uploaded=(3, 3)))
        self.assertEqual((colour, icon, sentence), ("#2a9d6f22", "✅", "Ready to test, then add to main"))
        self.assertEqual(rest, "<small><span>☁️</span><span>Uploaded to GitHub, but not in main yet</span></small></span>")

    def test_part_uploaded(self) -> None:
        _, icon, sentence, rest = box(draw(uploaded=(3, 5), behind=2))
        self.assertEqual((icon, sentence), ("🔄", "First, bring in the newest changes from main"))
        self.assertIn("<span>3 of 5 commits uploaded to GitHub</span>", rest)

    def test_note_makes_room_for_itself(self) -> None:
        for extra in ({}, {"behind": 2}):
            planes = [{"name": "T", "ahead": 1, "behind": 0, "missing": False, "unsaved": 0, "safe": False, "overlaps": {}, **extra}]
            plain = map_diagram.status_height(planes[0], "main")
            self.assertGreater(map_diagram.status_height({**planes[0], "uploaded": (1, 1)}, "main"), plain)

    def test_no_line_changes_nothing(self) -> None:
        before = draw()
        self.assertNotIn("☁", before)
        self.assertNotIn("<small>", before)
        for nothing in (None, (0, 0), (0, 4)):
            self.assertEqual(draw(uploaded=nothing), before)

    def test_advice_and_colour_stay(self) -> None:
        for extra in ({}, {"behind": 2}, {"unsaved": 2}, {"missing": True}):
            old, new = draw(**extra), draw(uploaded=(3, 3), **extra)
            self.assertEqual(box(old)[:3], box(new)[:3])
            colours = r'<circle[^>]*?fill="([^"]+)"(?: stroke="([^"]+)")?'
            self.assertEqual(re.findall(colours, old), re.findall(colours, new))

    def test_ordinary_target_names_are_not_cut(self) -> None:
        for name in ("main", "master", "trunk", "develop"):
            self.assertEqual(dashboard.upload_note({"uploaded": (1, 1)}, name), f"Uploaded to GitHub, but not in {name} yet")

    def test_uploaded_note_does_not_contradict_nothing_left_to_add(self) -> None:
        plane = {"nothing_to_add": True, "uploaded": (2, 2)}
        self.assertEqual(dashboard.upload_note(plane, "main"), "Its commits are uploaded to GitHub")
        self.assertEqual(dashboard.upload_note({**plane, "uploaded": (1, 2)}, "main"), "1 of 2 commits uploaded to GitHub")

    def test_long_target_names_stay_inside_the_box(self) -> None:
        for name in ("production-main", "W" * 14):
            self.assertLessEqual(dashboard.width(dashboard.upload_note({"uploaded": (1, 1)}, name), 13), 290)

    def test_target_is_shortened_and_escaped_once(self) -> None:
        svg = draw(target="<b>&release-candidate", uploaded=(1, 1))
        self.assertIn("but not in &lt;b&gt;&amp;r… yet</span>", svg)
        self.assertNotIn("<b>&", svg)
        self.assertNotIn("&amp;lt;", svg)


if __name__ == "__main__":
    unittest.main()


class InMainTests(RepoCase):
    """A branch whose newest commit GitHub's main already holds says so on the map."""

    def in_main(self) -> bool:
        (plane,) = self.collect()["planes"]
        return plane["in_main"]

    def test_merged_branch_is_in_main(self) -> None:
        self.commit("a")
        self.assertFalse(self.in_main())  # Not on GitHub yet.
        self.git("push", "-q", "origin", "task:main")
        self.git("fetch", "-q", "origin", at=self.repo)
        self.assertTrue(self.in_main())
        self.commit("b")
        self.assertFalse(self.in_main())  # A new commit main does not have.

    def test_new_branch_without_commits_is_not_called_in_main(self) -> None:
        self.assertFalse(self.in_main())


class InMainNoteTests(unittest.TestCase):
    def test_note_names_the_target(self) -> None:
        for name in ("main", "trunk"):
            self.assertEqual(dashboard.upload_note({"in_main": True}, name), f"All its commits are in {name} on GitHub")

    def test_in_main_wins_over_upload_counts(self) -> None:
        note = dashboard.upload_note({"in_main": True, "uploaded": (1, 1)}, "main")
        self.assertEqual(note, "All its commits are in main on GitHub")

    def test_long_target_stays_inside_the_box_and_is_escaped(self) -> None:
        for name in ("production-main", "W" * 14, "<b>&release-candidate"):
            note = dashboard.upload_note({"in_main": True}, name)
            self.assertLessEqual(dashboard.width(html.unescape(note), 13), 290)
            self.assertNotIn("<b>", note)

    def test_map_shows_a_tick_not_a_cloud(self) -> None:
        svg = draw(in_main=True, uploaded=(1, 1))
        self.assertIn("<small><span>✔️</span><span>All its commits are in main on GitHub</span></small>", svg)
        self.assertNotIn("☁", svg)
        self.assertIn("☁️", draw(uploaded=(1, 1)))

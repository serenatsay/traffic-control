"""Tests for the page's fingerprint and the small file an open page asks for changes."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dashboard  # noqa: E402
import traffic_control as tc  # noqa: E402
from test_map_layout import plane, project  # noqa: E402
from test_uploaded import RepoCase  # noqa: E402


def site(**extra) -> dict:
    return {
        "state": "live", "sha": "a" * 40, "subject": "Work", "pending": None, "pending_waiting": False, "failed": False,
        "behind": 0, "ahead": 0, "url": "s.dev", "reason": "", "checked": datetime(2026, 12, 3, 8, 43), **extra,
    }


def read(sidecar: Path) -> dict:
    return json.loads(re.fullmatch(r"window\.tcUpdate && window\.tcUpdate\((.*)\);\n", sidecar.read_text(encoding="utf-8"))[1])


class ReviewTests(unittest.TestCase):
    def test_banner_agrees_with_the_steps_when_main_has_split(self) -> None:
        data = project(plane("a"), remote=(2, 3))
        self.assertIn("Sort out main first", dashboard.next_step(data))
        self.assertNotIn("pull --ff-only", dashboard.page(data))

    def test_another_commands_half_written_file_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "page.html"
            other = Path(folder) / "page.html.tmp"
            other.write_text("theirs")
            dashboard.replace_text(page, "ours")
            self.assertEqual((page.read_text(), other.read_text()), ("ours", "theirs"))
            self.assertEqual(len(list(Path(folder).iterdir())), 2)

    def test_delete_stops_if_the_folder_could_not_be_removed(self) -> None:
        self.assertIn("&amp;&amp;", dashboard.page(project(plane("a", safe=True))))


class StampTests(unittest.TestCase):
    def test_time_alone_never_changes_it(self) -> None:
        data = project(plane("a"), refresh=10, live=site())
        first = dashboard.stamp(data)
        with mock.patch.object(dashboard, "datetime") as clock:
            clock.now.return_value = datetime(2031, 1, 1)
            self.assertEqual(dashboard.stamp(data), first)
        self.assertEqual(dashboard.stamp({**data, "live": site(checked=datetime(2026, 12, 31, 23, 59))}), first)

    def test_two_pages_at_different_times_differ_only_in_the_header(self) -> None:
        data = project(plane("a"), refresh=10, live=site())
        pages = [dashboard.page(data, datetime(2026, 12, 3, hour)) for hour in (8, 9)]
        self.assertNotEqual(*pages)
        self.assertEqual(*(re.sub(r'<span id="live".*?</span>', "", html) for html in pages))

    def test_every_visible_change_changes_it(self) -> None:
        base = project(plane("a"), refresh=10, live=site())
        match = {"label": "main on GitHub", "ref": "origin/main", "same": 3, "main": True}
        changes = [
            {**base, "planes": [plane("a", **extra)]}
            for extra in ({"ahead": 2}, {"behind": 1}, {"unsaved": 1}, {"uploaded": (1, 1)}, {"missing": True},
                          {"summary": "New"}, {"folder": "/x"}, {"agent": "codex"}, {"overlaps": {"b": ["f"]}}, {"already_in_main": True},
                          {"unsaved": 4}, {"unsaved": 4, "committed": match}, {"unsaved": 4, "committed": {**match, "same": 2}},
                          {"unsaved": 4, "committed": {**match, "ref": "main"}},
                          {"unsaved": 4, "copies": [{"name": "b", "folder": "/w/b", "same": 3}]},
                          {"unsaved": 4, "copies": [{"name": "c", "folder": "/w/c", "same": 3}]})
        ]
        changes += [{**base, "live": live} for live in (None, site(sha="b" * 40), site(behind=1), site(failed=True), site(state="unverified", reason="r"))]
        changes += [{**base, **extra} for extra in ({"remote": (0, 1)}, {"remote": None}, {"tree": "* x"}, {"project": "P"}, {"refresh": 20})]
        marks = [dashboard.stamp(data) for data in (base, *changes)]
        self.assertEqual(len(set(marks)), len(marks))


class SaveTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.html = Path(folder.name) / "traffic-control-dashboard.html"
        self.js = self.html.with_suffix(".js")
        self.data = project(plane("a"), refresh=10, live=site())

    def save(self, at: float, **extra) -> str:
        with mock.patch.object(dashboard.time, "time", return_value=at):
            dashboard.save(self.html, {**self.data, **extra})
        return self.html.read_text(encoding="utf-8")

    def test_unchanged_content_only_refreshes_the_small_file(self) -> None:
        first = self.save(100)
        self.assertEqual(read(self.js)["stamp"], dashboard.saved_stamp(self.html))
        with mock.patch.object(dashboard, "datetime") as clock:
            clock.now.return_value = datetime(2031, 1, 1)
            self.assertEqual(self.save(200, live=site(checked=datetime(2026, 12, 3, 8, 44))), first)
        self.assertEqual((read(self.js)["at"], read(self.js)["checked"]), (200_000, "Dec 3, 08:44"))

    def test_a_change_rewrites_both(self) -> None:
        first = self.save(100)
        mark = read(self.js)["stamp"]
        self.assertNotEqual(self.save(200, planes=[plane("b")], queue=["b"]), first)
        self.assertNotEqual(read(self.js)["stamp"], mark)
        self.assertEqual(read(self.js)["stamp"], dashboard.saved_stamp(self.html))

    def test_broken_or_missing_small_file(self) -> None:
        first = self.save(100)
        for content in (b"\xff\x00junk", b"", None):
            self.js.unlink() if content is None else self.js.write_bytes(content)
            self.assertEqual(self.save(300), first)
            self.assertEqual(read(self.js)["at"], 300_000)

    def test_broken_or_missing_page_is_rewritten(self) -> None:
        self.save(100)
        for content in (b"\xff\x00junk", b"", None):
            self.html.unlink() if content is None else self.html.write_bytes(content)
            self.assertIn("DO THIS NEXT", self.save(300))

    def test_one_off_map_removes_the_small_file_and_is_replaced_by_a_live_one(self) -> None:
        self.save(100)
        self.assertIn("Run map again to refresh.", self.save(200, refresh=None))
        self.assertFalse(self.js.exists())
        self.assertIsNone(dashboard.saved_stamp(self.html))
        self.save(300, refresh=None)  # Also fine when there is none to remove.
        self.assertIn("Live. Last change", self.save(400))
        self.assertTrue(self.js.exists())

    def test_page_is_replaced_before_the_small_file_and_nothing_is_left_over(self) -> None:
        with mock.patch.object(dashboard.os, "replace", wraps=dashboard.os.replace) as replace:
            self.save(100)
        self.assertEqual([call.args[1] for call in replace.call_args_list], [self.html, self.js])
        self.assertEqual(sorted(p.name for p in self.html.parent.iterdir()), sorted([self.html.name, self.js.name]))

    def test_small_file_holds_no_project_text(self) -> None:
        self.save(100, project="</script>secret")
        self.assertEqual(set(read(self.js)), {"stamp", "at", "checked"})


class RealRepoTests(RepoCase):
    def test_second_write_keeps_the_page(self) -> None:
        common = tc.common_git_dir(self.repo)
        path = tc.write_dashboard(self.repo, common, 10)
        before = path.stat()
        tc.write_dashboard(self.repo, common, 10)
        self.assertEqual((before.st_ino, before.st_mtime_ns), (path.stat().st_ino, path.stat().st_mtime_ns))
        self.commit("a")
        tc.write_dashboard(self.repo, common, 10)
        self.assertNotEqual(before.st_ino, path.stat().st_ino)
        tc.write_dashboard(self.repo, common)
        self.assertFalse(path.with_suffix(".js").exists())


if __name__ == "__main__":
    unittest.main()

"""Tests for the map's rows, copy boxes and step list."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import re
import sys
import unittest
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import dashboard  # noqa: E402
import map_chats  # noqa: E402
import map_diagram  # noqa: E402
import map_steps  # noqa: E402
import map_text  # noqa: E402

TEST = "Run the tests and tell me whether this branch is ready to merge."
MERGE = "Merge the latest main into this branch, resolve any conflicts and run the tests."
COMMIT = "Show me the uncommitted changes. Ask before committing, and don't discard any."


def plane(name: str, **extra) -> dict:
    return {
        "name": name, "branch": name, "folder": f"/w/{name}", "agent": "claude", "ahead": 1, "behind": 0, "missing": False,
        "unsaved": 0, "files": [name], "overlaps": {}, "summary": f"Summary of {name}", "safe": False, "uploaded": None, **extra,
    }


def project(*planes: dict, **extra) -> dict:
    ready = sorted(filter(map_steps.can_queue, planes), key=map_steps.merge_rank)
    return {
        "project": "Shop", "root": "/r", "target": "main", "base": "main", "remote": (0, 0), "main": None,
        "planes": list(planes), "queue": [p["name"] for p in ready], "tree": "", "refresh": None, "live": None, **extra,
    }


def behind(*planes: dict, **extra) -> dict:
    return project(*planes, **{"remote": (2, 0), "base": "origin/main", "main": plane("main", folder="/r"), **extra})


class Pres(HTMLParser):
    """The text a browser would give for each <pre>."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []
        self.inside = False

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "pre":
            self.inside, self.found = True, [*self.found, ""]

    def handle_endtag(self, tag) -> None:
        self.inside = self.inside and tag != "pre"

    def handle_data(self, data) -> None:
        if self.inside:
            self.found = [*self.found[:-1], self.found[-1] + data]


def texts(html: str) -> list[str]:
    parser = Pres()
    parser.feed(html)
    return parser.found


def circles(html: str) -> list[tuple[str, str]]:
    """(fill, label) of each numbered circle."""
    return re.findall(r'<circle cx="160" [^>]*fill="([^"]+)"[^>]*/><text[^>]*>([^<]+)<', html)


class RowTests(unittest.TestCase):
    def test_count_line_leaves_out_zeros(self) -> None:
        for ahead, missing, expected in (
            (4, 3, "4 new · missing 3 from main"), (2, 0, "2 new"), (0, 4, "missing 4 from main"), (0, 0, "No new commits"),
            (None, None, "Could not count its commits"),
        ):
            self.assertEqual(map_diagram.count_line(plane("a", ahead=ahead, behind=missing)), expected)

    def test_unknown_counts_do_not_crash_the_page(self) -> None:
        html = dashboard.page(project(plane("a", ahead=None, behind=None)))
        self.assertIn("Could not count its commits", html)
        self.assertNotIn("None new", html)

    def test_summary_moves_to_the_folder_list(self) -> None:
        data = project(plane("a"))
        self.assertNotIn("Summary of a", map_diagram.diagram(data))
        self.assertIn("Summary of a", dashboard.page(data))

    def test_only_the_first_circle_is_filled(self) -> None:
        html = map_diagram.diagram(project(plane("a"), plane("b", behind=1), plane("c", ahead=0)))
        self.assertEqual(circles(html), [("#2a9d6f", "1"), ("#fff", "2"), ("#dbe3ec", "–")])

    def test_every_circle_is_outlined_while_main_waits(self) -> None:
        dirty = plane("main", folder="/r", unsaved=2)
        for data in (behind(plane("a"), plane("b")), project(plane("a"), plane("b"), remote=(1, 1)), project(plane("a"), plane("b"), main=dirty)):
            self.assertEqual([fill for fill, _ in circles(map_diagram.diagram(data))], ["#fff", "#fff"])

    def test_parallel_tries_with_one_name_each_get_a_number_and_a_step(self) -> None:
        data = project(plane("Same", folder="/w/1"), plane("Same", folder="/w/2"))
        self.assertEqual([label for _, label in circles(map_diagram.diagram(data))], ["1", "2"])
        self.assertEqual([s.folder for s in map_steps.build_steps(data)], ["/w/1", "/w/2"])

    def test_remote_sentence_sits_on_the_github_line_and_always_fits(self) -> None:
        for remote in (None, (0, 0), (3, 0), (0, 4), (12345, 12345)):
            for target in ("main", "W" * 60):
                data = project(remote=remote, target=target, base=target)
                found = re.search(r'<text x="345" y="45" font-size="13"[^>]*>([^<]+)<', map_diagram.diagram(data))
                self.assertLessEqual(map_text.width(unescape(found[1]), 13), 605)
                if target == "main":
                    self.assertEqual(unescape(found[1]), map_diagram.remote_sentence(data))

    def test_long_target_labels_stay_left_of_the_line(self) -> None:
        for target in ("main", "master", "develop", "production-main", "W" * 50):
            for y in (45, 115):
                for text in re.findall(r">([^<]+)</text>", map_diagram.label(y, target, "on your Mac")):
                    self.assertLessEqual(map_text.width(unescape(text), 15), 162)

    def test_old_copy_note_stays(self) -> None:
        self.assertIn("compared with GitHub's main.", map_diagram.diagram(behind(plane("a"))))
        self.assertNotIn("compared with", map_diagram.diagram(project(plane("a"))))

    def test_status_box_is_html_with_the_whole_sentence(self) -> None:
        html = map_diagram.diagram(project(plane("gone", ahead=0, safe=True)))
        self.assertIn("Safe to delete: this work is already on GitHub", html)
        self.assertNotIn("foreignObject", html)
        self.assertGreater(html.index("Safe to delete"), html.index("</svg>"))
        self.assertIn('role="img"', html)

    def test_rows_never_touch(self) -> None:
        long = "a/very/long/folder/" * 8 + "file.ts"
        planes = [
            plane("W" * 60, overlaps={"other-task-" * 6: [long]}, files=[long]), plane("feature-" * 12, behind=99),
            plane("u", unsaved=3), plane("v", unsaved=1, uploaded=(1, 1)), plane("z", ahead=0, safe=True),
        ]
        for target in ("main", "release/" * 10):
            for data in (project(*planes, target=target), behind(*planes, target=target)):
                steps = map_steps.build_steps(data)
                queue = map_steps.queued(data)
                rows = [*queue, *(p for p in planes if p not in queue)]
                _, start = map_diagram.under_main(data, steps)
                centres, height = map_diagram.row_tops(rows, steps, target, start)
                edge = start
                for p, y in zip(rows, centres, strict=True):
                    pill = map_diagram.status_height(p, target) / 2
                    names = map_diagram.name_height(p) / 2
                    self.assertGreaterEqual(y - max(pill, names), edge)
                    box = map_steps.map_box(steps, p)
                    edge = max(y + names, y + pill + (10 + map_diagram.box_height(box.text, box.kind, 345) if box else 0))
                self.assertGreaterEqual(height, edge)

    def test_overlay_places_allow_for_the_live_row(self) -> None:
        live = {
            "state": "unverified", "sha": None, "subject": None, "pending": None, "pending_waiting": False, "failed": False,
            "behind": None, "ahead": None, "url": None, "reason": "x", "checked": datetime(2026, 1, 1),
        }
        html = map_diagram.diagram(project(plane("a"), live=live))
        tall = int(re.search(r'viewBox="0 -70 960 (\d+)"', html)[1])
        top = float(re.search(r'class="name" style="left:[\d.]+%;top:([\d.]+)%', html)[1])
        self.assertAlmostEqual(top / 100 * tall - 70, 180, delta=0.02)

    def test_hostile_names_are_escaped_everywhere(self) -> None:
        bad = '"><script>x</script>\'&'
        planes = (plane(bad, uploaded=(1, 1)), plane(bad + "2", unsaved=1), plane(bad + "3", ahead=0, safe=True),
                  plane(bad + "4", overlaps={bad: [bad]}))
        for data in (project(*planes, target=bad, project=bad), behind(*planes, target=bad)):
            html = dashboard.page({**data, "refresh": 10})
            self.assertNotIn("<script>x", html)
            self.assertNotIn('""><', html)


class MeasureTests(unittest.TestCase):
    def test_breaks_only_where_a_browser_does(self) -> None:
        for text, room, expected in (
            ("aaaa aaaa", 32, 2), ("aaaa-aaaa", 40, 2), ("aa/ aaaa/aaaa", 70, 2), ("x" * 10, 1000, 1), ("", 100, 1),
            ("fix-2", 1000, 1), ("one two", 1000, 1),
        ):
            self.assertEqual(map_text.line_count(text, 14, room), expected, text)
        # A browser does not break before a digit, so the whole word moves down.
        self.assertEqual(map_text.line_count("word word-22 word", 14, 80), 3)

    def test_text_under_a_task_has_one_width_on_every_screen(self) -> None:
        self.assertRegex(dashboard.CSS, r"\.side \.line\{max-width:(\d+)px\}")
        wide = int(re.search(r"\.side \.line\{max-width:(\d+)px\}", dashboard.CSS)[1])
        self.assertLessEqual(map_diagram.MESSAGE_ROOM, wide)
        # It also fits beside the copy button at the drawing's narrowest.
        self.assertLessEqual(wide, map_diagram.NARROWEST * 0.359375 - 2 - 13 - 92)
        self.assertIn(f"min-width:{map_diagram.NARROWEST}px", dashboard.CSS)

    def test_the_gap_under_a_message_is_snug(self) -> None:
        planes = [plane("a", unsaved=1), plane("b", unsaved=1), plane("c", unsaved=1)]
        data = project(*planes)
        steps = map_steps.build_steps(data)
        centres, _ = map_diagram.row_tops(planes, steps, "main", 110)
        box = map_steps.map_box(steps, planes[0])
        bottom = 23 + 10 + map_diagram.box_height(box.text, box.kind, 345) * map_diagram.SCALE
        gap = (centres[1] - centres[0]) * map_diagram.SCALE - bottom - 23
        self.assertTrue(39 <= gap <= 55, gap)


def chat(title: str, archived: bool = False, **extra) -> dict:
    return {"app": "claude", "title": title, "archived": archived, **extra}


class NameTests(unittest.TestCase):
    AUTO = "claude/objective-yalow-f03fd7"

    def test_made_up_branch_shows_its_chat_title(self) -> None:
        choices = dashboard.name_choices({"branch": self.AUTO, "folder": "/w/x", "chats": [chat("Fix the login page")]}, "")
        self.assertEqual(choices, ["Fix the login page", f"Fix the login page ({self.AUTO})"])

    def test_made_up_branch_with_no_chat_keeps_the_branch(self) -> None:
        self.assertEqual(dashboard.name_choices({"branch": self.AUTO, "folder": "/w/x", "chats": []}, ""), [self.AUTO])
        self.assertEqual(dashboard.name_choices({"branch": self.AUTO, "folder": "/w/x"}, ""), [self.AUTO])

    def test_made_up_branch_with_untitled_chat_keeps_the_branch(self) -> None:
        self.assertEqual(dashboard.name_choices({"branch": self.AUTO, "folder": "/w/x", "chats": [chat("")]}, ""), [self.AUTO])

    def test_chat_title_comes_from_the_chat_the_map_shows(self) -> None:
        chats = [chat("Old idea", archived=True), chat("Current work"), chat("Found nearby", found=True)]
        self.assertEqual(dashboard.name_choices({"branch": self.AUTO, "folder": "/w/x", "chats": chats}, "")[0], "Current work")

    def test_task_title_still_wins(self) -> None:
        plane = {"branch": self.AUTO, "folder": "/w/x", "chats": [chat("Chat name")]}
        self.assertEqual(dashboard.name_choices(plane, "Task name")[0], "Task name")

    def test_branch_someone_named_is_kept(self) -> None:
        for branch in ("feature/login", "claude/fix-login-page", "claude/branch-overlap-prevention-95f1f4", "main-abc123"):
            with self.subTest(branch=branch):
                plane = {"branch": branch, "folder": "/w/x", "chats": [chat("Chat name")]}
                self.assertEqual(dashboard.name_choices(plane, ""), [branch])

    def test_two_chats_with_one_title_fall_back_to_their_branches(self) -> None:
        planes = [{"branch": f"claude/quiet-{who}-a1b2c3", "folder": f"/w/{who}", "chats": [chat("Tidy up")]} for who in ("curie", "bohr")]
        names = dashboard.unique_names([dashboard.name_choices(p, "") for p in planes])
        self.assertEqual(names, ["Tidy up (claude/quiet-curie-a1b2c3)", "Tidy up (claude/quiet-bohr-a1b2c3)"])

    def test_chat_line_does_not_repeat_the_name(self) -> None:
        for name in ("Fix the login page", f"Fix the login page ({self.AUTO})"):
            with self.subTest(name=name):
                row = {"name": name, "branch": self.AUTO, "chats": [chat("Fix the login page")]}
                self.assertEqual(map_chats.words(row), ("", "Claude chat"))
                self.assertNotIn("Fix the login page<", map_chats.chat_line(row))
                self.assertIn('title="Fix the login page (Claude)"', map_chats.chat_line(row))

    def test_chat_line_keeps_its_small_print_under_a_chat_name(self) -> None:
        row = {"name": "Tidy up", "branch": self.AUTO, "chats": [chat("Old", archived=True), chat("Tidy up", found=True)]}
        self.assertEqual(map_chats.words(row), ("", "Claude chat · in this folder · 1 more chat"))

    def test_chat_line_keeps_a_title_that_differs_from_the_name(self) -> None:
        row = {"name": "Task name", "branch": "feature/x", "chats": [chat("Chat name")]}
        self.assertEqual(map_chats.words(row), ("Chat name", ""))


class CopyTests(unittest.TestCase):
    def test_map_shows_only_what_can_be_done_now(self) -> None:
        data = project(plane("a"), plane("b", behind=1), plane("u", unsaved=1), plane("v", unsaved=2), plane("z", ahead=0, safe=True))
        self.assertEqual(texts(map_diagram.diagram(data)), [TEST, COMMIT, COMMIT])

    def test_first_task_behind_gets_the_merge_message(self) -> None:
        self.assertEqual(texts(map_diagram.diagram(project(plane("b", behind=1)))), [MERGE])

    def test_get_newest_main_comes_first(self) -> None:
        html = map_diagram.diagram(behind(plane("a"), plane("u", unsaved=1)))
        self.assertEqual(texts(html), ["git -C /r pull --ff-only", COMMIT])
        self.assertIn("If you see an error, stop and ask for help.", html)
        first = lambda h: int(re.search(r'<circle cx="160" cy="(\d+)"', h)[1])  # noqa: E731
        self.assertGreater(first(html), first(map_diagram.diagram(project(plane("a")))) + 80)

    def test_other_main_steps_wait_without_a_box(self) -> None:
        for data in (project(plane("a"), remote=(1, 1)), project(plane("a"), main=plane("main", folder="/r", unsaved=1))):
            self.assertEqual(texts(map_diagram.diagram(data)), [])

    def test_map_texts_are_in_the_list(self) -> None:
        planes = (plane("a"), plane("b", behind=1), plane("u", unsaved=1))
        for data in (project(*planes), behind(*planes), behind(*planes, main=None)):
            steps = map_steps.build_steps(data)
            listed = texts(map_steps.step_list(steps))
            short = {step.short.text: step.box.text for step in steps if step.short}
            for text in texts(map_diagram.diagram(data, steps)):
                self.assertIn(short.get(text, text), listed)
            self.assertIn(COMMIT, short)

    def test_exact_text_survives(self) -> None:
        for text in ("one", "git a\ngit b", "  spaced 'quoted' <&> \"x\"", "a\n\nb"):
            self.assertEqual(texts(map_steps.copy_box(map_steps.Box("term", text, "x"))), [text])

    def test_strips_never_guess_a_chat(self) -> None:
        html = dashboard.page(behind(plane("a")))
        self.assertEqual(set(re.findall(r'<span class="where">([^<]+)<', html)), {"Paste into that branch's chat", "Terminal"})
        for gone in ("data-chat", "MOCKUP"):
            self.assertNotIn(gone, html)

    def test_copies_point_at_the_first_one(self) -> None:
        pair = [plane(n, unsaved=2, copies=[{"name": o, "folder": f"/w/{o}", "same": 2}]) for n, o in ("ab", "ba")]
        html = map_diagram.diagram(project(*pair))
        self.assertEqual(len(texts(html)), 1)
        self.assertIn("2 files not committed. 2 match a. Use the message under a<", html)

    def test_copy_works_without_live_updates(self) -> None:
        html = dashboard.page(project(plane("a")))
        self.assertIn("navigator.clipboard", html)
        self.assertNotIn("location.reload", html)
        self.assertIn('role="status"', html)


class PageTests(unittest.TestCase):
    def test_step_titles(self) -> None:
        title = lambda data: re.search(r'<details id="steps"><summary>([^<]+)<', dashboard.page(data))  # noqa: E731
        self.assertEqual(title(project(plane("a")))[1], "1 step")
        self.assertEqual(title(project(plane("a"), plane("b")))[1], "All 2 steps, in order")
        self.assertIsNone(title(project()))
        self.assertIn('<p class="card" id="steps">Nothing to do right now.</p>', dashboard.page(project()))

    def test_steps_are_numbered_and_finished_branches_add_none(self) -> None:
        html = dashboard.page(project(plane("a"), plane("z", ahead=0, safe=True), plane("b")))
        self.assertEqual(re.findall(r'<li id="(step-\d)"', html), ["step-1", "step-2"])

    def test_sections(self) -> None:
        html = dashboard.page(project(plane("a")))
        self.assertEqual(
            re.findall(r"<details( open)? id=\"(\w+)\"", html),
            [("", "steps"), (" open", "commands"), ("", "shared"), ("", "folders"), ("", "history"), ("", "symbols")],
        )
        self.assertGreater(html.index("<b>Key:</b>"), html.index("What the symbols mean"))

    def test_header(self) -> None:
        now = datetime(2026, 12, 3, 9, 54)
        self.assertIn(">Live. Last change 09:54<", dashboard.page(project(refresh=10), now))
        self.assertIn(">Snapshot taken Dec 03, 09:54. Run map again to refresh.<", dashboard.page(project(), now))
        self.assertIn("DO THIS NEXT: ", dashboard.page(project(), now))


if __name__ == "__main__":
    unittest.main()

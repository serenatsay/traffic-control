"""Tests for the "Live site" row at the top of the branch map."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import re
import sys
import unittest
from datetime import datetime
from html import unescape
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "traffic-control" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dashboard  # noqa: E402

SHA, PENDING = "213a576" + "a" * 33, "abc1234" + "b" * 33
GREEN, AMBER, BLUE, GREY = "#2a9d6f", "#e09a00", "#5b7cfa", "#8a8f98"


def project(**extra) -> dict:
    plane = {
        "name": "Task", "branch": "t", "folder": "/t", "ahead": 1, "behind": 2, "missing": False,
        "unsaved": 0, "files": ["a"], "overlaps": {}, "summary": "Work", "safe": False,
    }
    return {"target": "main", "queue": ["Task"], "planes": [plane], "remote": (1, 0), "base": "origin/main", "root": "/r", **extra}


def live(**extra) -> dict:
    return {
        "state": "live", "sha": SHA, "subject": "Merge search", "pending": None, "pending_waiting": False,
        "failed": False, "behind": 0, "ahead": 0, "url": "site.pages.dev", "reason": "",
        "checked": datetime(2026, 12, 3, 8, 43), **extra,
    }


def draw(target: str = "main", **extra) -> tuple[str, list[str]]:
    """The row's SVG and its text lines (after the "Live site" label)."""
    whole = dashboard.diagram(project(live=live(**extra), target=target))
    row = whole[whole.index('<g id="site"'):whole.index('<text x="20" y="45"')]
    return row, [unescape(t) for t in re.findall(r"<text[^>]*>([^<]*)</text>", row)][1:]


class LiveRowTest(unittest.TestCase):
    def check(self, colour: str, expected: list[str], **extra) -> str:
        row, texts = draw(**extra)
        self.assertEqual(texts, expected)
        self.assertEqual(set(re.findall(r'stroke="([^"]+)"', row)), {colour})
        return row

    def test_without_live_there_is_no_row_and_no_space_for_it(self) -> None:
        for data in (project(), project(live=None)):
            html = dashboard.diagram(data)
            self.assertRegex(html, r'<svg viewBox="0 0 960 \d+"')
            for gone in ("Live site", 'id="site"', "-30H330", 'y="-'):
                self.assertNotIn(gone, html)
        self.assertEqual(dashboard.diagram(project()), dashboard.diagram(project(live=None)))

    def test_nothing_else_moves(self) -> None:
        """Only the row, the taller drawing, and the words' shares of that height differ."""
        old, new = dashboard.diagram(project()), dashboard.diagram(project(live=live()))
        row, _ = draw()
        shares = re.compile(r"top:([\d.]+)%")
        view = re.compile(r'viewBox="0 (-?\d+) 960 (\d+)"')
        (top, tall), (_, height) = [tuple(map(int, view.search(t).groups())) for t in (new, old)]
        self.assertEqual((top, tall), (-70, height + 70))
        self.assertEqual(shares.sub("", view.sub("", new.replace(row, ""))), shares.sub("", view.sub("", old)))
        before, after = shares.findall(old), shares.findall(new)
        self.assertGreaterEqual(len(before), 3)
        for a, b in zip(before, after, strict=True):
            self.assertAlmostEqual(float(a) / 100 * height, float(b) / 100 * tall - 70, delta=0.02)

    def test_same_commit_matches_mockup(self) -> None:
        row = self.check(GREEN, [
            "Live: 213a576 “Merge latest main into warehouse order search”",
            "Verified Dec 3, 08:43. Same commit as main on GitHub. example-inventory.pages.dev",
        ], subject="Merge latest main into warehouse order search", url="example-inventory.pages.dev")
        self.assertIn('<path d="M190 -30H330"', row)
        self.assertIn('x="340" y="-34" font-size="14" font-weight="700"', row)
        self.assertIn('x="340" y="-14" font-size="13" style="fill:#5d7287"', row)
        self.assertNotIn("dasharray", row)

    def test_behind(self) -> None:
        head = "Live: 213a576 “Merge search”"
        self.check(AMBER, [head, "Verified Dec 3, 08:43. 13 commits on main are not live yet. site.pages.dev"], behind=13)
        self.check(AMBER, [head, "Verified Dec 3, 08:43. 1 commit on main is not live yet. site.pages.dev"], behind=1)

    def test_behind_and_ahead(self) -> None:
        row, texts = draw(behind=13, ahead=2)
        self.assertIn(AMBER, row)
        self.assertEqual(" ".join(texts[1:]), "Verified Dec 3, 08:43. 13 commits on main are not live yet. 2 live commits are not in main. site.pages.dev")

    def test_ahead_only(self) -> None:
        head = "Live: 213a576 “Merge search”"
        self.check(AMBER, [head, "Verified Dec 3, 08:43. 2 live commits are not in main. site.pages.dev"], ahead=2)
        self.check(AMBER, [head, "Verified Dec 3, 08:43. 1 live commit is not in main. site.pages.dev"], ahead=1)

    def test_could_not_compare(self) -> None:
        for extra in ({"behind": None}, {"ahead": None}, {"behind": None, "ahead": 4}):
            self.check(AMBER, [
                "Live: 213a576 “Merge search”",
                "Verified Dec 3, 08:43. Could not compare it with main. site.pages.dev",
            ], **extra)

    def test_failed_is_amber(self) -> None:
        row, texts = draw(failed=True)
        self.assertIn(AMBER, row)
        self.assertNotIn(GREEN, row)
        self.assertIn("The newest deploy failed.", " ".join(texts))

    def test_deploying(self) -> None:
        self.check(BLUE, ["Deploying abc1234 now", "Verified live right now: 213a576. Checked Dec 3, 08:43."],
                   state="deploying", pending=PENDING)
        self.check(BLUE, ["Deploy of abc1234 is waiting to start", "The live commit is not verified. Checked Dec 3, 08:43."],
                   state="deploying", pending=PENDING, pending_waiting=True, sha=None)
        self.check(BLUE, ["Deploying now", "The live commit is not verified. Checked Dec 3, 08:43."],
                   state="deploying", sha=None)

    def test_unverified_never_shows_a_commit(self) -> None:
        for failed in (False, True):
            row = self.check(GREY, ["Not verified: could not reach GitHub", "No commit shown. Checked Dec 3, 08:43."],
                             state="unverified", reason="could not reach GitHub", pending=PENDING, failed=failed)
            self.assertIn('stroke-dasharray="4 10"', row)
            self.assertNotIn("213a576", row)
            self.assertNotIn("abc1234", row)

    def test_live_without_sha_or_unknown_state_is_unverified(self) -> None:
        for extra in ({"sha": None}, {"state": "surprise"}):
            row, texts = draw(**extra)
            self.assertIn(GREY, row)
            self.assertTrue(texts[0].startswith("Not verified"))
            self.assertNotIn("213a576", row)

    def test_no_subject_has_no_quotes(self) -> None:
        for subject in (None, "", "  "):
            self.assertEqual(draw(subject=subject)[1][0], "Live: 213a576")

    def test_hostile_text_is_escaped(self) -> None:
        bad = "</text><script>alert(1)</script>\"'&‮\n"
        for extra in ({"subject": bad}, {"state": "unverified", "reason": bad}):
            row, texts = draw(**extra)
            self.assertNotIn("<script", row)
            self.assertIn("&lt;script&gt;", row)
            self.assertNotIn("‮", row)
            self.assertNotIn("\n", row)
        self.assertNotIn("<b", draw(target="<b>&")[0])
        self.assertNotIn("<b", draw(url="<b>.dev")[0])

    def test_bad_url_is_left_out(self) -> None:
        for url in (None, ""):
            self.assertEqual(draw(url=url)[1][1], "Verified Dec 3, 08:43. Same commit as main on GitHub.")

    def test_long_first_lines_are_cut(self) -> None:
        text = draw(subject="word " * 80)[1][0]
        self.assertTrue(text.endswith("…”"))
        self.assertLess(len(text), 90)
        self.assertLess(len(draw(subject="W" * 200)[1][0]), 55)
        self.assertTrue(draw(state="unverified", reason="x" * 300)[1][0].endswith("…"))

    def test_host_moves_to_third_line(self) -> None:
        host = "a-very-long-project-name-for-this-site.pages.dev"
        row, texts = draw(url=host)
        self.assertEqual(texts[1:], ["Verified Dec 3, 08:43. Same commit as main on GitHub.", host])
        self.assertIn('y="4"', row)

    def test_shows_the_address_and_possible_rollback(self) -> None:
        self.assertIn("site.pages.dev", " ".join(draw()[1]))
        text = " ".join(draw(state="unverified", sha=None, reason="the site does not match the last deploy")[1])
        self.assertIn("It may have been rolled back or changed in Cloudflare.", text)


if __name__ == "__main__":
    unittest.main()

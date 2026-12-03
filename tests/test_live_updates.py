import hermetic  # noqa: F401  (must come first)

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import traffic_control as tc

LIVE = {"state": "live", "sha": "a" * 40, "reason": ""}


class LiveUpdateTests(unittest.TestCase):
    def test_a_slow_check_does_not_hold_up_the_map_or_start_twice(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(_root):
            release.wait(5)
            return LIVE

        with mock.patch.object(tc, "check_live_site", side_effect=slow) as check, mock.patch.object(tc, "LIVE_CHECK_SECONDS", 0):
            site = tc.LiveSite(Path("."))
            self.assertIsNone(site.latest())
            self.assertIsNone(site.latest())
            self.assertEqual(check.call_count, 1)
            release.set()
            site.thread.join(5)
        self.assertEqual(site.latest(), LIVE)

    def test_checks_once_a_minute(self) -> None:
        with mock.patch.object(tc, "check_live_site", return_value=LIVE) as check, mock.patch.object(tc.time, "monotonic") as clock:
            clock.return_value = 100.0
            site = tc.LiveSite(Path("."))
            for moment, expected in ((100.0, 1), (159.0, 1), (160.0, 2)):
                clock.return_value = moment
                site.latest()
                site.thread.join(5)
                self.assertEqual(check.call_count, expected)

    def test_old_or_failed_answers_stop_showing_a_commit(self) -> None:
        with mock.patch.object(tc, "check_live_site", return_value=LIVE):
            site = tc.LiveSite(Path("."))
            site.latest()
            site.thread.join(5)
        site.answered -= tc.LIVE_STALE_SECONDS + 1
        old = site.latest()
        self.assertEqual((old["state"], old["sha"]), ("unverified", None))
        with mock.patch.object(tc, "check_live_site", side_effect=RuntimeError("x")), mock.patch("sys.stderr"):
            site._check(site.started)
        self.assertIsNone(site.latest())

    def test_a_stuck_check_is_replaced_and_its_late_answer_ignored(self) -> None:
        with mock.patch.object(tc, "check_live_site", return_value=LIVE):
            site = tc.LiveSite(Path("."))
            site.started, site.thread = 1.0, mock.Mock(is_alive=lambda: True)
            with mock.patch.object(tc.time, "monotonic", return_value=1.0 + tc.LIVE_STALE_SECONDS):
                site.latest()
            site.thread.join(5)
            site.answer = None
            site._check(1.0)
        self.assertIsNone(site.answer)


if __name__ == "__main__":
    unittest.main()

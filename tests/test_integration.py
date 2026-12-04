"""Tests for the one chat that brings work together: integrate, the merge guard and the map line."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import dashboard  # noqa: E402
import integration  # noqa: E402
import traffic_control as tc  # noqa: E402
from test_chat_links import CLAUDE, CODEX, ONE, TWO, RegistryCase  # noqa: E402
from test_map_layout import plane, project  # noqa: E402
from test_traffic_control import SCRIPT  # noqa: E402

BOTH = {**CODEX, **CLAUDE}
NONE = {"CODEX_THREAD_ID": "", "CLAUDE_CODE_SESSION_ID": ""}
ODD = ("x", [1], {}, {"app": "codex", "id": ONE}, {"app": "codex", "id": "bad", "since": "2026-01-01T00:00:00Z"},
       {"app": "codex", "id": ONE.upper(), "since": "2026-01-01T00:00:00Z"}, {"app": "other", "id": ONE, "since": "2026-01-01T00:00:00Z"},
       {"app": "codex", "id": ONE, "since": "soon"}, {"app": "codex", "id": ONE, "since": "2026-01-01T00:00:00"},
       {"app": "codex", "id": ONE, "since": 5})
UNREADABLE = "could not be read"


def lock_is_free(common: Path) -> bool:
    """Whether another command could take the registry lock right now."""
    import fcntl

    with (common / "traffic-control.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        return True


def name_codex_chat(title: str) -> None:
    codex = Path(hermetic.HOME) / ".codex"
    codex.mkdir(exist_ok=True)
    (codex / "session_index.jsonl").write_text(json.dumps({"id": ONE, "thread_name": title}) + "\n")


class IntegrateCase(RegistryCase):
    def setUp(self) -> None:
        super().setUp()
        index = Path(hermetic.HOME) / ".codex/session_index.jsonl"
        self.addCleanup(lambda: index.unlink(missing_ok=True))

    def integrate(self, *args: str, env: dict = CODEX, success: bool = True) -> dict:
        return self.run_as(env, self.repo, "integrate", *args, success=success)

    def spoil(self, odd: object) -> None:
        if not self.registry.exists():
            self.cli(self.repo, "status")
        data = json.loads(self.registry.read_text()) if self.registry.exists() else {"version": 1, "tasks": {}}
        self.registry.write_text(json.dumps({**data, "integrator": odd}))

    def saved(self) -> dict | None:
        return json.loads(self.registry.read_text()).get("integrator") if self.registry.exists() else None

    def text(self, env: dict, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args], env={**os.environ, **env},
            capture_output=True, text=True, check=False,
        )


class IntegrateTests(IntegrateCase):
    def test_nobody_holds_it(self) -> None:
        self.assertEqual(self.integrate(), {"action": "integrator", "holder": None})
        shown = self.text(CODEX, "integrate")
        self.assertEqual(shown.returncode, 0)
        self.assertIn("No chat is bringing work together yet", shown.stdout)
        self.assertIsNone(self.saved())

    def test_claim_and_show(self) -> None:
        name_codex_chat("Release <b>day</b>")
        claimed = self.integrate("--claim")
        self.assertEqual(claimed["action"], "integrator_claimed")
        self.assertFalse(claimed["already"])
        saved = self.saved()
        self.assertEqual((saved["app"], saved["id"]), ("codex", ONE))
        since = datetime.fromisoformat(saved["since"].replace("Z", "+00:00"))
        self.assertEqual(since.utcoffset(), timezone.utc.utcoffset(None))
        mine = self.integrate()["holder"]
        self.assertEqual((mine["app"], mine["title"], mine["this_chat"]), ("codex", "Release <b>day</b>", True))
        self.assertFalse(self.integrate(env=CLAUDE)["holder"]["this_chat"])
        shown = self.text(CLAUDE, "integrate").stdout
        self.assertIn('Bringing work together: the Codex chat "Release <b>day</b>"', shown)
        self.assertNotIn(ONE, shown + json.dumps(mine))

    def test_claiming_again_keeps_the_time(self) -> None:
        self.integrate("--claim")
        first = self.saved()
        again = self.integrate("--claim")
        self.assertTrue(again["already"])
        self.assertEqual(self.saved(), first)

    def test_another_chat_is_refused_and_told_who(self) -> None:
        name_codex_chat("Release day")
        self.integrate("--claim")
        before = self.registry.read_bytes()
        refused = self.integrate("--claim", env=CLAUDE, success=False)["error"]
        self.assertIn('the Codex chat "Release day" already brings work together', refused)
        self.assertIn("--take-over", refused)
        self.assertIn("only after they say yes", refused)
        self.assertEqual(self.registry.read_bytes(), before)

    def test_take_over(self) -> None:
        name_codex_chat("Release day")
        self.integrate("--claim")
        taken = self.integrate("--claim", "--take-over", env=CLAUDE)
        self.assertEqual(taken["previous"]["title"], "Release day")
        self.assertEqual((self.saved()["app"], self.saved()["id"]), ("claude", TWO))
        said = self.text(CODEX, "integrate", "--claim", "--take-over").stdout
        self.assertIn("taking over from a Claude chat whose name I could not find", said)
        self.assertEqual(self.saved()["app"], "codex")

    def test_take_over_needs_claim(self) -> None:
        self.assertIn("--claim", self.integrate("--take-over", success=False)["error"])
        self.assertIsNone(self.saved())

    def test_release(self) -> None:
        self.assertIsNone(self.integrate("--release")["previous"])
        name_codex_chat("Release day")
        self.integrate("--claim")
        for env in (CLAUDE, NONE):
            refused = self.integrate("--release", env=env, success=False)["error"]
            self.assertIn('the Codex chat "Release day"', refused)
        self.assertEqual(self.saved()["id"], ONE)
        released = self.integrate("--release")
        self.assertEqual(released["previous"]["app"], "codex")
        self.assertIsNone(self.saved())

    def test_unclear_chats(self) -> None:
        self.assertIn("--agent", self.integrate("--claim", env=BOTH, success=False)["error"])
        self.assertIn("could not tell which chat", self.integrate("--claim", env=NONE, success=False)["error"])
        self.assertIn("could not tell which chat", self.integrate("--claim", env={"CODEX_THREAD_ID": "<b>"}, success=False)["error"])
        self.assertIsNone(self.saved())
        self.integrate("--claim", "--agent", "claude", env=BOTH)
        self.assertEqual(self.saved()["app"], "claude")

    def test_an_unreadable_record_is_never_ignored(self) -> None:
        self.cli(self.repo, "start", "Quiz")
        for odd in ODD:
            with self.subTest(odd=odd):
                self.spoil(odd)
                before = self.registry.read_bytes()
                shown = self.integrate(env=CLAUDE)
                self.assertIsNone(shown["holder"])
                self.assertTrue(shown["unreadable"])
                self.assertIn("Bringing work together: unclear — the saved record could not be read", self.text(CLAUDE, "integrate").stdout)
                claim = self.integrate("--claim", env=CLAUDE, success=False)["error"]
                self.assertIn(UNREADABLE, claim)
                self.assertIn("--take-over", claim)
                for env in (CLAUDE, CODEX, NONE):
                    self.assertIn(UNREADABLE, self.integrate("--release", env=env, success=False)["error"])
                html = Path(self.cli(self.repo, "map", "--once")["path"]).read_text()
                self.assertIn("Bringing work together: unclear — the saved record could not be read", html)
                self.assertEqual(self.registry.read_bytes(), before)
        taken = self.integrate("--claim", "--take-over", env=CLAUDE)
        self.assertTrue(taken["reset"])
        self.assertEqual(self.saved()["app"], "claude")

    def test_an_empty_record_means_nobody(self) -> None:
        self.spoil(None)
        self.assertNotIn("unreadable", self.integrate())
        self.integrate("--claim")
        self.assertEqual(self.saved()["app"], "codex")

    def test_release_by_an_unclear_chat_asks_for_the_app(self) -> None:
        self.integrate("--claim")
        self.assertIn("Add --agent codex or --agent claude", self.integrate("--release", env=BOTH, success=False)["error"])
        self.integrate("--release", "--agent", "codex", env=BOTH)
        self.assertIsNone(self.saved())

    def test_nobody_words_leave_the_choice_to_the_user(self) -> None:
        said = self.text(CODEX, "integrate").stdout
        self.assertIn("No chat is bringing work together yet. Ask one chat to do it; it takes the role with integrate --claim, "
                      "or when it first merges a task.", said)
        self.assertNotIn("The first chat to merge", said)


class DescribeTests(unittest.TestCase):
    holder = {"app": "codex", "id": ONE, "since": "2026-12-04T10:15:00Z"}

    def test_describe(self) -> None:
        names = {("codex", ONE): ("Ship it", True)}
        shown = integration.describe(self.holder, {"app": "codex", "id": ONE}, names)
        self.assertEqual(shown, {"app": "codex", "title": "Ship it", "archived": True, "since": "2026-12-04T10:15:00Z", "this_chat": True})
        self.assertFalse(integration.describe(self.holder, None, {})["this_chat"])
        self.assertEqual(integration.describe(self.holder, None, {})["title"], "")

    def test_words(self) -> None:
        for title, archived, expected in (
            ("Ship it", False, 'the Codex chat "Ship it"'), ("", None, "a Codex chat whose name I could not find"),
            ("Ship it", True, 'the Codex chat "Ship it" (archived)'),
        ):
            self.assertEqual(integration.label({"app": "codex", "title": title, "archived": archived}), expected)

    def test_archived_holder_text(self) -> None:
        shown = integration.describe(self.holder, None, {("codex", ONE): ("Ship it", True)})
        said = integration.show_text(shown)
        self.assertIn('the Codex chat "Ship it" (archived), since Dec 4, 10:15 UTC', said)
        self.assertIn("That chat is archived. If the user says yes, another chat can take over", said)

    def test_holder_validation(self) -> None:
        self.assertEqual(integration.holder({"integrator": self.holder}), self.holder)
        self.assertEqual(integration.holder({"integrator": {**self.holder, "extra": 1}}), self.holder)
        self.assertIsNone(integration.holder({}))


class MergeGuardTests(IntegrateCase):
    def setUp(self) -> None:
        super().setUp()
        task = self.cli(self.repo, "start", "Quiz")
        self.commit(Path(task["folder"]), "quiz.txt", "quiz\n", "Quiz")
        self.main = self.git(self.repo, "rev-parse", "main").stdout

    def merge(self, *args: str, env: dict = CODEX, success: bool = True) -> dict:
        return self.run_as(env, self.repo, "merge", "Quiz", *args, success=success)

    def unchanged(self) -> None:
        self.assertEqual(self.git(self.repo, "rev-parse", "main").stdout, self.main)

    def test_another_chat_cannot_merge(self) -> None:
        name_codex_chat("Release day")
        self.integrate("--claim")
        before = self.registry.read_bytes()
        for env in (CLAUDE, NONE, BOTH):
            with self.subTest(env=env):
                refused = self.merge("--apply", env=env, success=False)["error"]
                self.assertIn('the Codex chat "Release day"', refused)
                self.assertIn("I did not change anything", refused)
                self.unchanged()
                self.assertEqual(self.registry.read_bytes(), before)

    def test_refusal_comes_before_fetching(self) -> None:
        self.integrate("--claim")
        self.git(self.repo, "remote", "add", "origin", str(self.base / "missing.git"))
        refused = self.merge("--apply", env=CLAUDE, success=False)["error"]
        self.assertIn("brings work together", refused)
        self.assertFalse((self.repo / ".git/FETCH_HEAD").exists())

    def test_the_holder_merges(self) -> None:
        self.integrate("--claim")
        merged = self.merge("--apply")
        self.assertEqual(merged["action"], "merged")
        self.assertFalse(merged["integrator_claimed"])
        self.assertEqual(merged["integrator"]["app"], "codex")
        both = self.merge("--apply", "--agent", "codex", env=BOTH)
        self.assertEqual(both["action"], "reconciled")

    def test_first_merge_claims(self) -> None:
        done = self.text(CODEX, "merge", "Quiz", "--apply")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("This chat now brings work together", done.stdout)
        self.assertEqual((self.saved()["app"], self.saved()["id"]), ("codex", ONE))

    def test_first_merge_claims_in_json(self) -> None:
        merged = self.merge("--apply", env=CLAUDE)
        self.assertTrue(merged["integrator_claimed"])
        self.assertEqual(merged["integrator"]["app"], "claude")
        self.assertEqual(self.saved()["app"], "claude")

    def test_unknown_chat_merges_with_a_note(self) -> None:
        merged = self.merge("--apply", env=NONE)
        self.assertEqual(merged["action"], "merged")
        self.assertFalse(merged["integrator_claimed"])
        self.assertIn("could not tell which chat", merged["integrator_note"])
        self.assertIsNone(self.saved())
        said = self.text(NONE, "merge", "Quiz", "--apply").stdout
        self.assertIn("integrate --claim", said)

    def test_an_unreadable_record_stops_merges(self) -> None:
        for odd in ODD:
            with self.subTest(odd=odd):
                self.spoil(odd)
                before = self.registry.read_bytes()
                for env in (CODEX, NONE):
                    refused = self.merge("--apply", env=env, success=False)["error"]
                    self.assertIn(UNREADABLE, refused)
                    self.assertIn("I did not change anything", refused)
                    self.assertIn("integrate --claim --take-over", refused)
                checked = self.merge(env=CODEX)
                self.assertTrue(checked["integrator_unreadable"])
                self.assertIn("Bringing work together: unclear — the saved record could not be read", self.text(CODEX, "merge", "Quiz").stdout)
                self.unchanged()
                self.assertEqual(self.registry.read_bytes(), before)

    def test_only_a_real_merge_claims(self) -> None:
        task = self.cli(self.repo, "status")["tasks"][0]
        self.git(self.repo, "merge", "--no-ff", "--no-edit", task["branch"])
        done = self.merge("--apply")
        self.assertEqual(done["action"], "reconciled")
        self.assertFalse(done["integrator_claimed"])
        self.assertIsNone(self.saved())

    def test_failed_merge_does_not_claim(self) -> None:
        (self.repo / "feature.txt").write_text("dirty\n")
        self.merge("--apply", success=False)
        self.assertIsNone(self.saved())

    def test_check_only_reports_and_changes_nothing(self) -> None:
        checked = self.merge(env=CLAUDE)
        self.assertEqual(checked["action"], "ready_to_merge")
        self.assertIsNone(checked["integrator"])
        self.assertIsNone(self.saved())  # Checking never claims the role.
        name_codex_chat("Release day")
        self.integrate("--claim")
        before = self.registry.read_bytes()
        checked = self.merge(env=CLAUDE)
        self.assertEqual(checked["integrator"]["title"], "Release day")
        self.assertIn('Bringing work together: the Codex chat "Release day"', self.text(CLAUDE, "merge", "Quiz").stdout)
        self.assertEqual(self.registry.read_bytes(), before)
        self.unchanged()


class MapLineTests(unittest.TestCase):
    def page(self, holder: dict | None) -> str:
        return dashboard.page(project(plane("a"), integrator=holder), datetime(2026, 1, 1))

    def test_nobody(self) -> None:
        self.assertIn("Bringing work together: no chat yet — ask one chat to take it (integrate --claim)", self.page(None))
        self.assertNotIn("first chat to merge", self.page(None))
        self.assertIn("Bringing work together: no chat yet", dashboard.page(project(plane("a")), datetime(2026, 1, 1)))

    def test_holder_is_escaped(self) -> None:
        html = self.page({"app": "codex", "title": "Ship <img src=x> & go", "archived": False, "since": "2026-12-04T10:15:00Z"})
        self.assertIn("Bringing work together: <b>Ship &lt;img src=x&gt; &amp; go</b> (Codex)", html)
        self.assertNotIn("<img src=x>", html)
        self.assertNotIn("archived", html.split('id="integrator"')[1].split("</p>")[0])

    def test_unnamed_and_archived(self) -> None:
        html = self.page({"app": "claude", "title": "", "archived": True, "since": "2026-12-04T10:15:00Z"})
        line = html.split('id="integrator"')[1].split("</p>")[0]
        self.assertIn("a Claude chat whose name was not found", line)
        self.assertIn("archived", line)
        self.assertIn("hand this role to another chat", line)

    def test_unreadable(self) -> None:
        self.assertIn("Bringing work together: unclear — the saved record could not be read", self.page({"unreadable": True}))

    def test_stamp_follows_the_holder(self) -> None:
        holder = {"app": "codex", "title": "A", "archived": False, "since": "2026-12-04T10:15:00Z"}
        stamps = {dashboard.stamp(project(plane("a"), refresh=10, integrator=h)) for h in (None, holder, {**holder, "archived": True})}
        self.assertEqual(len(stamps), 3)


class MapFromRegistryTests(IntegrateCase):
    def test_map_names_the_holder_and_writes_nothing(self) -> None:
        self.cli(self.repo, "start", "Quiz")
        name_codex_chat("Ship <b>it</b>")
        self.integrate("--claim")
        before = self.registry.read_bytes()
        html = tc.write_dashboard(self.repo, self.repo / ".git").read_text()
        self.assertIn("Bringing work together: <b>Ship &lt;b&gt;it&lt;/b&gt;</b> (Codex)", html)
        self.assertNotIn(ONE, html)
        self.assertEqual(self.registry.read_bytes(), before)

    def test_holder_is_read_inside_the_lock(self) -> None:
        self.integrate("--claim")
        seen = []
        real = integration.map_holder
        with mock.patch.object(integration, "map_holder", side_effect=lambda data: seen.append(lock_is_free(self.repo / ".git")) or real(data)):
            tc.write_dashboard(self.repo, self.repo / ".git")
        self.assertEqual(seen, [False])


if __name__ == "__main__":
    unittest.main()

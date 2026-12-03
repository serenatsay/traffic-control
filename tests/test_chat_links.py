"""Tests for linking chats to branches, and for showing them on the map."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import json
import os
import re
import subprocess
import sys
import unittest
from datetime import datetime
from html import unescape
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import chat_links  # noqa: E402
import chat_names  # noqa: E402
import dashboard  # noqa: E402
import map_chats  # noqa: E402
import map_diagram  # noqa: E402
import map_steps  # noqa: E402
import traffic_control as tc  # noqa: E402
from test_map_layout import plane, project  # noqa: E402
from test_traffic_control import SCRIPT, GitFixture  # noqa: E402

ONE, TWO, THREE = (f"01a23cf4-0000-71b3-9834-a8bb2c5e000{n}" for n in (1, 2, 3))
CODEX, CLAUDE = {"CODEX_THREAD_ID": ONE}, {"CLAUDE_CODE_SESSION_ID": TWO}


class CurrentChatTests(unittest.TestCase):
    def test_which_chat(self) -> None:
        both = {**CODEX, **CLAUDE}
        for env, agent, expected in (
            ({}, None, None), (CODEX, None, ("codex", ONE)), (CLAUDE, None, ("claude", TWO)),
            ({**CLAUDE, "CLAUDE_CODE_CHILD_SESSION": "1"}, None, ("claude", TWO)),
            (both, None, None), (both, "codex", ("codex", ONE)), (both, "claude", ("claude", TWO)), (both, "other", None),
            (CODEX, "codex", ("codex", ONE)), (CODEX, "claude", None), (CLAUDE, "other", None),
            ({"CODEX_THREAD_ID": ""} | CLAUDE, None, ("claude", TWO)),
            ({"CODEX_THREAD_ID": "bad"} | CLAUDE, None, None),
        ):
            with self.subTest(env=env, agent=agent):
                found = chat_links.current_chat(env, agent)
                self.assertEqual(found and (found["app"], found["id"]), expected)

    def test_invalid_ids(self) -> None:
        for bad in ("x", ONE + "\n", ONE.upper(), f"../{ONE}", ONE[:-1], "<b>", "0" * 36):
            self.assertIsNone(chat_links.current_chat({"CODEX_THREAD_ID": bad}))

    def test_malformed_links_are_ignored(self) -> None:
        good = {"app": "codex", "id": ONE}
        for raw in (None, [], "x", {"b": "x"}, {"b": {}}, {"b": [1, None, {}, {"app": "x", "id": ONE}, {"app": "codex", "id": 3}, {"app": [], "id": ONE}]}):
            self.assertEqual(chat_links.links({"chats": raw}, "b"), [])
        self.assertEqual(chat_links.links({"chats": {"b": [{"bad": 1}, {**good, "extra": "dropped"}]}}, "b"), [good])
        self.assertEqual(chat_links.links({}, "b"), [])


class RegistryCase(GitFixture):
    def setUp(self) -> None:
        super().setUp()
        self.registry = self.repo / ".git/traffic-control.json"

    def run_as(self, env: dict, folder: Path, *args: str, success: bool = True) -> dict:
        return self.cli(folder, *args, success=success, env={**os.environ, **env})

    def chats(self) -> dict:
        data = json.loads(self.registry.read_text()) if self.registry.exists() else {}
        return {branch: [(c["app"], c["id"]) for c in found] for branch, found in data.get("chats", {}).items()}

    def task(self, name: str = "Quiz") -> Path:
        return Path(self.cli(self.repo, "start", name)["folder"])


class LinkingTests(RegistryCase):
    def test_start_elsewhere_never_links(self) -> None:
        self.run_as(CODEX, self.repo, "start", "Quiz", "--agent", "codex")
        self.run_as(CODEX, self.repo, "start", "Quiz", "--agent", "codex")
        self.run_as(CODEX, self.repo, "resume", "Quiz")
        self.run_as(CODEX, self.repo, "handoff", "Quiz", "--note", "n")
        self.assertEqual(self.chats(), {})

    def test_start_resume_and_handoff_link_from_the_task_folder(self) -> None:
        folder = self.task()
        (folder / "sub").mkdir()
        self.run_as(CODEX, folder / "sub", "start", "Quiz")
        self.assertEqual(self.chats(), {"traffic/quiz": [("codex", ONE)]})
        self.run_as(CLAUDE, folder, "resume", "Quiz")
        self.run_as({"CODEX_THREAD_ID": THREE}, folder, "handoff", "Quiz", "--note", "n")
        self.assertEqual(self.chats(), {"traffic/quiz": [("codex", ONE), ("claude", TWO), ("codex", THREE)]})
        self.run_as(CODEX, folder, "resume", "Quiz")
        self.assertEqual(self.chats(), {"traffic/quiz": [("claude", TWO), ("codex", THREE), ("codex", ONE)]})

    def test_adopting_a_worktree_links(self) -> None:
        folder = self.base / "mine"
        self.git(self.repo, "worktree", "add", "-b", "mine", str(folder))
        self.run_as(CLAUDE, folder, "start", "Mine", "--agent", "claude")
        self.assertEqual(self.chats(), {"mine": [("claude", TWO)]})

    def test_parallel_attempt_from_a_task_folder_does_not_link(self) -> None:
        self.run_as(CODEX, self.task(), "start", "Quiz", "--parallel")
        self.assertEqual(self.chats(), {})

    def test_both_ids(self) -> None:
        folder, both = self.task(), {**CODEX, **CLAUDE}
        self.run_as(both, folder, "resume", "Quiz")
        self.assertEqual(self.chats(), {})
        self.run_as(both, folder, "start", "Quiz", "--agent", "claude")
        self.run_as(both, folder, "resume", "Quiz", "--agent", "codex")
        self.assertEqual(self.chats(), {"traffic/quiz": [("claude", TWO), ("codex", ONE)]})
        self.assertIn("--agent", self.run_as(both, folder, "link", success=False)["error"])
        self.run_as(both, folder, "link", "--agent", "claude")
        self.assertEqual(self.chats()["traffic/quiz"][-1], ("claude", TWO))

    def test_no_chat_is_silent_and_successful(self) -> None:
        folder = self.task()
        for args in (("start", "Quiz"), ("resume", "Quiz"), ("handoff", "Quiz", "--note", "n")):
            self.assertNotIn("chat_linked", self.run_as({"CODEX_THREAD_ID": "bad"}, folder, *args))
        self.assertEqual(self.chats(), {})

    def test_failed_operations_do_not_link(self) -> None:
        folder = self.task()
        self.run_as(CODEX, folder, "handoff", "Quiz", "--note", " ", success=False)
        self.git(folder, "switch", "-c", "other")
        self.run_as(CODEX, folder, "resume", "Quiz", success=False)
        self.run_as(CODEX, folder, "handoff", "Quiz", "--note", "n")  # Works, but the folder is on another branch.
        self.assertEqual(self.chats(), {})

    def test_old_and_odd_registries_still_work(self) -> None:
        folder = self.task()
        self.assertNotIn("chats", json.loads(self.registry.read_text()))
        for odd in ("x", [1], {"traffic/quiz": 3}, {"traffic/quiz": [None, {"app": "z"}], "kept": [{"app": "codex", "id": THREE}]}):
            self.registry.write_text(json.dumps({**json.loads(self.registry.read_text()), "chats": odd}))
            self.cli(self.repo, "status")
            self.assertIn("path", self.cli(self.repo, "map", "--once"))
            self.run_as(CODEX, folder, "resume", "Quiz")
            self.assertEqual(self.chats()["traffic/quiz"], [("codex", ONE)])
        self.assertEqual(self.chats()["kept"], [("codex", THREE)])
        self.cli(self.repo, "handoff", "Quiz", "--note", "n")  # Other commands keep the links.
        self.assertEqual(self.chats()["traffic/quiz"], [("codex", ONE)])
        self.assertEqual(json.loads(self.registry.read_text())["version"], 1)

    def test_many_at_once(self) -> None:
        self.task()
        ids = [f"01a23cf4-0000-71b3-9834-a8bb2c5e{n:04x}" for n in range(12)]
        running = [
            subprocess.Popen([sys.executable, str(SCRIPT), "--repo", str(self.repo), "link", "Quiz"], env={**os.environ, "CODEX_THREAD_ID": i},
                             stdout=subprocess.DEVNULL) for i in ids
        ]
        self.assertEqual([p.wait() for p in running], [0] * len(ids))
        self.assertEqual(sorted(self.chats()["traffic/quiz"]), [("codex", i) for i in ids])


class LinkCommandTests(RegistryCase):
    def link(self, *args: str, folder: Path | None = None, env: dict = CODEX, success: bool = True) -> dict:
        return self.run_as(env, folder or self.repo, "link", *args, success=success)

    def test_by_title_id_branch_and_current_folder(self) -> None:
        folder = self.task("Grammar quiz")
        other = self.base / "other"
        self.git(self.repo, "worktree", "add", "-b", "codex/other", str(other))
        for args, where, branch in (
            (("grammar QUIZ",), self.repo, "traffic/grammar-quiz"), (("grammar-quiz",), self.repo, "traffic/grammar-quiz"),
            (("traffic/grammar-quiz",), self.repo, "traffic/grammar-quiz"), ((), folder, "traffic/grammar-quiz"),
            (("codex/other",), self.repo, "codex/other"), ((), other, "codex/other"),
        ):
            self.assertEqual(self.link(*args, folder=where)["branch"], branch)
        self.assertEqual(self.chats(), {"traffic/grammar-quiz": [("codex", ONE)], "codex/other": [("codex", ONE)]})

    def test_relinking_moves_to_the_end_without_duplicates(self) -> None:
        self.task()
        for env in (CODEX, CLAUDE, CODEX):
            self.link("Quiz", env=env)
        self.assertEqual(self.chats(), {"traffic/quiz": [("claude", TWO), ("codex", ONE)]})

    def test_plain_words(self) -> None:
        self.task()
        done = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.repo), "link", "Quiz"], env={**os.environ, **CODEX},
                              capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout, 'Linked this Codex chat to "Quiz". Its name will show on the map.\n')
        self.assertNotIn(ONE, done.stdout + done.stderr)

    def test_refusals(self) -> None:
        self.task("Quiz")
        self.cli(self.repo, "start", "Quiz", "--parallel")
        self.git(self.repo, "branch", "no-folder")
        detached = self.base / "detached"
        self.git(self.repo, "worktree", "add", "--detach", str(detached))
        for args, where, env, said in (
            (("main",), None, CODEX, "main branch"), ((), self.repo, CODEX, "main branch"), (("QUIZ",), None, CODEX, "More than one"),
            (("nope",), None, CODEX, "could not find"), (("no-folder",), None, CODEX, "no folder"), ((), detached, CODEX, "not on a branch"),
            (("quiz",), None, {}, "could not tell"), (("quiz",), None, {"CODEX_THREAD_ID": "<b>"}, "could not tell"),
            (("--", "--all"), None, CODEX, "could not find"),
        ):
            with self.subTest(args=args, env=env):
                self.assertIn(said, self.link(*args, folder=where, env=env, success=False)["error"])
        self.assertEqual(self.chats(), {})
        self.link("quiz")
        self.assertEqual(self.chats(), {"traffic/quiz": [("codex", ONE)]})

    def test_a_name_that_means_a_task_and_another_branch_is_refused(self) -> None:
        self.task("Quiz")
        self.git(self.repo, "worktree", "add", "-b", "Quiz", str(self.base / "q"))
        self.assertIn("More than one", self.link("Quiz", success=False)["error"])

    def test_map_shows_the_linked_name_and_the_live_stamp_changes(self) -> None:
        self.task()
        self.link("Quiz")
        codex = Path(hermetic.HOME) / ".codex"
        codex.mkdir(exist_ok=True)
        index = codex / "session_index.jsonl"
        self.addCleanup(index.unlink)
        index.write_text(json.dumps({"id": ONE, "thread_name": "Fix <img src=x onerror=1> dates"}))
        self.assertIn("Fix &lt;img src=x onerror=1&gt; dates", (tc.write_dashboard(self.repo, self.repo / ".git", 10)).read_text())
        first = dashboard.saved_stamp(self.repo / ".git/traffic-control-dashboard.html")
        tc.write_dashboard(self.repo, self.repo / ".git", 10)
        self.assertEqual(dashboard.saved_stamp(self.repo / ".git/traffic-control-dashboard.html"), first)
        index.write_text(json.dumps({"id": ONE, "thread_name": "Renamed"}))
        page = tc.write_dashboard(self.repo, self.repo / ".git", 10)
        self.assertNotEqual(dashboard.saved_stamp(page), first)
        self.assertNotIn(ONE, page.read_text())

    def test_branches_without_a_folder_are_not_looked_up(self) -> None:
        self.task()
        self.link("Quiz")
        data = json.loads(self.registry.read_text())
        self.registry.write_text(json.dumps({**data, "chats": {**data["chats"], "gone": [{"app": "codex", "id": TWO}]}}))
        with mock.patch.object(chat_names, "lookup", return_value={}) as lookup:
            tc.write_dashboard(self.repo, self.repo / ".git")
        self.assertEqual(set(lookup.call_args.args[0]), {("codex", ONE)})


def chat(title: str = "Fix checkout dates", app: str = "codex", archived: bool | None = False) -> dict:
    return {"app": app, "title": title, "archived": archived}


def column(*chats: dict) -> str:
    """The words in the name column."""
    html = map_diagram.diagram(project(plane("a", chats=list(chats))))
    return " | ".join(unescape(t) for t in re.findall(r">([^<>]+)<", html.split('class="talk')[1].split('class="counts"')[0]))


class ShowTests(unittest.TestCase):
    def test_name_column(self) -> None:
        for chats, expected in (
            ((), "Chat not linked"),
            ((chat(),), "Fix checkout dates | Codex"), ((chat(app="claude", archived=None),), "Fix checkout dates | Claude"),
            ((chat(archived=True),), "Fix checkout dates | Codex · archived"),
            ((chat("Old"), chat()), "Fix checkout dates | Codex · 1 more chat"),
            ((chat("Old"), chat("Older"), chat()), "Fix checkout dates | Codex · 2 more chats"),
            ((chat(), chat("New", archived=True)), "Fix checkout dates | Codex · 1 more chat"),
            ((chat("Old", archived=True), chat("New", archived=True)), "New | Codex · archived · 1 more chat"),
            ((chat(""),), "Codex chat (name not found)"), ((chat("", "claude"),), "Claude chat (name not found)"),
            ((chat("Old"), chat("")), "Codex chat (name not found) | 1 more chat"),
            ((chat("", archived=True),), "Codex chat (name not found) | archived"),
        ):
            with self.subTest(chats=chats):
                self.assertEqual(column(*chats), expected)

    def test_order_and_tooltip(self) -> None:
        title = "Long <b>\"title\"</b> " * 6
        html = map_diagram.diagram(project(plane("a", chats=[chat(title)])))
        self.assertLess(html.index("<b>a</b>"), html.index('class="talk'))
        self.assertLess(html.index('class="talk'), html.index('class="counts"'))
        self.assertIn(f'title="{dashboard.escape(title)}"', html)
        self.assertNotIn("Long <b>", html)

    def where(self, *chats: dict, **extra) -> list[str]:
        data = project(plane("a", chats=list(chats), **extra))
        return re.findall(r'<span class="where"[^>]*>(.*?)</span>', dashboard.page(data))

    def test_copy_boxes_name_the_chat_on_the_map_and_in_the_list(self) -> None:
        for extra in ({}, {"unsaved": 2}, {"already_in_main": True}):
            self.assertEqual(self.where(chat("A & <b>"), **extra), ["Paste into chat: <b>A &amp; &lt;b&gt;</b>"] * 2)
            for chats in ((), (chat(archived=True),), (chat(""),)):
                self.assertEqual(self.where(*chats, **extra), ["Paste into that branch's chat"] * 2)

    def test_copy_groups_keep_their_words_in_the_list(self) -> None:
        rows = [plane(n, ahead=0, unsaved=2, chats=[chat(f"Chat {n}")], copies=[{"name": o, "folder": f"/w/{o}", "same": 2}]) for n, o in ("ab", "ba")]
        html = dashboard.page(project(*rows))
        self.assertIn("Paste into any one of these chats", html)
        self.assertEqual(html.count("Paste into chat: <b>Chat a</b>"), 1)
        self.assertNotIn("Paste into chat: <b>Chat b</b>", html)

    def test_terminal_boxes_are_unchanged(self) -> None:
        self.assertEqual(self.where(chat(), ahead=0, safe=True), ["Terminal"])

    def test_rows_make_room(self) -> None:
        height = lambda *chats: map_diagram.name_height(plane("a", chats=list(chats)))  # noqa: E731
        self.assertGreater(height(), map_diagram.units(19 + 3 + 18))
        self.assertGreater(height(chat()), height())
        self.assertGreater(height(chat("long title " * 8)), height(chat()))
        self.assertEqual(height(chat("long title " * 8)), height(chat("移动端仓库" * 24)))

    def test_stamp_follows_names_and_archiving(self) -> None:
        stamps = {dashboard.stamp(project(plane("a", chats=c), refresh=10)) for c in ([], [chat()], [chat("B")], [chat(archived=True)], [chat(), chat()])}
        self.assertEqual(len(stamps), 5)

    def test_page_has_the_command(self) -> None:
        html = dashboard.page(project(plane("a")), datetime(2026, 1, 1))
        self.assertIn('link &quot;Name&quot;', html)

    def test_primary(self) -> None:
        self.assertEqual(map_chats.paste_title(plane("a")), "")
        self.assertEqual(map_steps.build_steps(project(plane("a", chats=[chat()])))[0].box.chat, "Fix checkout dates")


if __name__ == "__main__":
    unittest.main()

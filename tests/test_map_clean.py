"""Tests for the Clean up card, the branches without a folder, and the rows they replace."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import re
import sys
import unittest
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dashboard  # noqa: E402
import map_clean  # noqa: E402
import map_diagram  # noqa: E402
from test_map_layout import circles, plane, project  # noqa: E402

HIDDEN = "Its name has hidden characters"


def item(branch: str, **extra) -> dict:
    return {"name": branch, "branch": branch, "folder": f"/w/{branch}", "chats": [], "reason": "", **extra}


def chat(title: str = "Release sync", app: str = "codex", archived: bool = False) -> dict:
    return {"app": app, "title": title, "archived": archived}


def cleaning(ready=(), held=(), planes=(), check=(), **extra) -> dict:
    return project(*planes, clean={"ready": list(ready), "held": list(held), "check": list(check)}, **extra)


def copied(branch: str, **extra) -> dict:
    return item(branch, **{"sha": "abc1234", "ahead": 3, **extra})


def values(html: str) -> list[str]:
    return [unescape(v) for v in re.findall(r'<input type="checkbox" hidden autocomplete="off" value="([^"]*)"', html)]


def plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


class MapTests(unittest.TestCase):
    def test_listed_safe_branches_leave_the_diagram(self) -> None:
        planes = [plane("a"), plane("z", ahead=0, safe=True), plane("y", ahead=0, safe=True), plane("x", ahead=0, safe=True)]
        html = map_diagram.diagram(cleaning([item("z")], [item("y", reason="r")], planes))
        names = re.findall(r'<div class="name".*?<b>([^<]+)</b>', html)
        self.assertEqual(names, ["a", "x"])
        self.assertEqual([label for _, label in circles(html)], ["1", "–"])

    def test_a_branch_that_is_not_safe_keeps_its_row(self) -> None:
        html = map_diagram.diagram(cleaning([item("a")], planes=[plane("a")]))
        self.assertIn("<b>a</b>", html)

    def test_no_data_yet_keeps_every_row(self) -> None:
        for data in (project(plane("z", safe=True)), project(plane("z", safe=True), clean=None, loose=None), project(plane("z", safe=True), clean={})):
            html = dashboard.page(data)
            self.assertIn("<b>z</b>", html)
            for gone in ('id="clean"', 'id="nofolder"', 'class="link"'):
                self.assertNotIn(gone, html)

    def test_line_under_the_diagram(self) -> None:
        html = dashboard.page(cleaning([item("z"), item("y")], [item("x")]))
        self.assertIn('<p class="link">🧹 3 finished branches are in <a href="#clean">Clean up</a> below.</p></div>', html)
        self.assertIn('🧹 1 finished branch is in <a href="#clean">', dashboard.page(cleaning(held=[item("x")])))

    def test_all_finished_still_draws(self) -> None:
        html = dashboard.page(cleaning([item("z")], planes=[plane("z", ahead=0, safe=True)]))
        self.assertIn('viewBox="0 0 960 190"', html)
        self.assertEqual(circles(html), [])
        self.assertNotIn("No tasks in separate folders", html)

    def test_nothing_waiting_stays_true(self) -> None:
        self.assertEqual(dashboard.next_step(project()), "Nothing waiting. Start something new")
        self.assertEqual(dashboard.next_step(cleaning([item("z")])), "Nothing waiting in your folders. Clean up finished branches below, or start something new")
        self.assertEqual(dashboard.next_step(cleaning(held=[item("z")])), "Nothing waiting in your folders. Start something new")
        self.assertEqual(dashboard.next_step(project(loose=[{"branch": "b", "ahead": 1, "behind": 0}])), "Nothing waiting in your folders. Start something new")
        self.assertIn('id="steps">No steps right now.<', dashboard.page(cleaning([item("z")])))
        self.assertIn('id="steps">Nothing to do right now.<', dashboard.page(project()))

    def test_old_delete_steps_are_gone(self) -> None:
        html = dashboard.page(cleaning([item("z")], planes=[plane("z", safe=True), plane("y", safe=True)]))
        for gone in ("worktree remove", "Optional: delete", "How to delete", 'class="how"', "'.how'", ".how{"):
            self.assertNotIn(gone, html)

    def test_folders_are_still_listed_below(self) -> None:
        html = dashboard.page(cleaning([item("z")], planes=[plane("z", safe=True)]))
        self.assertIn("<code>/w/z</code>", html.split('id="folders"')[1])


class RowTests(unittest.TestCase):
    def test_no_folder_name_but_the_path_on_hover(self) -> None:
        html = map_diagram.diagram(project(plane("a", folder="/Users/you/secret-folder")))
        self.assertEqual(html.count("secret-folder"), 1)
        self.assertIn('title="a: /Users/you/secret-folder"', html)

    def test_folder_with_no_branch(self) -> None:
        bare = plane("a", branch="(no branch)")
        self.assertIn("Folder with no branch", map_diagram.diagram(project(bare)))
        self.assertNotIn("Folder with no branch", map_diagram.diagram(project(plane("a"))))
        self.assertGreaterEqual(map_diagram.name_height(bare) - map_diagram.name_height(plane("a")), 20)


class CardTests(unittest.TestCase):
    def test_no_items_no_card(self) -> None:
        for data in (project(), cleaning()):
            self.assertEqual(map_clean.card(data), "")
            self.assertNotIn("sessionStorage.setItem(store", dashboard.page(data))

    def test_every_item_has_a_label_and_nothing_is_ticked(self) -> None:
        html = map_clean.card(cleaning([item("b/one", name="One", chats=[chat()]), item("b/two", folder=None)]))
        self.assertEqual(values(html), ["b/one", "b/two"])
        self.assertEqual(html.count("<label"), 3)
        self.assertNotIn("checked", html)
        self.assertEqual(
            [plain(label) for label in re.findall(r'<label class="ck".*?</label>', html)],
            ["One Folder and branch Release sync", "b/two Branch only, no folder Chat not linked"],
        )
        self.assertIn('role="group" aria-labelledby="clean-title"', html)
        self.assertIn('title="b/one"', html)
        self.assertIn("Release sync (Codex)", html)

    def test_without_scripts_nothing_useless_shows(self) -> None:
        html = map_clean.card(cleaning([item("a")]))
        self.assertEqual(len(re.findall(r"<input[^>]*>", html)), len(re.findall(r"<input[^>]* hidden[^>]*>", html)))
        self.assertIn('<label class="all" hidden>', html)
        self.assertIn('<div id="pick" hidden>', html)

    def test_copy_box(self) -> None:
        html = map_clean.card(cleaning([item("a")]))
        self.assertIn('<span class="where">Paste into any chat in this project</span>', html)
        self.assertIn("The chat checks each branch again and asks before deleting.", html)
        self.assertIn("<pre></pre>", html)

    def test_lead(self) -> None:
        lead = lambda data: re.search(r'<p class="lead">([^<]*)<', map_clean.card(data))[1]  # noqa: E731
        self.assertEqual(lead(cleaning([item("a")])), "1 finished branch looks ready to delete. Nothing in it is missing from main on GitHub.")
        self.assertEqual(lead(cleaning([item("a"), item("b")], target="t<")), "2 finished branches look ready to delete. Nothing in them is missing from t&lt; on GitHub.")
        self.assertEqual(lead(cleaning(held=[item("a")])), "Nothing is ready to delete yet.")

    def test_held(self) -> None:
        html = map_clean.card(cleaning(held=[item("a", reason="Its chat “<M>” is open"), item("b")]))
        self.assertIn('<details class="keep" id="keep"><summary>2 finished, but not ready to delete</summary>', html)
        self.assertIn("<li><b>a</b>. Its chat “&lt;M&gt;” is open</li><li><b>b</b></li>", html)
        self.assertNotIn("<input", html)
        self.assertNotIn('id="keep"', map_clean.card(cleaning([item("a")])))

    def test_hidden_characters_are_never_offered(self) -> None:
        for bad in ("a‮b", "a​b", "a⁦b", "a\tb", "a\nb", "a\x7fb", "a b", "aㅤb", "aᅟb", "a⠀b", "a️b",
                    "a͏b", "a\U000e0100b", "a\U000e0041b", "a�b", "a\udc80b", "a­b", "", "a b"):
            with self.subTest(ascii(bad)):
                data = cleaning([item("fine"), item(bad, name="Shown")])
                html = map_clean.card(data)
                self.assertEqual(values(html), ["fine"])
                self.assertIn(f"<b>Shown</b>. {HIDDEN}", html)
                self.assertNotIn(bad or "\x00", html.replace("\n", " ") if bad.isascii() else html)
                self.assertIn("2 finished branches", map_clean.link(data))
                dashboard.page({**data, "refresh": 2})  # The stamp copes too.
        for good in ("codex/a-b_c.d", "é/漢字", "שלום", "a;$(x)'\"&<b>", "日本"):
            self.assertEqual(values(map_clean.card(cleaning([item(good)]))), [good])

    def test_hidden_characters_in_a_safe_plane_hide_its_row_once(self) -> None:
        bad = "a​b"
        data = cleaning([item(bad)], planes=[plane("ab", branch=bad, ahead=0, safe=True)])
        self.assertNotIn('class="name"', map_diagram.diagram(data))

    def test_one_branch_is_listed_once_and_held_wins(self) -> None:
        html = map_clean.card(cleaning([item("a"), item("a"), item("b")], [item("b", reason="r")]))
        self.assertEqual(values(html), ["a"])
        self.assertIn("1 finished, but not ready", html)

    def test_hostile_names(self) -> None:
        bad = '"><script>x</script>\'&'
        html = dashboard.page({**cleaning([item(bad, chats=[chat(bad)])], [item(bad + "2", reason=bad)]), "loose": [{"branch": bad, "ahead": 1, "behind": 1, "chats": [chat(bad)]}], "refresh": 2})
        self.assertNotIn("<script>x", html)
        self.assertNotIn('""><', html)
        self.assertEqual(values(html), [bad])

    def test_missing_fields(self) -> None:
        html = dashboard.page({**project(), "clean": {"ready": [{"branch": "a"}], "held": [{"name": "b"}]}, "loose": [{"branch": "c"}]})
        self.assertIn("Branch only, no folder", html)
        self.assertIn("<b>b</b>", html)
        self.assertIn("Could not count its commits", html)

    def test_scripts_use_text_only_and_come_before_live_updates(self) -> None:
        html = dashboard.page(cleaning([item("a")], refresh=2))
        for risky in ("innerHTML", "insertAdjacentHTML", "outerHTML"):
            self.assertNotIn(risky, html)
        self.assertLess(html.index("tcClean ="), html.index("window.tcUpdate ="))
        self.assertIn("Use Traffic Control to delete this finished branch. Check it again and ask me first:", html)
        self.assertIn("Use Traffic Control to delete these finished branches. Check each again and ask me first:", html)

    def test_stamp(self) -> None:
        loose = {"branch": "l", "ahead": 1, "behind": 2, "chats": []}
        base = {**cleaning([item("a")], [item("b", reason="r")], refresh=2), "loose": [loose]}
        ready = lambda **extra: {**base, "clean": {**base["clean"], "ready": [item("a", **extra)]}}  # noqa: E731
        changes = [
            ready(name="N"), {**base, "clean": {**base["clean"], "ready": [item("c", name="a", folder="/w/a")]}}, ready(folder=None), ready(folder="/x"), ready(chats=[chat()]), ready(chats=[chat(app="claude")]),
            {**base, "clean": {"ready": [], "held": base["clean"]["held"]}}, {**base, "clean": {**base["clean"], "held": [item("b", reason="s")]}},
            *({**base, "loose": rows} for rows in ([], [{**loose, "ahead": 2}], [{**loose, "behind": None}], [{**loose, "chats": [chat()]}])),
        ]
        marks = [dashboard.stamp(data) for data in (base, *changes)]
        self.assertEqual(len(set(marks)), len(marks))


class CheckTests(unittest.TestCase):
    SKILL = Path(map_clean.__file__).resolve().parents[1].name

    def test_group_has_both_steps_and_the_command(self) -> None:
        html = map_clean.card(cleaning(check=[copied("b/<x>", name="Old <task>", chats=[chat("Its chat")])]))
        group = html.split('id="check"')[1]
        self.assertIn("Already in main as separate copies \u2014 check first", html)
        self.assertIn('<b title="b/&lt;x&gt;">Old &lt;task&gt;</b>', group)
        self.assertNotIn("<x>", html)
        self.assertNotIn("<task>", html)
        self.assertIn("Its chat", group)
        self.assertIn("3 commits of its own", group)
        self.assertIn("Compare this branch with main, read-only, and confirm nothing is left to add. Do not change anything.", group)
        self.assertIn('Paste into chat: <b>Its chat</b>', group)
        self.assertIn(f"/{self.SKILL} clean -- b/&lt;x&gt;", group)
        self.assertIn("Paste into a chat in the main project folder", group)
        self.assertIn("forced delete", plain(group))
        self.assertIn("can be restored", plain(group))
        self.assertEqual(values(html), [])

    def test_order_ready_check_held(self) -> None:
        html = map_clean.card(cleaning([item("r")], [item("h", reason="x")], check=[copied("c")]))
        self.assertLess(html.index('class="grid"'), html.index('id="check"'))
        self.assertLess(html.index('id="check"'), html.index('id="keep"'))

    def test_one_commit_and_no_chat(self) -> None:
        html = map_clean.card(cleaning(check=[copied("c", ahead=1, folder=None)]))
        self.assertIn("1 commit of its own", html)
        self.assertIn("Chat not linked", html)
        self.assertIn("Paste into that branch's chat", html)

    def test_hidden_characters_go_to_held(self) -> None:
        bad = "a\u200bb"
        data = cleaning(check=[copied(bad, name="Shown"), copied("fine")])
        html = map_clean.card(data)
        self.assertIn(f"<b>Shown</b>. {HIDDEN}", html)
        self.assertNotIn(bad, html)
        self.assertIn("clean -- fine", html)
        self.assertEqual(len(map_clean.three(data)[2]), 1)

    def test_held_wins_over_check_and_check_over_ready(self) -> None:
        data = cleaning([item("a"), item("b")], [item("b", reason="r")], check=[copied("a"), copied("b"), copied("a")])
        ready, held, check = map_clean.three(data)
        self.assertEqual([e["branch"] for e in ready], [])
        self.assertEqual([e["branch"] for e in held], ["b"])
        self.assertEqual([e["branch"] for e in check], ["a"])
        html = map_clean.card(data)
        self.assertNotIn("clean -- b", html)
        self.assertEqual(html.count("clean -- a"), 1)

    def test_groups_stays_two_lists(self) -> None:
        ready, held = map_clean.groups(cleaning([item("r")], check=[copied("c")]))
        self.assertEqual([e["branch"] for e in ready], ["r"])
        self.assertEqual(held, [])

    def test_link_counts_check(self) -> None:
        self.assertIn("3 finished branches are", map_clean.link(cleaning([item("r")], [item("h")], check=[copied("c")])))
        self.assertIn("1 finished branch is", map_clean.link(cleaning(check=[copied("c")])))

    def test_listed_rows_leave_the_map(self) -> None:
        planes = [plane("a"), plane("c", already_in_main=True), plane("d", already_in_main=True)]
        kept = [p["name"] for p in map_clean.on_map(cleaning(check=[copied("c")], planes=planes))]
        self.assertEqual(kept, ["a", "d"])
        html = map_diagram.diagram(cleaning(check=[copied("c")], planes=planes))
        self.assertEqual(re.findall(r'<div class="name".*?<b>([^<]+)</b>', html), ["a", "d"])

    def test_card_shows_for_check_alone(self) -> None:
        self.assertIn('id="clean"', map_clean.card(cleaning(check=[copied("c")])))
        self.assertEqual(map_clean.card(cleaning()), "")
        self.assertEqual(map_clean.card(project(clean={"ready": [], "held": [], "check": []})), "")
        self.assertNotIn('id="check"', map_clean.card(cleaning([item("a")])))

    def test_lead_with_only_check(self) -> None:
        html = map_clean.card(cleaning(check=[copied("c")]))
        self.assertIn('<p class="lead">Nothing is ready to delete yet.</p>', html)

    def test_page_has_no_script_for_ticks_with_only_check(self) -> None:
        html = dashboard.page(cleaning(check=[copied("c")], refresh=2))
        self.assertIn('id="check"', html)
        self.assertNotIn("sessionStorage.setItem(store", html)


class LooseTests(unittest.TestCase):
    def test_list(self) -> None:
        rows = [{"branch": "a<", "ahead": 1, "behind": 13, "chats": [chat("T")]}, {"branch": "b", "ahead": None, "behind": None, "chats": []}]
        html = map_clean.loose(project(loose=rows))
        self.assertTrue(html.startswith('<details id="nofolder"><summary>2 branches without a folder</summary>'))
        self.assertIn("Saved branches that aren’t open in any folder on your Mac.", html)
        self.assertEqual([plain(li) for li in re.findall("<li>.*?</li>", html)], ["a< T 1 new · missing 13 from main", "b Could not count its commits"])
        self.assertIn(">1 branch without a folder<", map_clean.loose(project(loose=rows[:1])))
        self.assertEqual(map_clean.loose(project(loose=[])), "")

    def test_order_on_the_page(self) -> None:
        html = dashboard.page({**cleaning([item("a")]), "loose": [{"branch": "b", "ahead": 1, "behind": 0, "chats": []}]})
        places = [html.index(part) for part in ('class="map"', 'id="clean"', 'id="nofolder"', 'id="steps"', 'id="commands"')]
        self.assertEqual(places, sorted(places))


if __name__ == "__main__":
    unittest.main()

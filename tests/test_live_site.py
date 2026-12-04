"""Tests for the live-site check. GitHub and the website are faked; Git is real."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from datetime import datetime
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.response import addinfourl

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "traffic-control" / "scripts" / "live_site.py"
SPEC = importlib.util.spec_from_file_location("live_site", SCRIPT)
live_site = importlib.util.module_from_spec(SPEC)
sys.modules["live_site"] = live_site
SPEC.loader.exec_module(live_site)

REAL_RUN = subprocess.run
WORKFLOW = "on: push\njobs:\n  d:\n    steps:\n      - with:\n          command: pages deploy dist\n"
KEYS = {"state", "sha", "subject", "pending", "pending_waiting", "failed", "behind", "ahead",
        "url", "reason", "checked"}
E = "\x1b"


def page(name: str) -> str:
    return (f'<script type="module" src="/assets/index-{name}.js"></script>'
            f'<link rel="stylesheet" href="/assets/index-{name}.css">')


def build_log(name: str) -> str:
    return "\ufeff" + "".join(
        f"2026-12-03T07:57:35.9Z {E}[2mdist/{E}[22m{E}[2massets/{E}[22m{E}[35mindex-{name}.{kind}  {E}[39m 9 kB\n"
        for kind in ("js", "css"))


def deploy_log(url: str = "https://abcd1234.shop.pages.dev") -> str:
    return f"2026-12-03T07:58:18.0Z {E}[32mDeployment complete!{E}[0m Take a peek over at {url}\n"


def unsure_log(url: str = "https://abcd1234.shop.pages.dev") -> str:
    """Wrangler's words when Cloudflare is slow to confirm: the address comes two lines later."""
    return ("2026-12-04T00:54:22.0568993Z \u2728 Deployment complete! However, we couldn't ascertain the final status of your deployment.\n"
            "2026-12-04T00:54:22.0569831Z \n"
            f"2026-12-04T00:54:22.0570437Z \u26a1\ufe0f Visit your deployment at {url}\n"
            "2026-12-04T00:54:22.0572212Z \u26a1\ufe0f Check the deployment details on the Cloudflare dashboard: "
            "https://dash.cloudflare.com/***/pages/view/shop/abcd1234-f185\n")


class FakeGitHub:
    """Runs newest first; run n has build job n1 and deploy job n2, deployment n5."""

    def __init__(self) -> None:
        self.runs, self.deployments, self.statuses, self.logs, self.jobs = [], [], {}, {}, {}
        self.calls, self.error = [], None

    def add(self, number: int, sha: str, name: str, *, status: str = "completed", conclusion: str = "success",
            states: tuple = ("success", "in_progress"), log: str | None = None) -> None:
        done = status == "completed"
        self.runs.append({"id": number, "status": status, "conclusion": conclusion if done else None,
                          "head_sha": sha, "run_attempt": 1, "event": "push"})
        build, deploy, dep = number * 10 + 1, number * 10 + 2, number * 10 + 5
        self.jobs[number] = [
            {"id": build, "run_attempt": 1, "status": "completed", "conclusion": "success"},
            {"id": deploy, "run_attempt": 1, "status": "completed" if done else "in_progress",
             "conclusion": conclusion if done else None}]
        self.logs[build], self.logs[deploy] = build_log(name), deploy_log() if log is None else log
        if states:
            self.deployments.append({"id": dep, "sha": sha})
            link = f"https://github.com/acme/shop/actions/runs/{number}/job/{deploy}"
            self.statuses[dep] = [{"state": state, "log_url": link} for state in states]

    def answer(self, path: str) -> str | None:
        parts = path.split("?")[0].split("/")
        if parts[3:5] == ["actions", "workflows"]:
            return json.dumps({"workflow_runs": self.runs})
        if parts[-1] == "deployments":
            return json.dumps(self.deployments)
        if parts[-1] == "statuses":
            return json.dumps(self.statuses[int(parts[4])])
        if parts[-1] == "jobs":
            return json.dumps({"jobs": self.jobs[int(parts[5])]})
        return self.logs.get(int(parts[5]))

    def run(self, args, **options):
        if args[0] != "gh":
            return REAL_RUN(args, **options)
        if self.error:
            raise self.error
        assert args[:2] == ["gh", "api"] and args[2:4] == ["--method", "GET"] and not options.get("shell")
        assert options["timeout"] == 10 and options["env"]["GH_PROMPT_DISABLED"] == "1"
        self.calls.append(args[-1])
        text = self.answer(args[-1])
        if text is None:
            return subprocess.CompletedProcess(args, 1, "", "gh: Gone (HTTP 410)")
        return subprocess.CompletedProcess(args, 0, text, "")


class FakeSite(urllib.request.HTTPSHandler):
    def __init__(self, html: str, code: int = 200, location: str = "") -> None:
        super().__init__()
        self.html, self.code, self.location, self.requests = html, code, location, []

    def https_open(self, request):
        self.requests.append(request)
        headers = Message()
        if self.location:
            headers["Location"] = self.location
        response = addinfourl(io.BytesIO(self.html.encode()), headers, request.full_url, self.code)
        response.msg = "faked"
        return response


class LiveSiteTests(unittest.TestCase):
    def setUp(self) -> None:
        live_site.clear_cache()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", "https://github.com/acme/shop.git")
        flow = self.root / ".github/workflows/ship.yml"
        flow.parent.mkdir(parents=True)
        flow.write_text(WORKFLOW)
        self.old, self.new = self.commit("Old change"), self.commit("New change")
        self.publish(self.new)
        self.github = FakeGitHub()

    def git(self, *args: str) -> str:
        return REAL_RUN(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-C", str(self.root), *args],
                        capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, subject: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def publish(self, sha: str) -> None:
        self.git("update-ref", "refs/remotes/origin/main", sha)

    def check(self, html: str = page("new"), **site):
        self.site = FakeSite(html, **site)
        opener = urllib.request.build_opener(live_site._NoRedirect, self.site)
        with patch.object(live_site.subprocess, "run", self.github.run), patch.object(live_site, "OPENER", opener):
            result = live_site.check(self.root, "main")
        if result is not None:
            self.assertEqual(set(result), KEYS)
            self.assertIsInstance(result["checked"], datetime)
        return result

    def two_deploys(self) -> None:
        self.github.add(2, self.new, "new")
        self.github.add(1, self.old, "old", states=("inactive", "success", "in_progress"))

    def assert_unverified(self, result, words: str) -> None:
        self.assertEqual((result["state"], result["sha"]), ("unverified", None))
        self.assertIn(words, result["reason"])

    def test_live_with_ansi_logs(self) -> None:
        self.two_deploys()
        self.publish(self.old)
        result = self.check()
        self.assertEqual((result["state"], result["sha"], result["reason"]), ("live", self.new, ""))
        self.assertEqual((result["subject"], result["url"]), ("New change", "shop.pages.dev"))
        self.assertEqual((result["behind"], result["ahead"], result["failed"]), (0, 1, False))
        request = self.site.requests[0]
        self.assertEqual(request.full_url, "https://shop.pages.dev/")
        self.assertEqual(request.get_header("Cache-control"), "no-cache")

    def test_repeat_check_only_lists_runs_and_deployments(self) -> None:
        self.two_deploys()
        self.check()
        self.github.calls.clear()
        self.assertEqual(self.check()["state"], "live")
        self.assertEqual(len(self.github.calls), 2)

    def test_rollback_is_unverified(self) -> None:
        self.two_deploys()
        self.assert_unverified(self.check(page("old")), "does not match the last deploy")

    def test_every_asset_must_match_and_both_kinds_exist(self) -> None:
        self.two_deploys()
        for html in (page("new") + '<script src="/assets/extra-1.js"></script>',
                     '<script src="/assets/index-new.js"></script>', "<p>hello</p>"):
            self.assert_unverified(self.check(html), "does not match")

    def test_identical_builds_are_ambiguous(self) -> None:
        self.github.add(2, self.new, "new")
        self.github.add(1, self.old, "new", states=("inactive", "success"))
        self.assert_unverified(self.check(), "identical files")

    def test_same_commit_deployed_twice_is_live(self) -> None:
        self.github.add(2, self.new, "new")
        self.github.add(1, self.new, "new")
        self.assertEqual(self.check()["state"], "live")

    def test_deploying_with_verified_live(self) -> None:
        self.github.add(3, "c" * 40, "next", status="in_progress", states=("in_progress",))
        self.two_deploys()
        result = self.check()
        self.assertEqual((result["state"], result["sha"], result["pending"]), ("deploying", self.new, "c" * 40))
        self.assertFalse(result["pending_waiting"])

    def test_deploying_identical_files_hides_sha(self) -> None:
        self.github.add(3, "c" * 40, "new", status="in_progress", states=("in_progress",))
        self.two_deploys()
        result = self.check()
        self.assertEqual((result["state"], result["sha"]), ("deploying", None))

    def test_deploying_without_verified_live(self) -> None:
        self.github.add(3, "c" * 40, "next", status="queued", states=())
        self.two_deploys()
        result = self.check(page("other"))
        self.assertEqual((result["state"], result["sha"], result["pending"]), ("deploying", None, "c" * 40))
        self.assertIsNone(result["behind"])

    def test_waiting_run(self) -> None:
        for status in ("waiting", "pending"):
            with self.subTest(status):
                self.github = FakeGitHub()
                self.github.add(3, "c" * 40, "next", status=status, states=("waiting",))
                self.two_deploys()
                result = self.check()
                self.assertEqual((result["sha"], result["pending_waiting"]), (self.new, True))

    def test_failed_newest_keeps_earlier_live(self) -> None:
        self.github.add(3, "c" * 40, "next", conclusion="failure", states=("failure", "in_progress"), log="boom\n")
        self.two_deploys()
        result = self.check()
        self.assertEqual((result["state"], result["sha"], result["failed"]), ("live", self.new, True))

    def test_failed_run_that_uploaded_identical_files_is_ambiguous(self) -> None:
        self.github.add(3, "c" * 40, "new", conclusion="failure", states=("failure", "in_progress"))
        self.two_deploys()
        self.assert_unverified(self.check(), "identical files")

    def test_failed_run_with_unclear_publish_is_not_ruled_out(self) -> None:
        for log, words in ((deploy_log("https://www.example.com"), "site address"),
                           (deploy_log() + deploy_log("https://abcd1234.other.pages.dev"), "site address"),
                           ("", "no longer has the deploy log")):
            with self.subTest(log):
                live_site.clear_cache()
                self.github = FakeGitHub()
                self.github.add(3, "c" * 40, "new", conclusion="failure", states=("failure", "in_progress"), log=log)
                self.two_deploys()
                self.assert_unverified(self.check(), words)

    def test_unsure_wrangler_log_still_gives_the_address(self) -> None:
        for newest in (True, False):
            with self.subTest(newest=newest):
                live_site.clear_cache()
                self.github = FakeGitHub()
                self.github.add(2, self.new, "new", log=unsure_log() if newest else None)
                self.github.add(1, self.old, "old", states=("inactive", "success", "in_progress"), log=None if newest else unsure_log())
                result = self.check()
                self.assertEqual((result["state"], result["sha"], result["url"]), ("live", self.new, "shop.pages.dev"))

    def test_unsure_wrangler_log_with_a_bad_or_second_address(self) -> None:
        echoed = "2026-12-04T00:54:20.0Z Visit your deployment at https://abcd1234.shop.pages.dev\n"
        # None of these gives an address, so the site is never asked.
        cases = [(unsure_log("https://abcd1234.shop.pages.dev.evil.com"), False), (unsure_log("https://www.example.com"), False),
                 (unsure_log("https://abcd1234.shop.pages.dev and more"), False), (unsure_log().replace("Visit", "Not visit"), False),
                 # The address only counts right after Wrangler's own words, not wherever the phrase appears.
                 (echoed + "2026-12-04T00:54:22.0Z Deployment complete! However, we couldn't ascertain the final status.\n", False),
                 (deploy_log() + unsure_log("https://abcd1234.other.pages.dev"), False)]
        for log, _ in cases:
            with self.subTest(log):
                live_site.clear_cache()
                self.github = FakeGitHub()
                self.github.add(2, self.new, "new", log=log)
                self.assert_unverified(self.check(), "site address")
                self.assertEqual(self.site.requests, [])

    def test_unsure_wrangler_log_crlf(self) -> None:
        self.github.add(2, self.new, "new", log=unsure_log().replace("\n", "\r\n"))
        self.assertEqual(self.check()["state"], "live")

    def test_failed_run_with_unsure_log_is_not_ruled_out(self) -> None:
        for name, words in (("new", "identical files"), ("", "cannot be ruled out")):
            with self.subTest(name):
                live_site.clear_cache()
                self.github = FakeGitHub()
                self.github.add(3, "c" * 40, name or "x", conclusion="failure", states=("failure", "in_progress"), log=unsure_log())
                if not name:
                    self.github.logs[31] = "2026-12-04T00:53:00.0Z nothing built\n"
                self.two_deploys()
                self.assert_unverified(self.check(), words)

    def test_expired_logs(self) -> None:
        for job in (21, 22, 11):
            with self.subTest(job):
                live_site.clear_cache()
                self.github = FakeGitHub()
                self.two_deploys()
                del self.github.logs[job]
                self.assert_unverified(self.check(), "no longer has the deploy log")

    def test_failures_are_not_cached(self) -> None:
        self.two_deploys()
        saved = self.github.logs.pop(21)
        self.check()
        self.github.logs[21] = saved
        self.assertEqual(self.check()["state"], "live")

    def test_gh_missing_or_offline(self) -> None:
        for error in (FileNotFoundError("gh"), subprocess.TimeoutExpired("gh", 10)):
            self.github.error = error
            self.assert_unverified(self.check(), "could not reach GitHub or the site")

    def test_odd_answers_never_raise(self) -> None:
        self.two_deploys()
        for value in ("not json", "[]", "null", '{"workflow_runs": [1]}'):
            with patch.object(self.github, "answer", lambda path: value):
                self.assert_unverified(self.check(), "")

    def test_no_successful_deploy(self) -> None:
        self.github.add(1, self.old, "old", conclusion="failure", states=("failure", "in_progress"), log="boom")
        self.assert_unverified(self.check(), "no successful deploy")

    def test_deployment_must_belong_to_workflow_run(self) -> None:
        self.two_deploys()
        self.github.deployments[0]["sha"] = "d" * 40
        self.assert_unverified(self.check(), "do not agree")
        self.github = FakeGitHub()
        self.two_deploys()
        for status in self.github.statuses[25]:
            status["log_url"] = "https://github.com/evil/shop/actions/runs/2/job/22"
        live_site.clear_cache()
        self.assert_unverified(self.check(), "does not match")

    def test_rerun_job_not_in_latest_attempt(self) -> None:
        self.two_deploys()
        self.github.jobs[2][1]["id"] = 99
        self.assert_unverified(self.check(), "no longer has the deploy log")

    def test_rerun_of_failed_deploy_does_not_block_a_later_one(self) -> None:
        self.github.add(2, self.new, "new")
        self.github.add(1, self.old, "old", states=("failure", "in_progress"), conclusion="failure", log="it broke")
        # Attempt 2 reused the build and deployed again, with a new job.
        self.github.runs[1]["run_attempt"] = 2
        self.github.jobs[1].append({"id": 19, "run_attempt": 2, "status": "completed", "conclusion": "success"})
        self.github.logs[19] = deploy_log()
        result = self.check()
        self.assertEqual((result["state"], result["sha"]), ("live", self.new))
        self.assertTrue(all("filter=all" in call for call in self.github.calls if "/jobs?" in call))

    def test_deployments_are_listed_before_runs(self) -> None:
        self.two_deploys()
        self.check()
        first = [call.split("?")[0].rsplit("/", 1)[1] for call in self.github.calls[:2]]
        self.assertEqual(first, ["deployments", "runs"])

    def test_production_workflow_is_preferred(self) -> None:
        folder = self.root / ".github/workflows"
        (folder / "a-preview.yml").write_text(WORKFLOW.replace("production", "preview"))
        (folder / "ship.yml").write_text(WORKFLOW + "\n    environment:\n      name: production\n")
        self.publish(self.commit("Add preview"))
        self.assertEqual(live_site._workflow(self.root, "main"), "ship.yml")

    def test_hostile_hosts(self) -> None:
        for url in ("https://abcd1234.shop.pages.dev.evil.com", "https://abcd1234.evil.com", "http://abcd1234.shop.pages.dev",
                    "https://abcd1234.shop.pages.dev@evil.com", "https://abcd1234.shop.pages.dev:8080",
                    "https://169.254.169.254/", "https://abcd1234.a.b.pages.dev"):
            with self.subTest(url):
                live_site.clear_cache()
                self.github = FakeGitHub()
                self.github.add(2, self.new, "new", log=deploy_log(url))
                self.assert_unverified(self.check(), "site address")
                self.assertEqual(self.site.requests, [])

    def test_redirects_are_refused(self) -> None:
        self.assertTrue(any(isinstance(item, live_site._NoRedirect) for item in live_site.OPENER.handlers))
        self.two_deploys()
        self.assert_unverified(self.check(code=302, location="https://evil.example/"), "could not reach")
        self.assertEqual(len(self.site.requests), 1)

    def test_oversized_page_and_site_error(self) -> None:
        self.two_deploys()
        self.assert_unverified(self.check(page("new") + "x" * 1_000_001), "too large")
        self.assert_unverified(self.check(code=500), "could not reach")

    def test_not_github(self) -> None:
        for url in ("https://gitlab.com/acme/shop.git", "https://github.com.evil.com/acme/shop",
                    "https://github.com/acme/shop/../x", "https://github.com/acme/..", "/some/folder"):
            self.git("remote", "set-url", "origin", url)
            self.assertIsNone(self.check())
        self.git("remote", "remove", "origin")
        self.assertIsNone(self.check())
        self.assertEqual(self.github.calls, [])

    def test_ssh_remotes(self) -> None:
        self.two_deploys()
        for url in ("git@github.com:acme/shop.git", "ssh://git@github.com/acme/shop"):
            self.git("remote", "set-url", "origin", url)
            self.assertEqual(self.check()["state"], "live")

    def test_no_workflow_on_target_even_if_in_folder(self) -> None:
        self.git("rm", "-rq", "--cached", ".github")
        self.git("commit", "-q", "-m", "Remove workflow")
        self.publish(self.git("rev-parse", "HEAD"))
        self.assertIsNone(self.check())

    def test_comment_is_not_a_workflow(self) -> None:
        (self.root / ".github/workflows/ship.yml").write_text("# pages deploy dist\non: push\n")
        self.publish(self.commit("Only a comment"))
        self.assertIsNone(self.check())

    def test_missing_remote_branch_is_unverified(self) -> None:
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assert_unverified(self.check(), "Git")

    def test_commit_not_on_this_computer(self) -> None:
        self.github.add(2, "e" * 40, "new")
        result = self.check()
        self.assertEqual((result["state"], result["sha"], result["subject"]), ("live", "e" * 40, ""))
        self.assertEqual((result["behind"], result["ahead"]), (None, None))


if __name__ == "__main__":
    unittest.main()

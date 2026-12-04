"""Read-only check of which commit a Cloudflare Pages site is serving. It never guesses."""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

TIMEOUT, PAGE_LIMIT, RUNS_LISTED, WORKERS = 10, 1_000_000, 50, 6
REMOTE = re.compile(r"(?:https://|ssh://git@|git@)github\.com[/:]([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?")
COMMAND = re.compile(r"^(?!\s*(?:#|-?\s*name:)).*\bpages\s+deploy\b", re.M)
PRODUCTION = re.compile(r"^\s*environment:\s*(?:name:\s*)?[\"']?production\b", re.M)
SHA = re.compile(r"[0-9a-f]{40}")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
BUILT = re.compile(r"^(?:\S+Z )?\s*(?:\S*/)?dist/(assets/\S+\.(?:js|css))(?=\s|$)", re.M)
COMPLETE = re.compile(r"Deployment complete.*?https://[0-9a-f]+\.([a-z0-9][a-z0-9-]*\.pages\.dev)/?\s*$", re.M)
# When Cloudflare is slow to confirm, Wrangler says so and gives the address a few lines later.
# Only that address counts, so the same words printed anywhere else in the log cannot supply one.
UNSURE = re.compile(
    r"Deployment complete! However, we couldn't ascertain the final status[^\n]*\n(?:[^\n]*\n){0,3}?"
    r"(?:\S+Z )?\W*Visit your deployment at https://[0-9a-f]+\.([a-z0-9][a-z0-9-]*\.pages\.dev)/?[ \t\r]*$", re.M)
ASSET = re.compile(r"(?:^|/)(assets/.+\.(?:js|css))$")
FINAL = {"success", "failure", "error", "inactive"}
OFFLINE = "could not reach GitHub or the site"
NO_LOG = "GitHub no longer has the deploy log"
NO_HOST = "the deploy log does not give a trustworthy site address"
TWINS = "two deploys built identical files, so they cannot be told apart"


class Doubt(Exception):
    """A plain-English reason the live commit cannot be verified."""


class _NotFinal(Exception):
    """Carries statuses that may still change, so they are not remembered."""


@dataclass(frozen=True)
class Deploy:
    """A deployment whose job really started, tied to a run of the deploy workflow."""
    sha: str
    run: int
    attempt: int
    job: int
    succeeded: bool
    done: bool


@dataclass(frozen=True)
class Facts:
    """What a run's logs say: the files it built and the site it published to."""
    assets: frozenset
    host: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so log text can never steer us to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


class _Page(HTMLParser):
    """Collect the script and stylesheet addresses in a page."""

    def __init__(self) -> None:
        super().__init__()
        self.links: tuple = ()

    def handle_starttag(self, tag, attrs) -> None:
        wanted = {"script": "src", "link": "href"}.get(tag)
        self.links = (*self.links, *(value for key, value in attrs if key == wanted and value))


def _git(root: Path, *args: str) -> str | None:
    """Return Git's answer, or None if Git says no. Never contacts GitHub."""
    result = subprocess.run(["git", "--no-optional-locks", "-c", "core.quotePath=false", "-C", str(root), *args],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=TIMEOUT, check=False,
                            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})
    return result.stdout.strip() if result.returncode == 0 else None


def _gh(path: str) -> str:
    """Read one GitHub API page."""
    result = subprocess.run(["gh", "api", "--method", "GET", path], capture_output=True, encoding="utf-8",
                            errors="replace", timeout=TIMEOUT, check=False,
                            env={**os.environ, "GH_PROMPT_DISABLED": "1"})
    if result.returncode:
        gone = path.endswith("/logs") and re.search(r"HTTP 4(04|10)", result.stderr)
        raise Doubt(NO_LOG if gone else OFFLINE)
    return result.stdout


def _repo(root: Path) -> str | None:
    """Return owner/name if origin is on github.com."""
    match = REMOTE.fullmatch(_git(root, "remote", "get-url", "origin") or "")
    return f"{match[1]}/{match[2]}" if match and match[2] not in {".", ".."} else None


def _workflow(root: Path, target: str) -> str | None:
    """Return the workflow on GitHub's branch that runs a Pages deploy, preferring a production one."""
    ref = f"refs/remotes/origin/{target}"
    names = _git(root, "ls-tree", "--name-only", ref, ".github/workflows/")
    if names is None:
        raise Doubt(f"Git has no copy of origin/{target}")
    texts = {name.rsplit("/", 1)[1]: _git(root, "show", f"{ref}:{name}") or "" for name in names.splitlines()
             if re.fullmatch(r"\.github/workflows/[\w.-]+\.ya?ml", name)}
    found = [name for name, text in texts.items() if COMMAND.search(text)]
    return next((name for name in found if PRODUCTION.search(texts[name])), found[0] if found else None)


@lru_cache(maxsize=256)
def _final_statuses(repo: str, deployment: int) -> tuple:
    """Return (state, log address) pairs, remembering them only once they are final."""
    data = json.loads(_gh(f"repos/{repo}/deployments/{deployment}/statuses?per_page=100"))
    pairs = tuple((item["state"], item.get("log_url") or "") for item in data)
    if not FINAL & {state for state, _ in pairs}:
        raise _NotFinal(pairs)
    return pairs


def _deploy(repo: str, item: dict, runs: dict) -> Deploy | None:
    """Tie a deployment to its run. A success later marked inactive still counts: it did deploy."""
    try:
        pairs = _final_statuses(repo, int(item["id"]))
    except _NotFinal as early:
        pairs = early.args[0]
    states = {state for state, _ in pairs}
    if not states & {"success", "in_progress"}:
        return None
    link = rf"https://github\.com/{re.escape(repo)}/actions/runs/(\d+)/job/(\d+)"
    matches = [match for _, url in pairs if (match := re.fullmatch(link, url, re.I))]
    if not matches:
        return None
    number, job = map(int, matches[0].groups())
    run = runs.get(number)
    if run is None:
        # Another workflow's run is fine to ignore; one too old for our list might be ours.
        if len(runs) >= RUNS_LISTED and number < min(runs):
            raise Doubt("some earlier deploys are too old to check")
        return None
    if run["head_sha"] != item["sha"] or not SHA.fullmatch(item["sha"]):
        raise Doubt("GitHub's deploy records do not agree with each other")
    return Deploy(item["sha"], number, int(run["run_attempt"]), job, "success" in states,
                  run["status"] == "completed")


def _read_facts(repo: str, run: int, attempt: int, deploy_job: int) -> Facts:
    """Read a run's finished job logs. The attempt is part of the key because reruns rebuild."""
    jobs = json.loads(_gh(f"repos/{repo}/actions/runs/{run}/jobs?filter=all&per_page=100"))["jobs"]
    tries = {job["id"]: job["run_attempt"] for job in jobs}
    if deploy_job not in tries:
        raise Doubt(NO_LOG)
    # A rerun may reuse an earlier try's build, but never a later one's.
    jobs = [job for job in jobs if job["run_attempt"] <= tries[deploy_job]]
    ready = [int(job["id"]) for job in jobs if job["status"] == "completed" and job["conclusion"] != "skipped"]
    logs = {job: ANSI.sub("", _gh(f"repos/{repo}/actions/jobs/{job}/logs")).replace("﻿", "") for job in ready}
    if not all(logs.values()):
        raise Doubt(NO_LOG)
    assets = frozenset(name for text in logs.values() for name in BUILT.findall(text))
    hosts = {*COMPLETE.findall(logs.get(deploy_job, "")), *UNSURE.findall(logs.get(deploy_job, ""))}
    if len(hosts) > 1 or ("Deployment complete" in logs.get(deploy_job, "") and not hosts):
        raise Doubt(NO_HOST)
    return Facts(assets, next(iter(hosts), ""))


_kept_facts = lru_cache(maxsize=256)(_read_facts)


def clear_cache() -> None:
    """Forget all remembered runs."""
    _final_statuses.cache_clear()
    _kept_facts.cache_clear()


def _facts(repo: str, deploy: Deploy) -> Facts:
    """Return log facts, remembering them only for finished runs."""
    return (_kept_facts if deploy.done else _read_facts)(repo, deploy.run, deploy.attempt, deploy.job)


def _page_assets(host: str) -> frozenset:
    """Fetch the site's home page and list the built files it uses."""
    request = urllib.request.Request(f"https://{host}/", headers={
        "Cache-Control": "no-cache", "Pragma": "no-cache", "User-Agent": "live-site-check"})
    try:
        with OPENER.open(request, timeout=TIMEOUT) as response:
            body = response.read(PAGE_LIMIT + 1)
    except HTTPError as error:
        error.close()
        raise Doubt(OFFLINE) from error
    if len(body) > PAGE_LIMIT:
        raise Doubt("the site's page is too large to check")
    page = _Page()
    page.feed(body.decode("utf-8", "replace"))
    parts = [part for part in map(urlsplit, page.links) if part.netloc in {"", host}]
    return frozenset(match[1] for part in parts if (match := ASSET.search(part.path)))


def _is_twin(deploy: Deploy, facts: Facts, used: frozenset) -> bool:
    """Say whether another deploy could be the one being served."""
    if deploy.done and not deploy.succeeded and not facts.host:
        return False  # Its log shows it stopped before publishing.
    if not facts.assets:
        raise Doubt("another deploy's log does not list its files, so it cannot be ruled out")
    return used <= facts.assets


def _verify(repo: str, listed: list, runs: dict) -> tuple[str | None, str, str]:
    """Return (verified commit or None, host, reason it is not verified)."""
    host = ""
    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            deploys = [item for item in pool.map(lambda item: _deploy(repo, item, runs), listed) if item]
            candidate = next((item for item in deploys if item.succeeded), None)
            if candidate is None:
                raise Doubt("no successful deploy was found")
            built = _facts(repo, candidate)
            host = built.host
            if not host:
                raise Doubt(NO_HOST)
            used = _page_assets(host)
            if {name.rsplit(".", 1)[1] for name in used} != {"js", "css"} or not used <= built.assets:
                raise Doubt("the site does not match the last deploy")
            others = [item for item in deploys if item.sha != candidate.sha]
            facts = list(pool.map(lambda item: _facts(repo, item), others))
            if any(_is_twin(item, fact, used) for item, fact in zip(others, facts)):
                raise Doubt(TWINS)
        return candidate.sha, host, ""
    except Exception as error:  # The promise to callers is an answer, never a crash.
        return None, host, _reason(error)


def _reason(error: Exception) -> str:
    """Turn any failure into a plain sentence."""
    if isinstance(error, Doubt):
        return str(error)
    if isinstance(error, (OSError, subprocess.SubprocessError, HTTPException)):
        return OFFLINE
    return f"the answer from GitHub or the site was not understood ({type(error).__name__})"


def _local(root: Path, target: str, sha: str | None) -> dict:
    """Describe the commit from the local copy, if it is there."""
    unknown = {"subject": "", "behind": None, "ahead": None}
    try:
        if sha is None or _git(root, "cat-file", "-e", f"{sha}^{{commit}}") is None:
            return unknown
        subject = _git(root, "log", "-1", "--format=%s", sha) or ""
        counts = (_git(root, "rev-list", "--left-right", "--count",
                       f"refs/remotes/origin/{target}...{sha}") or "").split()
    except (OSError, subprocess.SubprocessError):
        return unknown
    behind, ahead = map(int, counts) if len(counts) == 2 else (None, None)
    return {"subject": subject, "behind": behind, "ahead": ahead}


def _result(**values) -> dict:
    """Fill in every key of an answer."""
    blank = {"state": "unverified", "sha": None, "subject": "", "pending": None, "pending_waiting": False,
             "failed": False, "behind": None, "ahead": None, "url": "", "reason": ""}
    return {**blank, **values, "checked": datetime.now()}


def _pending(listed: list) -> dict | None:
    """Return the newest run if unfinished, or an older run that is still going (such as a rerun)."""
    if listed and listed[0]["status"] != "completed":
        return listed[0]
    return next((run for run in listed if run["status"] == "in_progress"), None)


def _look(root: Path, target: str, repo: str, workflow: str) -> dict:
    """Put together the answer for a project that does have a Pages deploy."""
    # Deployments first: every one listed then belongs to a run we are about to list.
    deployments = json.loads(_gh(f"repos/{repo}/deployments?environment=production&per_page=10"))
    every = json.loads(_gh(f"repos/{repo}/actions/workflows/{workflow}/runs?per_page={RUNS_LISTED}"))["workflow_runs"]
    listed = [run for run in every if run["event"] != "pull_request"]
    pending = _pending(listed)
    sha, host, reason = _verify(repo, deployments, {run["id"]: run for run in every})
    broke = bool(listed) and listed[0]["conclusion"] in {"failure", "timed_out", "startup_failure"}
    return _result(
        state="deploying" if pending else "live" if sha else "unverified", sha=sha, url=host, reason=reason,
        pending=pending["head_sha"] if pending else None,
        pending_waiting=bool(pending) and pending["status"] in {"waiting", "pending"},
        failed=bool(sha) and broke, **_local(root, target, sha))


def check(root: Path, target: str) -> dict | None:
    """Say which commit the site serves, or None if the project has no Pages deploy."""
    try:
        repo = _repo(root)
        workflow = _workflow(root, target) if repo else None
        return _look(root, target, repo, workflow) if repo and workflow else None
    except Exception as error:  # The promise to callers is an answer, never a crash.
        return _result(reason=_reason(error))

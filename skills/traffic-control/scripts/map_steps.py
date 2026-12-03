"""The steps to take, as data, so the map and the list always say the same thing."""

from __future__ import annotations

import shlex
from html import escape

import next_actions
from map_boxes import CHAT, CHECK, COMMIT, DELETE, MAIN, QUEUE, TERMINAL, Box, Step, copy_box
from map_chats import paste_title


def can_queue(plane: dict) -> bool:
    """Committed work that is not in the target yet, in a folder that is still there."""
    return bool(plane["ahead"]) and not any((plane["unsaved"], plane["missing"], plane["safe"], plane.get("already_in_main")))


def merge_rank(plane: dict) -> tuple[bool, int, int, str]:
    """Suggested order: up to date first, then least overlap and smallest."""
    return bool(plane["behind"]), len(plane["overlaps"]), len(plane["files"]), plane["name"]


def queued(data: dict) -> list[dict]:
    """The queue's planes in order. Parallel tries of a task can share a name, so each is used once."""
    ready = sorted(filter(can_queue, data["planes"]), key=merge_rank)
    found: list[dict] = []
    for name in data["queue"]:
        plane = next((p for p in ready if p["name"] == name and all(p is not used for used in found)), None)
        if plane is not None:
            found = [*found, plane]
    return found


def main_steps(data: dict) -> list[Step]:
    """What must happen to main before any task."""
    target, remote, main = data["target"], data["remote"], data.get("main")
    name, steps = escape(target), []
    if remote and remote[0] and remote[1]:
        steps.append(Step(MAIN, f"<b>Sort out {name} first.</b> Your Mac and GitHub each have changes the other doesn't. Ask an agent to explain both before changing anything."))
    elif remote and remote[0]:
        if main:
            command = f"git -C {shlex.quote(main['folder'])} pull --ff-only"
        else:
            command = f"git -C {shlex.quote(data['root'])} fetch origin {shlex.quote(target + ':' + target)}"
        steps.append(Step(
            MAIN, f"<b>Get the newest {name} from GitHub.</b>", Box(TERMINAL, command, f"getting the newest {target}"),
            "If you see an error, stop and ask for help.",
        ))
    if main and main["unsaved"]:
        steps.append(Step(MAIN, f"<b>Commit or set aside</b> the {main['unsaved']} changed file(s) in your {name} folder."))
    return steps


def queue_step(plane: dict, position: int, target: str) -> Step:
    later = " Finish the steps above and check the map again before starting this one." if position else ""
    message = (
        f"Merge the latest {target} into this branch, resolve any conflicts and run the tests."
        if plane["behind"] or position
        else "Run the tests and tell me whether this branch is ready to merge."
    )
    after = ""
    if plane["overlaps"]:
        files = sorted({f for shared in plane["overlaps"].values() for f in shared})
        more = f" and {len(files) - 3} more" if len(files) > 3 else ""
        after = f"<p>Another task edits these files too, so check them carefully: {escape(', '.join(files[:3]))}{more}.</p>"
    name = escape(target)
    after += f"<p>When the tests pass, add it to {name} (merge) and send it to GitHub (push). If you use pull requests, merge on GitHub, then get the newest {name} onto your Mac.</p>"
    return Step(QUEUE, f"<b>{escape(plane['name'])}</b>.{later}", Box(CHAT, message, plane["name"], chat=paste_title(plane)), after, plane["folder"])


def delete_step(plane: dict, root: str) -> Step:
    project = shlex.quote(root)
    commands = f"git -C {project} worktree remove {shlex.quote(plane['folder'])} &&\ngit -C {project} branch -d {shlex.quote(plane['branch'])}"
    before = (
        f"<b>Optional: delete {escape(plane['name'])}.</b> First close its chats. Copy out any private settings files "
        "(such as .env), because deleting the folder removes them. Then run:"
    )
    return Step(DELETE, before, Box(TERMINAL, commands, f"deleting {plane['name']}"), "If you see an error, do not force it.", plane["folder"])


def build_steps(data: dict) -> list[Step]:
    """Everything to do, in order. Nothing here is run for the user."""
    return [
        *main_steps(data),
        *(queue_step(plane, position, data["target"]) for position, plane in enumerate(queued(data))),
        *next_actions.steps(data),
        *(delete_step(plane, data["root"]) for plane in data["planes"] if plane["safe"]),
    ]


def waiting_on_main(steps: list[Step]) -> bool:
    return any(step.kind == MAIN for step in steps)


def map_box(steps: list[Step], plane: dict) -> Box | None:
    """The message shown under a task on the map: only what can be done now."""
    first = next((step for step in steps if step.kind == QUEUE), None)
    for step in steps:
        if step.folder != plane["folder"]:
            continue
        if step.kind in (COMMIT, CHECK):
            return step.short
        if step is first and not waiting_on_main(steps):
            return step.box
    return None


def message_owner(steps: list[Step], plane: dict) -> str:
    """The earlier task whose message also covers this one, if any."""
    return next((step.box.subject for step in steps if step.box and plane["folder"] in step.shared), "")


def delete_number(steps: list[Step], plane: dict) -> int | None:
    """Which step explains how to delete this task, counting from 1."""
    return next((n for n, step in enumerate(steps, 1) if step.kind == DELETE and step.folder == plane["folder"]), None)


def step_list(steps: list[Step]) -> str:
    if not steps:
        return '<p class="card" id="steps">Nothing to do right now.</p>'
    items = "".join(
        f'<li id="step-{n}" tabindex="-1">{step.before}{copy_box(step.box) if step.box else ""}{step.after}</li>'
        for n, step in enumerate(steps, 1)
    )
    title = "1 step" if len(steps) == 1 else f"All {len(steps)} steps, in order"
    return f'<details id="steps"><summary>{title}</summary><ol>{items}</ol></details>'

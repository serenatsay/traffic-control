"""The one chat that brings work together: it alone merges into main, updates GitHub's main and releases."""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone
from html import escape
from typing import Any, Mapping, NamedTuple

import chat_links
from chat_links import APPS

KEY = "integrator"
TAKE_OVER = "integrate --claim --take-over"
NOBODY = "No chat is bringing work together yet. Ask one chat to do it; it takes the role with integrate --claim, or when it first merges a task."
NOBODY_NOTE = (
    "No chat brings work together yet, and I could not tell which chat ran this merge, so no chat took that role. "
    "Run integrate --claim in the chat that should merge and release."
)
CLAIMED_NOTE = "This chat now brings work together for this project: from now on only it merges into main, updates main on GitHub and releases."
UNCLEAR = "Bringing work together: unclear — the saved record could not be read"
UNREADABLE = "The saved record of which chat brings work together could not be read"
RESET = f"If the user says yes in a new message, reset it with {TAKE_OVER} in the chat that should merge and release."
MAP_NOBODY = "Bringing work together: no chat yet — ask one chat to take it (integrate --claim)"


def parse_time(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.utcoffset() is not None else None


def holder(data: Mapping[str, Any]) -> dict[str, str] | None:
    """The saved holder, or None if there is none or it is malformed (see unreadable)."""
    found = data.get(KEY)
    if not isinstance(found, dict) or not chat_links.valid(found.get("app"), found.get("id")) or parse_time(found.get("since")) is None:
        return None
    return {"app": found["app"], "id": found["id"], "since": found["since"]}


def unreadable(data: Mapping[str, Any]) -> bool:
    """A record is there but cannot be trusted, so nobody can tell who holds the role."""
    return data.get(KEY) is not None and holder(data) is None


def now_text() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def with_holder(data: dict[str, Any], chat: dict[str, str]) -> dict[str, Any]:
    """A copy of the registry with this chat holding the role."""
    return {**data, KEY: {"app": chat["app"], "id": chat["id"], "since": now_text()}}


def without_holder(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key != KEY}


def same_chat(saved: dict[str, str] | None, chat: dict[str, str] | None) -> bool:
    return bool(saved and chat and (saved["app"], saved["id"]) == (chat["app"], chat["id"]))


def describe(saved: dict[str, str], chat: dict[str, str] | None, names: Mapping[tuple[str, str], tuple[str, bool | None]]) -> dict[str, Any]:
    """The holder as it is shown: never its ID."""
    title, archived = names.get((saved["app"], saved["id"]), ("", None))
    return {"app": saved["app"], "title": title, "archived": archived, "since": saved["since"], "this_chat": same_chat(saved, chat)}


def looked_up(saved: dict[str, str] | None, chat: dict[str, str] | None) -> dict[str, Any] | None:
    if saved is None:
        return None
    import chat_names

    return describe(saved, chat, chat_names.lookup([(saved["app"], saved["id"])]))


def label(shown: Mapping[str, Any]) -> str:
    app = APPS[shown["app"]]
    name = f'the {app} chat "{shown["title"]}"' if shown["title"] else f"a {app} chat whose name I could not find"
    return f"{name} (archived)" if shown.get("archived") else name


def when(since: str) -> str:
    found = parse_time(since)
    return f"{found.astimezone(timezone.utc):%b} {found.day}, {found.astimezone(timezone.utc):%H:%M} UTC" if found else since


def unsure_app(env: Mapping[str, str], agent: str | None) -> bool:
    return chat_links.ambiguous(env) and not agent


def unclear(env: Mapping[str, str], agent: str | None, command: str) -> str:
    if unsure_app(env, agent):
        return "I could not tell whether this is a Codex or Claude chat. Add --agent codex or --agent claude."
    return f"I could not tell which chat this is. Run {command} from inside a Codex or Claude Code chat."


def show_text(shown: Mapping[str, Any] | None) -> str:
    if shown is None:
        return NOBODY
    lines = [f"Bringing work together: {label(shown)}, since {when(shown['since'])}."]
    if shown.get("this_chat"):
        lines.append("That is this chat.")
    if shown.get("archived"):
        lines.append(f"That chat is archived. If the user says yes, another chat can take over with {TAKE_OVER}.")
    return " ".join(lines)


def run(tools: Any, args: argparse.Namespace, common: Any) -> dict[str, Any]:
    """tools is the main script, which this one cannot import without loading it twice."""
    if args.take_over and not args.claim:
        raise tools.TrafficError("Use --take-over together with --claim, and only after the user says yes.")
    with tools.locked_registry(common) as data:
        saved, chat = holder(data), chat_links.current_chat(os.environ, args.agent)
        if args.claim:
            return claim(tools, common, data, saved, chat, args)
        if args.release:
            return release(tools, common, data, saved, chat, args.agent)
        if unreadable(data):
            return {"action": "integrator", "holder": None, "unreadable": True}
    return {"action": "integrator", "holder": looked_up(saved, chat)}


def claim(tools: Any, common: Any, data: dict, saved: dict | None, chat: dict | None, args: argparse.Namespace) -> dict[str, Any]:
    if chat is None:
        raise tools.TrafficError(unclear(os.environ, args.agent, "integrate --claim"))
    if same_chat(saved, chat):
        return {"action": "integrator_claimed", "holder": looked_up(saved, chat), "previous": None, "already": True, "reset": False}
    broken = unreadable(data)
    if broken and not args.take_over:
        raise tools.TrafficError(
            f"{UNREADABLE}, so I did not take the role. Ask the user; only after they say yes in a new message, run {TAKE_OVER}."
        )
    previous = looked_up(saved, chat)
    if previous and not args.take_over:
        raise tools.TrafficError(
            f"I did not take the role: {label(previous)} already brings work together (since {when(previous['since'])}). "
            "Only that chat merges into main, updates main on GitHub and releases. Ask the user whether this chat should take over; "
            f"only after they say yes in a new message, run {TAKE_OVER}."
        )
    claimed = with_holder(data, chat)
    tools.save_registry(common, claimed)
    return {"action": "integrator_claimed", "holder": looked_up(holder(claimed), chat), "previous": previous, "already": False, "reset": broken}


def release(tools: Any, common: Any, data: dict, saved: dict | None, chat: dict | None, agent: str | None) -> dict[str, Any]:
    if unreadable(data):
        raise tools.TrafficError(f"{UNREADABLE}, so I cannot tell who may give it up. Nothing was changed. {RESET}")
    if saved is None:
        return {"action": "integrator_released", "previous": None}
    if chat is None and unsure_app(os.environ, agent):
        raise tools.TrafficError(unclear(os.environ, agent, "integrate --release"))
    previous = looked_up(saved, chat)
    if not same_chat(saved, chat):
        raise tools.TrafficError(f"Only {label(previous)} can give up bringing work together, and this is not that chat. Nothing was changed.")
    tools.save_registry(common, without_holder(data))
    return {"action": "integrator_released", "previous": previous}


def render(result: dict[str, Any]) -> str:
    if result["action"] == "integrator":
        return f"{UNCLEAR}. {RESET}" if result.get("unreadable") else show_text(result["holder"])
    if result["action"] == "integrator_released":
        if result["previous"] is None:
            return "No chat was bringing work together, so there was nothing to give up."
        return "This chat no longer brings work together. Ask one chat to take the role with integrate --claim, or it goes to the next chat that merges a task."
    if result["already"]:
        return "This chat already brings work together for this project."
    after = f", taking over from {label(result['previous'])}" if result["previous"] else ""
    after = ", replacing a saved record that could not be read" if result.get("reset") else after
    return f"This chat now brings work together for this project{after}. Only it merges into main, updates main on GitHub and releases."


class Guard(NamedTuple):
    chat: dict[str, str] | None
    claim: bool  # Take the role once the merge has worked.
    output: dict[str, Any]


def merge_guard(tools: Any, data: Mapping[str, Any], env: Mapping[str, str], agent: str | None, apply: bool) -> Guard:
    """Checked before anything changes. A check-only merge just says who holds the role."""
    saved, chat = holder(data), chat_links.current_chat(env, agent)
    if unreadable(data):
        if apply:
            raise tools.TrafficError(f"{UNREADABLE}, so I did not change anything. {RESET}")
        return Guard(chat, False, {"integrator": None, "integrator_unreadable": True})
    shown = looked_up(saved, chat)
    if not apply:
        return Guard(chat, False, {"integrator": shown})
    if saved and not same_chat(saved, chat):
        who = "I could not tell which chat this is, and only" if chat is None else "Only"
        hint = " If this is that chat, add --agent codex or --agent claude." if chat is None and unsure_app(env, agent) else ""
        raise tools.TrafficError(
            f"{who} {label(shown)} brings work together, so only that chat merges and releases. I did not change anything. "
            f"Ask the user to do this in that chat, or, if they say yes in a new message, hand the role to this chat with {TAKE_OVER}.{hint}"
        )
    if saved:
        return Guard(chat, False, {"integrator": shown, "integrator_claimed": False})
    if chat:
        return Guard(chat, True, {"integrator": None, "integrator_claimed": False})
    return Guard(None, False, {"integrator": None, "integrator_claimed": False, "integrator_note": NOBODY_NOTE})


def after_merge(tools: Any, common: Any, data: dict[str, Any], guard: Guard, result: Mapping[str, Any]) -> dict[str, Any]:
    """Save the claim only when the merge really merged something, and say so."""
    if not guard.claim or result.get("action") != "merged":
        return guard.output
    claimed = with_holder(data, guard.chat)
    tools.save_registry(common, claimed)
    return {**guard.output, "integrator": looked_up(holder(claimed), guard.chat), "integrator_claimed": True}


def merge_lines(result: dict[str, Any]) -> list[str]:
    if result.get("integrator_claimed"):
        return [CLAIMED_NOTE]
    if result.get("integrator_note"):
        return [result["integrator_note"]]
    if result.get("integrator_unreadable"):
        return [f"{UNCLEAR}. {RESET}"]
    shown = result.get("integrator")
    if result["action"] in {"merged", "reconciled"} or "integrator" not in result:
        return []
    return [f"Bringing work together: {label(shown)}." if shown else f"Bringing work together: no chat yet. {NOBODY.split('. ', 1)[1]}"]


def task_rules(view: Mapping[str, Any], reference: str, role: str) -> list[str]:
    """Plain sentences for the chat working on a task. role is "mine", "nobody" or "other"."""
    target = view["target"]
    rules = {
        "mine": (
            f"This chat brings work together for the project, so it is the one that merges into {target}, updates {target} "
            "on GitHub and releases the site. Do that only once the work is committed and checked."
        ),
        "nobody": (
            f"No chat brings work together yet. Do not merge into {target}, push {target}, or release the site unless the user "
            "asks this chat to; if they do, run integrate --claim first."
        ),
        "other": f"Do not merge into {target}, push {target}, or release or deploy the site. The chat that brings work together does that.",
    }
    return [
        f'Work and commit only on branch "{view["branch"]}" in the folder {view["folder"]}.',
        rules[role],
        f'When you finish, run report "{reference}" and tell the user which files you changed and which other tasks change the same files.',
    ]


def role_of(data: Mapping[str, Any], agent: str | None) -> str:
    """Whether the chat running this holds the role ("mine"), nobody does, or someone else may ("other")."""
    saved = holder(data)
    if saved is None and not unreadable(data):
        return "nobody"
    return "mine" if same_chat(saved, chat_links.current_chat(os.environ, agent)) else "other"


def map_holder(data: Mapping[str, Any]) -> dict[str, Any] | None:
    """What the map shows. Reads the app's chat names only when there is a holder."""
    if unreadable(data):
        return {"unreadable": True}
    shown = looked_up(holder(data), None)
    return {key: value for key, value in shown.items() if key != "this_chat"} if shown else None


def map_line(data: Mapping[str, Any]) -> str:
    shown = data.get("integrator")
    if shown and shown.get("unreadable"):
        return f'<p class="card" id="integrator">{escape(UNCLEAR)}</p>'
    if not shown:
        if not data.get("planes"):
            return ""
        return f'<p class="card" id="integrator">{escape(MAP_NOBODY)}</p>'
    app = escape(APPS.get(shown["app"], "Other"))
    name = f"<b>{escape(shown['title'])}</b> ({app})" if shown.get("title") else f"a {app} chat whose name was not found"
    archived = ". That chat is archived; you can hand this role to another chat" if shown.get("archived") else ""
    return f'<p class="card" id="integrator">Bringing work together: {name}{archived}</p>'

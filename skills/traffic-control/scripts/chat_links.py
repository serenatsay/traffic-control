"""Which chats belong to which branch. Only a chat that says so itself is ever linked."""

from __future__ import annotations

import re
from typing import Any, Mapping

VARIABLES = {"codex": "CODEX_THREAD_ID", "claude": "CLAUDE_CODE_SESSION_ID"}
APPS = {"codex": "Codex", "claude": "Claude"}
CHAT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def valid(app: Any, chat: Any) -> bool:
    return isinstance(app, str) and app in APPS and isinstance(chat, str) and CHAT_ID.fullmatch(chat) is not None


def current_chat(env: Mapping[str, str], agent: str | None = None) -> dict[str, str] | None:
    """The chat running this command, or None if that is not certain."""
    present = {app: env[name] for app, name in VARIABLES.items() if env.get(name)}
    # Both are set when one app was opened from the other. Either could be the real one.
    app = agent or (next(iter(present)) if len(present) == 1 else None)
    return {"app": app, "id": present[app]} if app in present and valid(app, present[app]) else None


def ambiguous(env: Mapping[str, str]) -> bool:
    return all(env.get(name) for name in VARIABLES.values())


def links(data: dict[str, Any], branch: str) -> list[dict[str, str]]:
    """A branch's chats, newest link last. Anything malformed is ignored."""
    chats = data.get("chats")
    found = chats.get(branch) if isinstance(chats, dict) else None
    entries = [entry for entry in found if isinstance(entry, dict)] if isinstance(found, list) else []
    return [{"app": e["app"], "id": e["id"]} for e in entries if valid(e.get("app"), e.get("id"))]


def with_link(data: dict[str, Any], branch: str, chat: dict[str, str]) -> dict[str, Any]:
    """A copy of the registry with this chat as the branch's newest."""
    chats = data.get("chats")
    others = [link for link in links(data, branch) if link != chat]
    return {**data, "chats": {**(chats if isinstance(chats, dict) else {}), branch: [*others, chat]}}

"""Frozen core API (see docs/INTERFACES.md, "Inside the server").

Do not rename functions or change shapes without telling both owners.

Core calls are synchronous, except run_summary(). Callbacks are plain
functions and must not block.
"""

from typing import Any, Callable

from server.core import engine

# ---- Live session <-> core -------------------------------------------------


def get_session_setup(pack_id: str) -> dict[str, Any]:
    """Return {instruction, tools, greeting}. Each tool has behavior BLOCKING."""
    return engine.session_setup(pack_id)


def run_tool(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    """Return {ok, code, say, data, changed}."""
    return engine.run_tool(name, args, call_id)


def state_recap() -> str:
    """Short text for a fresh session after a failed resume."""
    return engine.state_recap()


def on_notice(callback: Callable[[str], None]) -> None:
    """Register a callback that receives notice text to speak."""
    engine.on_notice(callback)


def set_voice_active(active: bool) -> None:
    """Start or stop the feed and the timer."""
    engine.set_voice_active(active)


# ---- Relay <-> core --------------------------------------------------------


def list_packs() -> list[dict[str, Any]]:
    """Return [{id, title}]."""
    return engine.list_packs()


def switch_pack(pack_id: str) -> dict[str, Any]:
    """Return a `pack` message."""
    raise NotImplementedError


def get_pack() -> dict[str, Any]:
    """Return the `pack` message for the active pack."""
    return engine.get_pack()


def get_board() -> dict[str, Any]:
    """Return a `board` message."""
    return engine.get_board()


def get_drafts() -> dict[str, Any]:
    """Return a `drafts` message."""
    return engine.get_drafts()


def approve_draft(draft_id: str) -> dict[str, Any]:
    """Return a `drafts` message."""
    return engine.approve_draft(draft_id)


def dismiss_draft(draft_id: str) -> dict[str, Any]:
    """Return a `drafts` message."""
    return engine.dismiss_draft(draft_id)


async def run_summary() -> dict[str, Any]:
    """Return a `summary` message."""
    return await engine.run_summary()


def reset_demo() -> dict[str, Any]:
    """Reload seed data. Return a `board` message."""
    return engine.reset_demo()


def on_board_changed(callback: Callable[[dict[str, Any]], None]) -> None:
    """Register a callback that receives each new `board` message."""
    engine.on_board_changed(callback)


def on_drafts_changed(callback: Callable[[dict[str, Any]], None]) -> None:
    """Register a callback that receives each new `drafts` message."""
    engine.on_drafts_changed(callback)


def on_activity(callback: Callable[[dict[str, Any]], None]) -> None:
    """Register a callback that receives each `activity` message."""
    engine.on_activity(callback)

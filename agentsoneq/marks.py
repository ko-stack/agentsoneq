"""Background-work marks: an agent that waits for a long job outside its own session.

Without a mark such an agent looks idle and lands in DONE. A mark moves it to WORKING
until all its pids exit or the agent starts working again. Stored as JSON in the state directory;
writes are atomic and serialized with a lock, because the tab-bar command and the board run at once.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path


def state_dir() -> Path:
    """Where the state files live: agentsoneq under $XDG_STATE_HOME or ~/.local/state."""
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "agentsoneq"


def marks_path() -> Path:
    """The marks file."""
    return state_dir() / "marks.json"


def private_dir() -> Path:
    """The state directory, created if missing and closed to other users: it holds prompts, tasks, the agents'
    last messages and copies of files they edit."""
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if d.stat().st_mode & 0o077:
            d.chmod(0o700)
    return d


@contextlib.contextmanager
def locked():
    """Hold the exclusive lock of the state directory (flock on marks.lock) for the duration of the with block."""
    d = private_dir()
    with open(d / "marks.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def read_json(name: str) -> dict:
    """A JSON object from the state directory; {} when missing or corrupt."""
    try:
        d = json.loads((state_dir() / name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return d if isinstance(d, dict) else {}


def update_json(name: str, fn):
    """Read-modify-write of a state file under the lock. Returns what fn(d) returns."""
    with locked():
        d = read_json(name)
        out = fn(d)
        _write(d, state_dir() / name)
        return out


def read() -> dict:
    """All marks: {session or pane id: entry}."""
    return read_json("marks.json")


def _write(d: dict, p: Path | None = None) -> None:
    """Write a state file atomically: to a temporary file next to it, then a rename over p (default: the marks file)."""
    p = p or marks_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")  # unique per writer; the lock allows one at a time
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def update(fn) -> dict:
    """Read-modify-write under the lock. fn(d) changes d in place."""
    with locked():
        d = read()
        fn(d)
        _write(d)
        return d


def entry(note: str, pids: list[int] | None = None) -> dict:
    """A mark: a note, and the pids whose exit ends it."""
    return {"note": note or "background job", "pids": list(pids or [])}


def describe(e, live_pids: set[int]) -> tuple[str, bool]:
    """(text, still valid). A mark with pids expires once none of them is alive."""
    if isinstance(e, str):
        return e, True
    pids = e.get("pids") or []
    alive = [p for p in pids if p in live_pids]
    text = e.get("note", "background job") + (f" (pid {', '.join(map(str, alive))})" if alive else "")
    return text, (not pids or bool(alive))

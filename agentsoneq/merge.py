"""Does an agent's edit still fit a file that another agent changed in the meantime?

When agent B edits a file that agent A changed after B last read it, refusing outright wastes a
turn in the common case where the two touched different parts. Instead the edit is analyzed against
three versions: the one B saw (a snapshot taken when B read the file), the file as it is now, and
B's intended change.

  compatible  B's target text is intact and away from the lines A changed -> the edit goes through
              on top of A's version, and B is told what A changed.
  adjacent    the target text is intact but right next to A's lines -> it still goes through, with
              a stronger note to check that the two changes make sense together.
  merged      B writes the whole file from its old view. A three-way merge shows the two versions
              combine cleanly; B is told so and rewrites on top of A's version. (Claude Code refuses
              such a write by itself, so nothing is lost either way.)
  conflict    A changed the very text B wants to replace -> the edit cannot be applied as written.
              B gets A's change and A's task and is asked to produce one edit that keeps both.
  unknown     no snapshot of what B saw -> B is asked to read the file again.

The principle: nothing is refused because somebody else is active. An edit is stopped only when it
cannot be applied to the file as it is now, and then the agent gets what it needs to combine both.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path

from .marks import state_dir

MAX_BYTES = 2 * 1024 * 1024
KEEP = 24 * 3600


# -- snapshots of what each agent saw ----------------------------------------------
def snap_file(key: str, path: str) -> Path:
    """Where the snapshot of path as agent key saw it is kept: named by hashes of both, under the state directory."""
    h = lambda s: hashlib.sha1(s.encode("utf-8", "surrogateescape")).hexdigest()[:20]
    return state_dir() / "snapshots" / h(key) / h(path)


def save_snapshot(key: str, path: str) -> None:
    """Remember the file as this agent sees it now (after it read or wrote it)."""
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return
        dst = snap_file(key, path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dst)
    except OSError:
        pass


def load_snapshot(key: str, path: str) -> str | None:
    """The file as this agent last saw it; None when there is no snapshot or it is not UTF-8 text."""
    try:
        return snap_file(key, path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def prune_snapshots(now: float | None = None) -> None:
    """Delete snapshots older than KEEP and the per-agent folders left empty."""
    now = now or time.time()
    root = state_dir() / "snapshots"
    if not root.is_dir():
        return
    for d in root.iterdir():
        for f in (d.iterdir() if d.is_dir() else []):
            try:
                if now - f.stat().st_mtime > KEEP:
                    f.unlink()
            except OSError:
                pass
        try:
            d.rmdir()  # only succeeds when empty
        except OSError:
            pass


# -- analysis ----------------------------------------------------------------------
def changed_ranges(base: str, current: str) -> list[tuple[int, int]]:
    """Line ranges [start, end) of the current file that differ from the base. A pure deletion
    is a zero-width range at the place where the lines used to be."""
    import difflib
    sm = difflib.SequenceMatcher(None, base.splitlines(), current.splitlines(), autojunk=False)
    return [(j1, j2) for tag, _, _, j1, j2 in sm.get_opcodes() if tag != "equal"]


def occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """Line ranges [start, end) of every occurrence of needle in text."""
    out, i = [], text.find(needle)
    while i != -1 and needle:
        start = text.count("\n", 0, i)
        out.append((start, start + needle.count("\n") + 1))
        i = text.find(needle, i + len(needle))
    return out


def overlaps(a: tuple[int, int], b: tuple[int, int], margin: int) -> bool:
    """Whether two line ranges [start, end) overlap or lie within margin lines of each other. An empty a counts as one line."""
    return a[0] < b[1] + margin and b[0] - margin < max(a[1], a[0] + 1)


def analyze_edit(base: str | None, current: str, old: str, new: str, replace_all: bool = False,
                 margin: int = 3) -> tuple[str, str]:
    """('compatible' | 'adjacent' | 'conflict' | 'unknown', reason) for replacing old with new in the current file."""
    if base is None:
        return "unknown", "no record of the version you read"
    if base == current:
        return "compatible", "the file content is unchanged"
    spots = occurrences(current, old)
    if not spots:
        return "conflict", "the text you want to replace is no longer in the file"
    if len(spots) > 1 and not replace_all:
        return "conflict", "the text you want to replace now appears more than once"
    theirs = changed_ranges(base, current)
    if any(overlaps(s, r, margin) for s in spots for r in theirs):
        return "adjacent", "the text you are replacing is intact, but they changed lines right next to it"
    return "compatible", "your edit does not touch the lines they changed"


def analyze_write(base: str | None, current: str, new: str) -> tuple[str, str]:
    """A whole-file write from an old view would discard the other agent's changes.
    ('compatible' | 'merged' | 'conflict' | 'unknown', reason); 'merged' means a three-way merge is clean."""
    if base is None:
        return "unknown", "no record of the version you read"
    if base == current:
        return "compatible", "the file content is unchanged"
    import subprocess
    import tempfile
    git = shutil.which("git")
    if not git:
        return "conflict", "writing the whole file would discard their changes"
    with tempfile.TemporaryDirectory() as d:
        names = {}
        for name, text in (("mine", new), ("base", base), ("theirs", current)):
            names[name] = os.path.join(d, name)
            Path(names[name]).write_text(text, encoding="utf-8")
        try:
            p = subprocess.run([git, "merge-file", "-p", "--quiet", names["mine"], names["base"], names["theirs"]],
                               capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return "conflict", "writing the whole file would discard their changes"
    if p.returncode == 0 and p.stdout == new:
        return "compatible", "your version already contains their changes"
    if p.returncode == 0:
        return "merged", "their changes and yours are in different places"
    return "conflict", "your version and theirs change the same lines"


def their_diff(base: str, current: str, name: str, limit: int = 40) -> str:
    """Unified diff from the version the agent read to the file as it is now, cut to limit lines."""
    import difflib
    lines = list(difflib.unified_diff(base.splitlines(), current.splitlines(), f"{name} (as you read it)",
                                      f"{name} (now)", lineterm="", n=2))
    if len(lines) > limit:
        lines = lines[:limit] + [f"… {len(lines) - limit} more diff lines"]
    return "\n".join(lines)

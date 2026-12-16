"""The Dock badge (macOS): an application of its own whose Dock icon carries the number of agents that need you.

No program can write the badge of another application's Dock icon (the Dock ignores what is written from
outside), and Apple's Terminal counts windows with a bell, not tasks. So the number sits on an icon of ours:
a small stay-open script application (badge.js), built once with osacompile into the state directory. The
heartbeat writes the count to badge.json; the application reads that file and quits by itself when the
heartbeat has been silent for a while. Off unless [notify] badge = true.

A click on the icon goes to the terminal that shows Herdr, or starts Herdr in a terminal window when no terminal
does. The application finds that out itself and runs nothing of this checkout: started from the Dock it may not
read every folder (macOS asks before it opens Documents), so the heartbeat leaves the script that starts Herdr
next to the state file.
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import sys
import time
from pathlib import Path

from . import marks as store
from . import tools

APP = "AgentsOneQ.app"   # the name under the icon and in the application switcher
STATE = "badge.json"        # what the application reads; badge-helper.json is what it writes (its pid)
STARTER = "herdr.command"   # the script that starts Herdr in a terminal window (macOS opens *.command in one)
RELAUNCH = 30.0             # seconds before an application that did not come up is started again
LOOK = 300.0                # how often to look again which terminal shows Herdr (a full ps with ttys is slow)
INSIDE_APP = ".app/Contents/MacOS/"
# AgentsOneQ.app (macos/ in the checkout): Herdr in a window of its own, with the count on its own icon. When it
# is installed, the script application is not started; the window reads app.json instead.
NATIVE = ("~/Applications/AgentsOneQ.app", "/Applications/AgentsOneQ.app")
NATIVE_STATE = "app.json"


def source(state: Path) -> tuple[str, str]:
    """(the application's script with the state file's path filled in, the id of that text). The id changes
    with the script, which is how a running application learns that the checkout holds a newer one."""
    text = Path(__file__).with_name("badge.js").read_text(encoding="utf-8")
    text = text.replace("__STATE__", json.dumps(str(state))[1:-1])
    build = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    return text.replace("__BUILD__", build), build


def is_herdr(command: str) -> bool:
    """True for a command line whose program is herdr."""
    return os.path.basename(command.split(" ", 1)[0]) == "herdr"


def terminal(rows: list[tuple[int, int, str, str]]) -> dict:
    """The application a Herdr client runs in: {pid, app, tty}, from tools.tty_processes(). {} when no client
    is attached in a terminal application of this machine (a client over SSH, or inside another multiplexer)."""
    table = {r[0]: r for r in rows}
    for pid, ppid, tty, command in sorted(rows):
        if tty.startswith("?") or not is_herdr(command):
            continue
        up, seen = ppid, set()
        while up in table and up not in seen:
            seen.add(up)
            _, above, _, cmd = table[up]
            if is_herdr(cmd):   # a herdr command run in one of Herdr's own panes, not a client
                break
            if INSIDE_APP in cmd:
                return {"pid": up, "app": cmd[: cmd.index(INSIDE_APP) + 4], "tty": "/dev/" + tty}
            up = above
    return {}


def starter(cfg: dict) -> None:
    """Keep the script the application opens when no terminal shows Herdr: it starts Herdr in [notify] badge_dir
    (empty: the home folder), in a window with the profile of [notify] badge_profile, and leaves a shell there when Herdr ends. Written only when it changes."""
    herdr = tools.find_bin("herdr", cfg["herdr_bin"], tools.HERDR_FALLBACKS, env="HERDR_BIN_PATH")
    if not herdr:
        return
    folder = Path(cfg["notify"]["badge_dir"] or "~").expanduser()
    # Apple's Terminal opens a *.command file with its default profile, which need not be the one of the
    # windows you start Herdr in by hand: give the window the profile named in the config, or the one of the
    # windows Terminal opens when it starts.
    profile = cfg["notify"]["badge_profile"]
    wanted = "settings set (item 2 of a)" if profile else "startup settings"
    look = " ".join("-e " + shlex.quote(line) for line in (
        "on run a", 'tell application "Terminal"', "repeat with w in windows", "repeat with t in tabs of w",
        f"if tty of t is (item 1 of a) then set current settings of t to {wanted}",
        "end repeat", "end repeat", "end tell", "end run"))
    text = ("#!/bin/sh\n"
            "# Written by agentsoneq: a click on its Dock icon runs this when no terminal shows Herdr.\n"
            f"cd {shlex.quote(str(folder))} 2>/dev/null || cd\n"
            f'[ "$TERM_PROGRAM" = Apple_Terminal ] && /usr/bin/osascript {look} "$(tty)" {shlex.quote(profile)} >/dev/null 2>&1\n'
            "clear\n"
            f"{shlex.quote(herdr)}\n"
            'exec "${SHELL:-/bin/sh}" -l\n')
    path = store.private_dir() / STARTER
    try:
        if path.read_text(encoding="utf-8") == text and os.access(path, os.X_OK):
            return
    except OSError:
        pass
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def plan(d: dict, on: bool, count: int, build: str, now: float, running: bool) -> bool:
    """Put what the application reads into d, the content of the state file. True when the application has to
    be started: it is wanted, not running, and was not started a moment ago by another heartbeat."""
    d.update(on=on, count=count, at=now, build=build)
    if not on or running or now - d.get("launched", 0) < RELAUNCH:
        return False
    d["launched"] = now
    return True


def running() -> bool:
    """True while the application is alive: the pid it wrote down is a process started from its bundle."""
    pid = store.read_json("badge-helper.json").get("pid")
    return isinstance(pid, int) and f"/{APP}/" in tools.process_command(pid)


def start(text: str, build: str) -> None:
    """Build the application when the checkout's script is not the one it was built from, then start it: hidden,
    and without taking the keyboard from the application in front."""
    d = store.private_dir()
    app = d / APP
    if store.read_json(STATE).get("built") != build or not app.exists():
        src = d / "badge-source.js"
        src.write_text(text, encoding="utf-8")
        if not tools.build_applet(src, app):
            return
        store.update_json(STATE, lambda s: s.update(built=build))
    tools.open_hidden(app)


def native_app() -> Path | None:
    """Where AgentsOneQ.app is installed; None when it is not."""
    return next((p for p in (Path(x).expanduser() for x in NATIVE) if p.is_dir()), None)


def native_state(cfg: dict, count: int, now: float) -> dict:
    """What AgentsOneQ.app reads: the count for its icon, and how to start Herdr in its window."""
    herdr = tools.find_bin("herdr", cfg["herdr_bin"], tools.HERDR_FALLBACKS, env="HERDR_BIN_PATH")
    return {"count": count, "at": now, "herdr": herdr or "herdr", "profile": cfg["notify"]["badge_profile"]}


def update(cfg: dict, count: int, now: float | None = None) -> None:
    """The heartbeat's part: write the number of agents that need you where the application reads it, and start
    the application when it is wanted and not running. With the badge turned off, tell a running one to quit."""
    if sys.platform != "darwin":
        return
    now = now or time.time()
    native = native_app()
    if native:
        store.update_json(NATIVE_STATE, lambda d: (d.clear(), d.update(native_state(cfg, count, now))))
    on = bool(cfg["notify"]["badge"]) and not native   # the app has the count on its own icon
    before = store.read_json(STATE)
    if not on and not before.get("on"):
        return
    if on:
        starter(cfg)
    text, build = source(store.private_dir() / STATE)
    alive = running()
    seen = terminal(tools.tty_processes()) if on and now - before.get("looked", 0) > LOOK else None

    def write(d: dict) -> bool:
        if seen is not None:
            for k in ("pid", "app", "tty"):
                d.pop(k, None)
            d.update(seen, looked=now)
        return plan(d, on, count, build, now, alive)

    if store.update_json(STATE, write):
        start(text, build)

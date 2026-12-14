"""The interactive part: one curses app with two views, the board and the project tree (Tab switches)."""
from __future__ import annotations

import curses
import locale
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import agentinfo
from . import config as cfgmod
from . import demo as demomod
from . import marks as marksmod
from . import theme as thememod
from . import tick as tickmod
from .board import Board
from .collect import HerdrUnavailable, State, collect
from .tools import Herdr, system_opener, vcs_status
from .tree import Tree
from .util import plain

# Color pairs: 1 red, 2 green, 3 yellow, 4 blue, 5 magenta, 6 cyan.
TICK_MS = 200  # how often the loop checks for a new State from the worker
AGENT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")

HELP = """\
BOTH VIEWS
  Tab          next view (or click the menu on the first line)
  Enter/click  jump to the agent (tree: also open file, focus project)
  i            inspect: the agent's hooks, MCP servers, skills, subagents, permissions
  a            answer: see the agent's screen and press its dialog keys from here
  p            send a prompt to the agent now
  +            queue a prompt: sent automatically when the agent is free
  -            clear the agent's queue
  m            mark / unmark "waiting for a background job"
  v            the agent's recent pane output; tree: whole file
  n            new agent in the selected project (name, then first task)
  O            open a project: pick it from the config or pick a folder (menu: + Open project)
  s            statistics: who worked, who waited for you, and how long
  r            refresh now
  ?            this help
  q / Esc      close (not in --stay mode)

BOARD
  arrows       move between cards
  f            cycle the group/project filter (or click the top row)

TREE
  ↑↓ j k       move        PgUp PgDn Home End
  → ← Space    unfold / fold (or click ▸)
  /            search rows and file names; / then Enter = next match
  e  t  o      open file in a split / a new tab / the system viewer
  y            copy path
  .            show or hide hidden files

MARKS ON CARDS
  ⚠ same file       this agent and another one both changed the file recently
  ⚠ shared folder   another active agent works in the same directory
  🔒 N              paths this agent has reserved (agentsoneq claim)
  ⏭ N queued        prompts waiting for this agent
  done, not seen    it finished while you were elsewhere; first in its column until you look at it
  ~25 min left      the agent's own estimate (agentsoneq eta); "overdue" when it has passed
  waiting for: …    the agent left a watch (agentsoneq watch) and is prompted when it happens
  started by …      another agent started this one
  ↻ restart         a settings file changed after the agent started; it runs with the old one
  M A D ?           changed / added / deleted / untracked file (git status)
"""


# Color pairs. The colors themselves come from Herdr's theme (theme.py), never from here.
# 1-6 carry a meaning: needs you, working, waiting, folders, (spare), programs.
STATE_PAIRS = ("red", "green", "yellow", "blue", "purple", "teal")
# A project keeps its color everywhere ([projects.x] color). "white" and "plain" use the terminal's own text color.
PROJECT_COLORS = ("blue", "green", "red", "yellow", "purple", "teal", "pink", "brown", "gray", "orange")
PROJECT_PAIR = 10
BASE_PAIR = 30  # plain text on the theme's background


def project_pair(color: str) -> int:
    """Number of the curses color pair of a project color; 0 (default text) for white and plain."""
    return PROJECT_PAIR + PROJECT_COLORS.index(color) if color in PROJECT_COLORS else 0


class Page:
    """A page of text under the menu bar (statistics, help): it scrolls, the menu stays."""

    def __init__(self, app, lines):
        self.app, self.lines, self.top = app, lines, 0

    def draw(self, scr) -> None:
        """Draw the lines that fit, from self.top, and the key hints. lines() is called on every draw, so the text is current."""
        h, w = scr.getmaxyx()
        lines = self.lines()
        self.top = max(0, min(self.top, len(lines) - (h - 2)))
        for i, ln in enumerate(lines[self.top: self.top + h - 2]):
            put(scr, 1 + i, 1, ln, 0, w - 2)
        put(scr, h - 1, 0, " ↑↓ scroll" + ("" if self.app.stay else " · q close"), curses.A_DIM)

    def key(self, scr, c: int, mouse) -> bool:
        """Scroll with the arrow and page keys or the mouse wheel. Always False: a page never closes the app."""
        page = scr.getmaxyx()[0] - 4
        if mouse:
            bs = mouse[2]
            self.top += -3 if bs & curses.BUTTON4_PRESSED else 3 if bs & getattr(curses, "BUTTON5_PRESSED", 0) else 0
        else:
            self.top += {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page}.get(c, 0)
        self.top = max(self.top, 0)
        return False


MENU = [("board", "Board"), ("tree", "Projects & files"), ("agents", "Agents & skills"), ("stats", "Statistics"), ("help", "Help")]
ACTIONS = [("open", "+ Open project")]  # menu buttons that do something instead of showing a view


def put(scr, y: int, x: int, text: str, attr: int = 0, width: int | None = None) -> None:
    """addnstr that never raises: pictographs are replaced (plain), the text is cut to the window or to width, and anything
    off-screen is ignored. On the last line the last cell is left free."""
    h, w = scr.getmaxyx()
    if y < 0 or y >= h or x >= w:
        return
    n = (w - x - (1 if y == h - 1 else 0)) if width is None else min(width, w - x)
    if n <= 0:
        return
    try:
        scr.addnstr(y, x, plain(text), n, attr)
    except curses.error:
        pass


def age_of(started: float) -> str:
    """Time since an epoch timestamp: '3 min', '2 h 10 min', '1 d 4 h'."""
    m = max(int((time.time() - started) // 60), 0)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d} min" if m < 1440 else f"{m // 1440} d {m % 1440 // 60} h"


def signature(st: State) -> tuple:
    """What must trigger a repaint at once: everything except the figures of running jobs."""
    return (tuple((w.id, w.label, w.group, w.dir) for w in st.workspaces), tuple(t.id + t.label for t in st.tabs),
            tuple((c.column, c.project, c.label, c.pane, c.session, c.modified, c.queued, c.conflict,
                   c.reserved, tuple(c.same_files), c.task, tuple(c.stale), "" if c.column == "program" else c.info,
                   int((c.eta - time.time()) // 60) if c.eta else None,  # an estimate counts down by the minute
                   bool(c.unseen), c.ask, c.watching, c.parent, c.workers, c.twin)
                  for c in st.cards))


class App:
    """The curses application: the views, the menu bar, the actions on agents, and the worker thread that keeps
    the State fresh."""
    def __init__(self, cfg: dict, view: str = "board", stay: bool = False, demo: bool = False):
        self.demo = demo  # made-up agents instead of Herdr's (demo.py)
        if demo:
            cfg = demomod.config(cfg)
        self.cfg, self.stay = cfg, stay
        self.herdr = Herdr(cfg["herdr_bin"])
        self.state, self.error, self.message = State(), "", ""
        self.loaded = False
        self.views = {"board": Board(self), "tree": Tree(self), "agents": Tree(self, agents_only=True),
                      "stats": Page(self, lambda: tickmod.stats_lines(7)), "help": Page(self, lambda: HELP.splitlines())}
        self.menu: list[tuple[int, int, str]] = []  # the menu bar's buttons: (x0, x1, what)
        self.choosing = False  # a pick list is on screen: the menu's action buttons wait
        self.view = view
        self.version = 0               # bumped by the worker whenever there is something new to draw
        self.wake = threading.Event()  # ask the worker for a refresh now
        self.stop = threading.Event()
        self.vcs: dict[str, str] = {}       # absolute path -> status letter, for folders open in the tree
        self.vcs_roots: set[str] = set()    # set by the tree: which project folders are unfolded
        self._vcs_t: dict[str, float] = {}
        self._sig: tuple = ()
        self._painted = 0.0
        self._vcs_by_root: dict[str, dict[str, str]] = {}

    # -- data -----------------------------------------------------------------
    # Collecting takes a few hundred ms (many herdr calls), so it runs in a worker thread; the curses
    # loop only swaps in the finished State and never blocks on it.
    def collect_once(self) -> None:
        """One refresh: take a new State (in demo mode a made-up one), bump version when a repaint is due,
        and deliver queued prompts to agents that are free."""
        old, old_error = self.state, self.error
        if self.demo:
            self.state, self.loaded = demomod.state(self.cfg), True
            if signature(self.state) != self._sig:
                self._sig, self.version = signature(self.state), self.version + 1
            return
        try:
            self.state, self.error = collect(self.cfg, self.herdr), ""
        except HerdrUnavailable as e:  # keep showing the last state
            self.error = str(e)
        except Exception as e:  # unexpected data from herdr must not kill the UI
            self.error = f"refresh failed: {type(e).__name__}: {e}"
        # Repaint only when something changed (a repaint is a full one). A running job's CPU figure
        # changes on every refresh, so those cards count as changed at most every 30 s.
        now = time.time()
        sig = signature(self.state)
        if not self.loaded or sig != self._sig or self.error != old_error or (self.state != old and now - self._painted > 30):
            self.version += 1
            self._sig, self._painted = sig, now
        self.loaded = True
        if not self.error:
            sent = tickmod.deliver_queue(self.herdr, self.state)
            if sent:
                self.say("queued prompt sent to " + ", ".join(sent))

    def say(self, text: str) -> None:
        """Set the message line and bump version, so the loop repaints; for messages from worker threads."""
        self.message = text
        self.version += 1

    def refresh_vcs(self) -> None:
        """Run git status in the folders unfolded in the tree, each at most every 15 s, and merge the results into self.vcs."""
        if not self.cfg["vcs"]["enabled"]:
            return
        now = time.time()
        for root in set(self.vcs_roots):
            if now - self._vcs_t.get(root, 0) >= 15:
                self._vcs_t[root] = now
                self._vcs_by_root[root] = vcs_status(root)
        merged = {k: v for root in self.vcs_roots for k, v in self._vcs_by_root.get(root, {}).items()}
        if merged != self.vcs:
            self.vcs = merged
            self.version += 1

    def worker(self) -> None:
        """Thread body: collect, then refresh the VCS status, every refresh_seconds or as soon as refresh() wakes it."""
        while not self.stop.is_set():
            self.collect_once()
            try:
                self.refresh_vcs()
            except Exception:
                pass
            self.wake.wait(self.cfg["refresh_seconds"])
            self.wake.clear()

    def refresh(self) -> None:
        """Ask the worker to collect now."""
        self.wake.set()

    # -- actions shared by both views ----------------------------------------
    def focus(self, card) -> bool:
        """Jump to the card's pane, or to its workspace when it has no pane. False when there is nothing to focus."""
        if card.pane:
            tickmod.seen(tickmod.card_key(card), card.offer)  # you are going to look at it: its finished work is no longer new
            return self.herdr.focus_pane(card.pane, card.tab, card.workspace)
        if card.workspace:
            return self.herdr.focus_workspace(card.workspace)
        self.message = "this session runs outside herdr; nothing to focus"
        return False

    def toggle_mark(self, card) -> None:
        """Set or remove a hand-made background-job mark on an agent card."""
        key = card.session or card.pane
        if not key or not card.agent:
            return
        def fn(d):
            """Flip the mark stored under key."""
            if key in d:
                d.pop(key)
            else:
                d[key] = marksmod.entry("marked by hand")
        marksmod.update(fn)
        self.refresh()

    def open_file(self, path: str, how: str | None = None, workspace: str | None = None) -> bool:
        """Open a file in the editor, in a Herdr split or tab, or with the system viewer. True on success;
        on failure the reason goes to the message line."""
        how = how or self.cfg["files"]["open_with"]
        if how == "system":
            try:
                subprocess.Popen([system_opener(), path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return True
            except OSError as e:
                self.message = f"could not open: {e}"
                return False
        editor = self.cfg["files"]["editor"] or os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        # Split next to the focused pane when it belongs to the file's project; otherwise open a tab there.
        near = self.state.focused_pane
        near_ws = next((c.workspace for c in self.state.cards if c.pane and c.pane == near), None)
        workspace = workspace or near_ws or (self.state.workspaces[0].id if self.state.workspaces else None)
        if near_ws != workspace:
            near = None
        err = self.herdr.open_command(f"{editor} {shlex.quote(path)}", str(Path(path).parent), how,
                                      workspace, near, Path(path).name)
        if err:
            self.message = err
        return err is None

    def copy(self, text: str) -> None:
        """Copy text to the clipboard with the first tool that works (pbcopy, wl-copy, xclip, xsel)."""
        for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
            try:
                subprocess.run(cmd, input=text, text=True, timeout=3, check=True, capture_output=True)
                self.message = f"copied: {text}"
                return
            except (OSError, subprocess.SubprocessError):
                continue
        self.message = "no clipboard tool found (pbcopy, wl-copy, xclip, xsel)"

    def conversation(self, card) -> list[str]:
        """What the agent did and said last: the recent terminal output of its pane."""
        if card.pane:
            return self.herdr.screen(card.pane, lines=400, source="recent").splitlines() or ["(empty)"]
        return ["This card has no pane to read."]

    # -- talking to agents from here -------------------------------------------
    def ask(self, scr, label: str, page: str = "") -> str | None:
        """One-line text input. Enter accepts, Esc or a click on the menu cancels. Normally on the line above the
        key hints; with page (a title) on a screen of its own, so it cannot be overlooked."""
        text = ""
        was, self.choosing = self.choosing, True
        scr.timeout(-1)
        curses.curs_set(1)
        try:
            while True:
                h, w = scr.getmaxyx()
                y = 4 if page else h - 2
                if page:
                    scr.erase()
                    self.draw_menu(scr, w)
                    put(scr, 2, 1, page, curses.A_BOLD, w - 2)
                    put(scr, h - 1, 0, " type, then Enter · Esc cancel", curses.A_DIM)
                shown = text[-(w - len(label) - 4):]
                put(scr, y, 0, " " * (w - 1))
                put(scr, y, 1, label + " ", curses.A_BOLD)
                put(scr, y, len(label) + 2, shown)
                scr.move(y, min(len(label) + 2 + len(shown), w - 2))
                scr.refresh()
                try:
                    ch = scr.get_wch()
                except curses.error:
                    continue
                if ch in ("\n", "\r") or ch == curses.KEY_ENTER:
                    return text.strip()
                if ch == "\x1b":
                    return None
                if ch == curses.KEY_MOUSE:
                    try:
                        _, mx, my, _, bs = curses.getmouse()
                    except curses.error:
                        continue
                    if my == 0 and bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                        self.menu_click(scr, mx)
                        return None
                    continue
                if ch in ("\x7f", "\b") or ch == curses.KEY_BACKSPACE:
                    text = text[:-1]
                elif ch == "\x15":  # Ctrl+U
                    text = ""
                elif isinstance(ch, str) and ch.isprintable():
                    text += ch
        finally:
            self.choosing = was
            curses.curs_set(0)
            scr.timeout(TICK_MS)

    def send_prompt(self, scr, card) -> None:
        """Ask for a prompt and send it to the agent's pane now."""
        if not card.pane:
            self.message = "this session runs outside herdr; cannot send to it"
            return
        text = self.ask(scr, f"prompt for {card.name}:")
        if text:
            err = self.herdr.prompt(card.pane, text)
            self.message = f"not sent: {err}" if err else f"sent to {card.name}"
            self.refresh()

    def queue_prompt(self, scr, card) -> None:
        """Ask for a prompt and queue it for the agent; it is sent when the agent is free."""
        if not (card.pane and card.agent):
            self.message = "only agents in herdr panes have a queue"
            return
        text = self.ask(scr, f"queue for {card.name} (sent when it is free):")
        if text:
            n = tickmod.queue_add(card.pane, text)
            self.message = f"queued for {card.name} ({n} waiting)"
            self.refresh()

    def queue_clear(self, card) -> None:
        """Drop the prompts queued for this agent."""
        if card.pane and card.queued:
            tickmod.queue_clear(card.pane)
            self.message = f"queue of {card.name} cleared"
            self.refresh()

    def respond(self, scr, card) -> None:
        """Show the agent's live screen and pass dialog keys to it, without leaving this view."""
        if not card.pane:
            self.message = "this session runs outside herdr; nothing to answer"
            return
        keys = {curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_LEFT: "left", curses.KEY_RIGHT: "right",
                10: "enter", 13: "enter", curses.KEY_ENTER: "enter", ord("x"): "esc", ord(" "): "space"}
        note = ""
        scr.timeout(700)
        try:
            while True:
                h, w = scr.getmaxyx()
                lines = self.herdr.screen(card.pane, lines=h - 5).splitlines()[-(h - 5):]
                scr.erase()
                scr.clearok(True)
                self.draw_menu(scr, w)
                put(scr, 1, 1, f" ANSWER · {card.project} · {card.name} ", curses.A_REVERSE | curses.A_BOLD, w - 2)
                for i, ln in enumerate(lines):
                    put(scr, 3 + i, 1, ln, 0, w - 2)
                put(scr, h - 2, 1, note, curses.color_pair(3) | curses.A_BOLD, w - 2)
                put(scr, h - 1, 0, " 1-9 ↑↓←→ Enter Space are passed to the agent · x = Esc (deny/cancel) · p type a prompt"
                    " · q back", curses.A_DIM)
                scr.refresh()
                c = scr.getch()
                if c == -1:
                    continue
                if c in (ord("q"), 27):
                    return
                if c == curses.KEY_MOUSE:
                    if self.menu_mouse(scr):
                        return
                    continue
                if c == ord("p"):
                    self.send_prompt(scr, card)
                    note, self.message = self.message, ""
                    scr.timeout(700)
                    continue
                key = keys.get(c) or (chr(c) if ord("0") <= c <= ord("9") else None)
                if key:
                    err = self.herdr.send_keys(card.pane, key)
                    note = f"not sent: {err}" if err else f"sent: {key}"
        finally:
            scr.timeout(TICK_MS)
            self.refresh()

    def new_agent(self, scr, workspace, folder: str) -> None:
        """Ask for a name and a first task, then start an agent in a new tab of the workspace. The start runs in a
        thread; its outcome arrives on the message line."""
        if not workspace:
            self.message = "pick a project that is open as a herdr workspace"
            return
        name = self.ask(scr, f"new agent in {workspace.label}, name (a-z, 0-9, -):")
        if not name:
            return
        if not AGENT_NAME.fullmatch(name):
            self.message = "name must start with a letter and use only a-z, 0-9, _ and - (max 32)"
            return
        task = self.ask(scr, f"first task for {name} (empty = none):")
        if task is None:
            return
        kind = self.cfg["agents"]["default_kind"]
        self.message = f"starting {kind} agent {name} in {workspace.label}…"

        def start():
            """Start the agent and report the outcome."""
            err = self.herdr.start_agent(workspace.id, folder or workspace.dir or str(Path.home()), name, kind, task)
            self.say(err or f"agent {name} started in {workspace.label}")
            self.refresh()
        threading.Thread(target=start, daemon=True).start()

    def inspect(self, scr, card) -> None:
        """What this agent has to work with: hooks, MCP servers, skills, subagents, permissions."""
        if not card.agent or not card.cwd:
            self.message = "select an agent"
            return
        w = scr.getmaxyx()[1] - 2
        status = [ln.strip() for ln in self.herdr.screen(card.pane, lines=3).splitlines() if ln.strip()] if card.pane else []
        head = [f"{card.agent} agent in {agentinfo.short(card.cwd)}" + (f" · pane {card.pane}" if card.pane else "")
                + (f" · started {age_of(card.started)} ago" if card.started else "")]
        if status:
            head.append("status line: " + "  |  ".join(status[-2:])[: w - 14])
        if card.task:
            head.append("task: " + card.task[: w - 6])
        head.append("")
        self.pager(scr, f"{card.project} · {card.name}", agentinfo.render(agentinfo.gather(card.cwd, card.started), w, head), top=True)

    def card_key(self, scr, c: int, card) -> bool:
        """Keys that act on an agent card; shared by both views. True when the key was handled."""
        if c == ord("i"):
            self.inspect(scr, card)
        elif c == ord("a"):
            self.respond(scr, card)
        elif c == ord("p"):
            self.send_prompt(scr, card)
        elif c == ord("+"):
            self.queue_prompt(scr, card)
        elif c == ord("-"):
            self.queue_clear(card)
        elif c == ord("m"):
            self.toggle_mark(card)
        elif c == ord("v"):
            self.pager(scr, f"{card.project} · {card.name}", self.conversation(card))
        else:
            return False
        return True

    # -- full-screen text viewer ----------------------------------------------
    def pager(self, scr, title: str, lines: list[str], top: bool = False) -> None:
        """Full-screen scrolling text under the menu bar; it opens at the end unless top is set. Any key other than
        the scroll keys, or a click, closes it; a click on the menu also switches the view."""
        top = 0 if top else max(len(lines) - (scr.getmaxyx()[0] - 4), 0)
        scr.timeout(-1)
        while True:
            h, w = scr.getmaxyx()
            body = h - 4
            scr.erase()
            scr.clearok(True)
            self.draw_menu(scr, w)
            put(scr, 1, 1, f" {title} ", curses.A_REVERSE | curses.A_BOLD, w - 2)
            for i, ln in enumerate(lines[top: top + body]):
                put(scr, 3 + i, 1, ln, 0, w - 2)
            put(scr, h - 1, 0, " ↑↓ PgUp PgDn scroll · any other key or click closes · click the menu to go there", curses.A_DIM)
            scr.refresh()
            c = scr.getch()
            if c == curses.KEY_UP:
                top = max(top - 1, 0)
            elif c == curses.KEY_DOWN:
                top = min(top + 1, max(len(lines) - body, 0))
            elif c == curses.KEY_PPAGE:
                top = max(top - body, 0)
            elif c == curses.KEY_NPAGE:
                top = min(top + body, max(len(lines) - body, 0))
            elif c == curses.KEY_MOUSE:
                try:
                    _, mx, my, _, bs = curses.getmouse()
                except curses.error:
                    continue
                if my == 0 and bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                    self.menu_click(scr, mx)
                    break
                if bs & curses.BUTTON4_PRESSED:
                    top = max(top - 3, 0)
                elif bs & getattr(curses, "BUTTON5_PRESSED", 0):
                    top = min(top + 3, max(len(lines) - body, 0))
                elif bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                    break
            else:
                break
        scr.timeout(TICK_MS)

    # -- menu bar ---------------------------------------------------------------
    def draw_menu(self, scr, w: int) -> None:
        """Draw the menu bar on the first line and remember where its buttons are (self.menu)."""
        self.menu, x = [], 1
        for what, label in MENU:
            text = f" {label} "
            if x + len(text) >= w:
                break
            on = what == self.view
            put(scr, 0, x, text, curses.A_REVERSE | curses.A_BOLD if on else curses.A_BOLD)
            self.menu.append((x, x + len(text), what))
            x += len(text) + 1
        for what, label in ACTIONS:
            text = f" {label} "
            if x + 2 + len(text) >= w:
                break
            put(scr, 0, x + 2, text, curses.A_UNDERLINE)
            self.menu.append((x + 2, x + 2 + len(text), what))
            x += len(text) + 3

    def menu_click(self, scr, mx: int) -> None:
        """Switch to the view whose menu button is at column mx, if any."""
        what = next((k for a, b, k in self.menu if a <= mx < b), None)
        if what in self.views:
            self.view = what
        elif what == "open" and not self.choosing:
            self.open_project(scr)

    def menu_mouse(self, scr) -> bool:
        """For the screens that cover a view: True when the click was on the menu bar (and went there)."""
        try:
            _, mx, my, _, bs = curses.getmouse()
        except curses.error:
            return False
        if my == 0 and bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
            self.menu_click(scr, mx)
            return True
        return False

    # -- opening a project ------------------------------------------------------
    def choose(self, scr, title: str, rows: list[str], at: int = 0, back: bool = False) -> int | None:
        """A list to pick one row from, under the menu bar: arrows and Enter, or a click. None when cancelled.
        The cursor starts on row at. With back, ← or Backspace returns -1 ("one step back")."""
        i, top = min(at, len(rows) - 1), 0
        was, self.choosing = self.choosing, True
        scr.timeout(-1)
        try:
            while True:
                h, w = scr.getmaxyx()
                scr.erase()
                self.draw_menu(scr, w)
                put(scr, 2, 1, title, curses.A_BOLD, w - 2)
                room = max(h - 6, 1)
                top = min(max(top, i - room + 1), i)
                for k, row in enumerate(rows[top:top + room]):
                    on = top + k == i
                    put(scr, 4 + k, 1, ("▌ " if on else "  ") + row, curses.A_BOLD if on else 0, w - 2)
                put(scr, h - 1, 0, " ↑↓ move · Enter or click choose" + (" · ← one level up" if back else "") + " · Esc cancel", curses.A_DIM)
                scr.refresh()
                c = scr.getch()
                if c in (27, ord("q")):
                    return None
                if c in (curses.KEY_UP, ord("k")):
                    i = max(i - 1, 0)
                elif c in (curses.KEY_DOWN, ord("j")):
                    i = min(i + 1, len(rows) - 1)
                elif c == curses.KEY_PPAGE:
                    i = max(i - room, 0)
                elif c == curses.KEY_NPAGE:
                    i = min(i + room, len(rows) - 1)
                elif c in (10, 13, curses.KEY_ENTER) or (back and c == curses.KEY_RIGHT):
                    return i
                elif back and c in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8):
                    return -1
                elif c == curses.KEY_MOUSE:
                    try:
                        _, mx, my, _, bs = curses.getmouse()
                    except curses.error:
                        continue
                    if not bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                        continue
                    if my == 0:
                        self.menu_click(scr, mx)
                        return None
                    if 0 <= my - 4 + top < len(rows) and my >= 4:
                        curses.flushinp()  # one click may arrive as two events: the second must not pick a row of the next list
                        return my - 4 + top
        finally:
            self.choosing = was
            scr.timeout(TICK_MS)

    def choose_folder(self, scr, start: Path) -> Path | bool | None:
        """Walk the folders from start and pick one. None when cancelled, False for "back to the project list"."""
        here, at = start, 0
        while True:
            try:
                subs = sorted((p for p in here.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name.lower())
            except OSError:
                subs = []
            up = [] if here == here.parent else [here.parent]
            rows = ([f"Open this folder: {agentinfo.short(here)}", "← Back to the project list"]
                    + [f"↑ Up to {agentinfo.short(p)}" for p in up] + [p.name + "/" for p in subs])
            i = self.choose(scr, "Which folder is the project in?", rows, at, back=True)
            if i is None:
                return None
            if i == 0:
                return here
            if i == 1:
                return False
            if i == -1 or (up and i == 2):  # one level up, with the cursor on the folder we came from
                if not up:
                    continue
                try:
                    sibs = sorted((p for p in up[0].iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name.lower())
                    at = sibs.index(here) + (2 if up[0] == up[0].parent else 3)
                except (OSError, ValueError):
                    at = 0
                here = up[0]
            else:
                here, at = (up + subs)[i - 2], 0

    def open_project(self, scr) -> None:
        """Menu button "+ Open project": pick a configured project or any folder, open it as a Herdr workspace with
        the right name (or go to it when it is open already), and offer to start an agent there."""
        from .collect import project_for_path
        st, cfg = self.state, self.cfg
        listed = (self.herdr("workspace", "list") or {}).get("result", {}).get("workspaces") or []
        open_now = {w.get("label"): w.get("workspace_id") for w in listed}  # asked now: the State may be seconds old
        known = [(label, cfgmod.project_settings(cfg, label).get("dir", "")) for label in cfg["projects"]]
        known = [(label, d) for label, d in known if d]
        width = max([len(label) for label, _ in known] + [8])
        rows = [f"{label:<{width}}  {'open' if label in open_now else '    '}  {agentinfo.short(d)}" for label, d in known]
        while True:
            i = self.choose(scr, "Open which project?", rows + ["Another folder…"])
            if i is None:
                return
            picked = known[i] if i < len(known) else self.choose_folder(scr, Path.home())
            if picked is not False:  # False: back to this list
                break
        if i < len(known):
            label, folder = picked
        else:
            if picked is None:
                return
            folder = str(picked)
            label = next((lb for lb, d in known if Path(d) == picked), None)
            if not label:
                label = self.ask(scr, f"project name (empty = {picked.name}):", page=f"Open {agentinfo.short(picked)}")
                if label is None:
                    return
                label = label or picked.name
        if label in open_now:  # open already: go there (n on the board starts another agent in it)
            self.herdr.act("workspace", "focus", open_now[label])
            self.message = f"{label} is open already: went there"
            return
        if not Path(folder).is_dir():
            self.message = f"folder not found: {folder}"
            return
        name = self.ask(scr, "agent name (a-z, 0-9, -; empty = no agent):", page=f"Open {label} · {agentinfo.short(folder)}")
        if name is None:
            return
        if name and not AGENT_NAME.fullmatch(name):
            self.message = "name must start with a letter and use only a-z, 0-9, _ and - (max 32)"
            return
        # Its place in the sidebar: after the last open project that comes before it in the config.
        order = list(cfg["projects"])
        before = set(order[:order.index(label)]) if label in order else None
        index = None
        if before is not None:
            index = max([n + 1 for n, w in enumerate(listed) if w.get("label") in before or w.get("label") == cfg["dock"]["label"]] + [0])
        kind = cfg["agents"]["default_kind"]
        self.message = f"opening {label}…"

        def start():
            """Create the workspace, start the agent and report the outcome."""
            ids, err = self.herdr.open_workspace(folder, label, index)
            if not err and name:
                err = self.herdr.start_agent_in(ids["pane"], ids["tab"], name, kind, folder)
            hint = "" if label in cfg["projects"] else f' (set its color under [projects."{label}"] in the config)'
            self.say(err or f"{label} opened" + (f", agent {name} started" if name else "") + hint)
            self.refresh()
        threading.Thread(target=start, daemon=True).start()

    def change_agent(self, scr, entry: dict, project_row) -> None:
        """Start an agent whose first task is to change this agent's definition (cfg agents.edit_prompt)."""
        ws = project_row.ws if project_row else None
        if not ws:
            self.message = "this project is not open as a herdr workspace"
            return
        request = self.ask(scr, f"what should change in {entry['name']}? (empty = review it and suggest):")
        if request is None:
            return
        cfg = self.cfg["agents"]
        task = cfg["edit_prompt"].format(path=entry["path"], name=entry["name"],
                                         request=request or "Review it and suggest improvements; ask me before editing.")
        name = ("edit-" + re.sub(r"[^a-z0-9_-]", "-", entry["name"].lower()))[:32]
        self.message = f"starting {name} in {ws.label}…"

        def start():
            """Start the agent and report the outcome."""
            err = self.herdr.start_agent(ws.id, ws.dir or str(Path.home()), name, cfg["default_kind"], task)
            self.say(err or f"{name} started in {ws.label}: it is working on {entry['name']}")
            self.refresh()
        threading.Thread(target=start, daemon=True).start()

    # -- main loop ------------------------------------------------------------
    def run(self, scr) -> None:
        """Set up curses (theme colors, mouse, keypad), start the worker thread and run the loop until the user quits."""
        curses.curs_set(0)
        curses.use_default_colors()
        self.apply_theme()
        curses.mousemask(curses.ALL_MOUSE_EVENTS)
        curses.mouseinterval(0)
        scr.keypad(True)
        scr.timeout(TICK_MS)
        threading.Thread(target=self.worker, daemon=True).start()
        drawn = -1
        try:
            self.loop(scr, drawn)
        finally:
            self.stop.set()
            self.wake.set()

    def draw_view(self, v, body) -> str:
        """Draw a view. A bug in one must not end the board, least of all the docked one: the error is returned for
        the message line and its traceback is kept in the state directory (board.error)."""
        try:
            v.draw(body)
            return ""
        except Exception as e:
            try:
                (marksmod.private_dir() / "board.error").write_text(traceback.format_exc())
            except OSError:
                pass
            return f"this view could not be drawn: {type(e).__name__}: {e} (traceback in board.error; other views: Tab)"

    def apply_theme(self) -> None:
        """Take the colors from Herdr's theme. Called again whenever Herdr's config file changes."""
        self.theme_stamp = thememod.stamp(self.cfg)
        _, colors = thememod.load(self.cfg)
        n = curses.COLORS
        # The theme's own background and text, so its colors are read on the background they were made
        # for whatever the terminal's is. With 8 colors there is no close match: keep the terminal's.
        # A terminal that lets programs redefine palette entries gets the theme's exact colors: each
        # color redefines the palette entry nearest to it, so a terminal that ignores the request
        # still shows the nearest color.
        exact = n >= 256 and self.cfg["theme"]["exact_colors"] and curses.can_change_color()
        taken: dict[int, str] = {}

        def color(value) -> int:
            """curses color number of a theme color. With exact colors the palette entry is redefined to the precise value;
            an entry already taken by another color is left as it is."""
            idx = thememod.curses_color(value, n)
            if exact and thememod.is_hex(value) and idx >= 16 and taken.setdefault(idx, value) == value:
                try:
                    curses.init_color(idx, *(c * 1000 // 255 for c in thememod.rgb(value)))
                except curses.error:
                    pass
            return idx

        bg = color(colors["bg"]) if n >= 256 else -1
        curses.init_pair(BASE_PAIR, color(colors["text"]) if bg != -1 else -1, bg)
        for i, name in enumerate(STATE_PAIRS):
            curses.init_pair(1 + i, color(colors[name]), bg)
        for i, name in enumerate(PROJECT_COLORS):
            curses.init_pair(PROJECT_PAIR + i, color(colors[name]), bg)

    def loop(self, scr, drawn: int) -> None:
        """The event loop: repaint when version changed or a key was pressed, then pass the key or mouse event to the
        menu bar or the current view. Returns when the user quits or a view reports it is done (not in stay mode)."""
        dirty = True
        while True:
            v = self.views[self.view]
            if thememod.stamp(self.cfg) != self.theme_stamp:  # the user changed Herdr's theme
                self.apply_theme()
                dirty = True
            if dirty or drawn != self.version:
                drawn, dirty = self.version, False
                h, w = scr.getmaxyx()
                scr.bkgd(" ", curses.color_pair(BASE_PAIR))
                scr.erase()
                # Full repaint: terminals and curses disagree on the width of some emoji (▫️, ⚙),
                # and curses' diffing then leaves stale characters behind.
                scr.clearok(True)
                self.draw_menu(scr, w)
                body = scr.derwin(h - 1, w, 1, 0)  # the views draw below the menu bar
                body.bkgdset(" ", curses.color_pair(BASE_PAIR))
                note = self.draw_view(v, body) or self.error or self.message or ("" if self.loaded else "loading…")
                if note:
                    put(scr, h - 2, 1, note, curses.color_pair(1) | curses.A_BOLD, w - 2)
                scr.refresh()
            c = scr.getch()
            if c == -1:
                continue
            dirty = True
            if c == ord("r"):
                self.refresh()
                continue
            self.message = ""
            if c == 9:  # Tab
                names = list(self.views)
                self.view = names[(names.index(self.view) + 1) % len(names)]
                continue
            if c in (ord("q"), 27) and not self.stay:
                return
            if c == ord("?"):
                self.view = "help"
                continue
            if c == ord("O"):
                self.open_project(scr)
                continue
            if c == ord("s") and self.view == "board":
                self.view = "stats"
                continue
            mouse = None
            if c == curses.KEY_MOUSE:
                try:
                    _, mx, my, _, bs = curses.getmouse()
                except curses.error:
                    continue
                if my == 0:  # the menu bar
                    if bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                        self.menu_click(scr, mx)
                    continue
                mouse = (mx, my - 1, bs)
            done = v.key(scr, c, mouse)
            if done and not self.stay:
                return


def run(cfg: dict, view: str, stay: bool, agents: bool = False, demo: bool = False) -> int:
    """Start the curses app and return the exit code. ESCDELAY is set short (unless the user set it), so Esc acts at once."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(f"agentsoneq {view} draws on the whole screen and needs a terminal: run it in a pane or a tab of its own. "
              "For plain text use `agentsoneq overview`.", file=sys.stderr)
        return 1
    locale.setlocale(locale.LC_ALL, "")
    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(App(cfg, "agents" if agents else view, stay, demo).run)
    return 0

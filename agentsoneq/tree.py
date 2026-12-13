"""Project tree view: group → project → tab → agent/program, plus each project's files."""
from __future__ import annotations

import curses
import fnmatch
import os
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path

from . import agentinfo
from . import config as cfgmod
from .collect import ICONS, Card, Workspace
from .util import age, counts_text, one_line

OTHER = "Other"
OUTSIDE = "Outside herdr"
MAX_ENTRIES = 300
PREVIEW_BYTES = 64 * 1024


@dataclass
class Row:
    """One line of the tree. key identifies it across rebuilds (selection, fold state); parent is the key of the row above it."""
    key: str
    parent: str | None
    depth: int
    kind: str          # group | project | tab | card | roster | rgroup | skill | files | dir | file | more
    text: str
    info: str = ""
    expandable: bool = False
    expanded: bool = False
    pair: int = 0
    card: Card | None = None
    ws: Workspace | None = None
    path: str | None = None
    group: str | None = None
    label: str = ""
    data: dict | None = None  # a roster entry (kind "skill")


def list_dir(path: str, hide: list[str], show_hidden: bool) -> tuple[list[tuple[str, bool, str]], int]:
    """([(name, is_dir, full path)], hidden by limit). Dirs first, then files, case-insensitive."""
    try:
        with os.scandir(path) as it:
            entries = []
            for e in it:
                if (not show_hidden and e.name.startswith(".")) or any(fnmatch.fnmatch(e.name, p) for p in hide):
                    continue
                try:
                    is_dir = e.is_dir()
                except OSError:
                    is_dir = False
                entries.append((e.name, is_dir, e.path))
    except OSError:
        return [], 0
    entries.sort(key=lambda t: (not t[1], t[0].casefold()))
    return entries[:MAX_ENTRIES], max(len(entries) - MAX_ENTRIES, 0)


def human_size(n: int) -> str:
    """A byte count as '512 B', '1.4 MB'."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def preview(path: str, width: int, lines: int) -> list[str]:
    """Size, modification time and the first lines of a text file, cut to width; a note instead for a binary or
    unreadable file."""
    try:
        st = os.stat(path)
        with open(path, "rb") as fh:
            raw = fh.read(PREVIEW_BYTES)
    except OSError as e:
        return [f"cannot read: {e.strerror}"]
    head = [f"{human_size(st.st_size)} · modified {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}", ""]
    if b"\0" in raw:
        return head + ["(binary file — o opens it with the system viewer)"]
    text = raw.decode("utf-8", errors="replace").expandtabs(4)
    return head + [ln[:width] for ln in text.splitlines()[:lines]]


class Tree:
    """The tree view: groups, projects, tabs and cards, each project's agents and skills and its files, with a detail
    pane beside it on a wide screen. With agents_only it is the Agents and skills view: projects and their rosters only."""
    def __init__(self, app, agents_only: bool = False):
        self.app = app
        self.agents_only = agents_only  # the "Agents & skills" view: projects and what their agents can do
        self.actions: list[tuple[int, int, int, str]] = []  # clickable buttons in the detail pane: (y, x0, x1, what)
        self.open: dict[str, bool] = {}
        self.sel_key: str | None = None
        self.idx = 0
        self.top = 0
        self.rows: list[Row] = []
        self.show_hidden = bool(app.cfg["files"]["show_hidden"])
        self._preview: tuple | None = None
        self.dirty_dirs: set[str] = set()
        self._roots: set[str] = set()
        self.query = ""
        self.hits: list[str] = []   # file paths matching the query that are not unfolded yet
        self.hit_i = 0
    # -- building -------------------------------------------------------------
    def is_open(self, key: str, default: bool) -> bool:
        """Whether a row is unfolded: the user's choice when there is one, else default."""
        return self.open.get(key, default)

    def build(self) -> list[Row]:
        """The rows to show, top to bottom, for the current State and fold state."""
        st, cfg = self.app.state, self.app.cfg
        rows: list[Row] = []
        # Every ancestor folder of a changed file gets a dot, so changes are visible while folded.
        self.dirty_dirs = {str(p) for f in self.app.vcs for p in Path(f).parents}
        roots: set[str] = set()
        self._roots = roots
        cards = [c for c in st.cards]
        ws_labels = {w.label for w in st.workspaces}
        grouped: dict[str, list] = {}
        for w in st.workspaces:
            grouped.setdefault(w.group or (OTHER if cfg["groups"] else ""), []).append(w)
        stray = sorted({c.project for c in cards if c.project not in ws_labels})
        if stray:
            grouped.setdefault(OUTSIDE, []).extend(stray)
        order = [g for g in cfgmod.group_order(cfg) if g in grouped]
        order += [g for g in grouped if g not in order and g not in ("", OTHER, OUTSIDE)]
        order += [g for g in ("", OTHER, OUTSIDE) if g in grouped]
        for g in order:
            members = grouped[g]
            depth = 0
            parent = None
            if g:
                gkey = f"g:{g}"
                labels = {m.label if isinstance(m, Workspace) else m for m in members}
                counts = counts_text(st.counts([c for c in cards if c.project in labels]))
                opened = self.is_open(gkey, True)
                rows.append(Row(gkey, None, 0, "group", f"{cfgmod.group_icon(cfg, g)} {g}".strip(), counts,
                                expandable=True, expanded=opened, group=g))
                if not opened:
                    continue
                depth, parent = 1, gkey
            for m in members:
                if isinstance(m, Workspace):
                    self.add_project(rows, m, m.label, depth, parent, cards)
                else:
                    self.add_project(rows, None, m, depth, parent, cards)
        return rows

    def add_project(self, rows: list[Row], ws: Workspace | None, label: str, depth: int, parent: str | None, cards) -> None:
        """Append a project row and, when it is unfolded, its tabs and cards, its agents and skills and its files node."""
        st, cfg = self.app.state, self.app.cfg
        mine = [c for c in cards if c.project == label]
        key = f"p:{ws.id}" if ws else f"x:{label}"
        attention = any(c.shown == "attention" for c in mine)
        opened = self.is_open(key, bool(ws and ws.focused) or (attention and not self.agents_only))
        icon = ws.icon if ws else cfg["default_icon"]
        from .app import project_pair
        rows.append(Row(key, parent, depth, "project", f"{icon} {label}", counts_text(st.counts(mine)),
                        expandable=True, expanded=opened, ws=ws, label=label, pair=project_pair(ws.color) if ws else 0))
        if not opened:
            return
        d = depth + 1
        if self.agents_only:
            folder = ws.dir if ws else next((c.cwd for c in mine if c.cwd), "")
            if folder and os.path.isdir(folder):
                self.add_roster(rows, folder, key, d)
            return
        if ws:
            for t in [t for t in st.tabs if t.workspace == ws.id]:
                panes = [c for c in mine if c.tab == t.id]
                if len(panes) == 1:
                    self.add_card(rows, panes[0], key, d, t.label)
                elif panes:
                    tkey = f"t:{t.id}"
                    topen = self.is_open(tkey, any(c.shown == "attention" for c in panes))
                    rows.append(Row(tkey, key, d, "tab", f"▭ {t.label}", f"{len(panes)} panes · "
                                    + counts_text(st.counts(panes)), expandable=True, expanded=topen))
                    if topen:
                        for c in panes:
                            self.add_card(rows, c, tkey, d + 1, None)
        for c in mine:
            if not c.tab and c.column == "program":
                self.add_card(rows, c, key, d, None)
        folder = ws.dir if ws else next((c.cwd for c in mine if c.cwd), "")
        if folder and os.path.isdir(folder):
            self.add_roster(rows, folder, key, d)
            fkey = f"f:{folder}"
            fopen = self.is_open(fkey, False)
            short = folder.replace(str(Path.home()), "~", 1)
            changed = folder in self.dirty_dirs
            rows.append(Row(fkey, key, d, "files", "📁 files", short + (" •" if changed else ""), expandable=True,
                            expanded=fopen, path=folder))
            if fopen:
                self._roots.add(folder)
                self.add_dir(rows, folder, fkey, d + 1)

    def add_roster(self, rows: list[Row], folder: str, parent: str, depth: int) -> None:
        """The agents this project defines (subagents and skills), grouped by where they come from."""
        items = agentinfo.roster(folder)
        if not items:
            return
        akey = f"a:{folder}"
        aopen = self.is_open(akey, self.agents_only)
        rows.append(Row(akey, parent, depth, "roster", "agents & skills", f"{len(items)} defined", expandable=True,
                        expanded=aopen, path=folder))
        if not aopen:
            return
        here = agentinfo.short(folder)
        groups: dict[tuple, list[dict]] = {}
        for m in items:
            groups.setdefault((m["kind"], m["from"]), []).append(m)
        for (kind, src), members in groups.items():
            where = "this project" if src == here else "yours, in every project" if src == "user" else f"shared from {src}"
            gkey = f"as:{folder}:{kind}:{src}"
            gopen = self.is_open(gkey, src == here)
            rows.append(Row(gkey, akey, depth + 1, "rgroup", f"{kind}s · {where}", str(len(members)), expandable=True,
                            expanded=gopen, path=folder))
            if gopen:
                for m in members:
                    rows.append(Row(f"s:{m['path']}", gkey, depth + 2, "skill", m["name"], one_line(m["description"])[:90],
                                    path=m["path"], data=m))

    def add_card(self, rows: list[Row], c: Card, parent: str, depth: int, tab_label: str | None) -> None:
        """Append the row of one card, its warnings in front of the info text."""
        name = c.label if not tab_label or c.name == tab_label else f"{tab_label} · {c.label}"
        pair = {"attention": 1, "working": 2, "idle": 3, "program": 6}.get(c.shown, 0)
        info = one_line(c.info)
        if c.column == "idle" and c.modified:
            info = f"done {age(c.modified)} ago · {info}"
        if c.parent:
            info = f"started by {c.parent} · {info}"
        if c.unseen:
            info = f"new, not seen yet · {info}"
        if c.same_files:
            info = f"⚠ same file: {c.same_files[0][0]} ↔ {c.same_files[0][1]} · {info}"
        elif c.conflict:
            info = f"⚠ shared folder · {info}"
        if c.queued:
            info = f"⏭ {c.queued} queued · {info}"
        if c.stale:
            info = f"↻ restart · {info}"
        rows.append(Row(f"c:{f'pid{c.pid}' if c.pid else c.pane or c.session or c.name}", parent, depth, "card", f"{ICONS[c.shown]} {name}", info,
                        pair=pair, card=c))

    def add_dir(self, rows: list[Row], path: str, parent: str, depth: int) -> None:
        """Append the entries of a folder, going into the unfolded subfolders. Changed files carry their VCS letter,
        folders with changes a dot."""
        cfg = self.app.cfg["files"]
        entries, more = list_dir(path, cfg["hide"], self.show_hidden)
        if not entries and not more:
            rows.append(Row(f"e:{path}", parent, depth, "more", "(empty)"))
        vcs = self.app.vcs
        for name, is_dir, full in entries:
            if is_dir:
                k = f"d:{full}"
                op = self.is_open(k, False)
                changed = full in vcs or full in self.dirty_dirs
                rows.append(Row(k, parent, depth, "dir", f"{name}/", "•" if changed else "", expandable=True,
                                expanded=op, path=full, pair=3 if changed else 0))
                if op:
                    self.add_dir(rows, full, k, depth + 1)
            else:
                mark = vcs.get(full, "")
                rows.append(Row(f"F:{full}", parent, depth, "file", name, mark, path=full, pair=3 if mark else 0))
        if more:
            rows.append(Row(f"m:{path}", parent, depth, "more", f"… {more} more (open the folder with o)", path=path))

    # -- drawing --------------------------------------------------------------
    def draw(self, scr) -> None:
        """Rebuild the rows and draw them, keeping the selection on the same row; from 110 columns up the detail pane too."""
        from .app import put
        h, w = scr.getmaxyx()
        self.rows = self.build()
        if self._roots != self.app.vcs_roots:  # tell the worker which folders to run git status in
            self.app.vcs_roots = self._roots
            self.app.refresh()
        if self.sel_key:
            self.idx = next((i for i, r in enumerate(self.rows) if r.key == self.sel_key), self.idx)
        self.idx = max(0, min(self.idx, len(self.rows) - 1))
        self.sel_key = self.rows[self.idx].key if self.rows else None
        split = w >= 110
        tw = int(w * 0.55) if split else w
        body_top, body_h = 2, h - 4
        if self.idx < self.top:
            self.top = self.idx
        elif self.idx >= self.top + body_h:
            self.top = self.idx - body_h + 1
        st = self.app.state
        if self.agents_only:
            put(scr, 0, 1, "What each project's agents can do. Click one to read about it; the buttons on the right open or change it.",
                curses.A_DIM, w - 2)
        else:
            put(scr, 0, 1, counts_text(st.counts()), curses.A_DIM, w - 2)
        for i, r in enumerate(self.rows[self.top: self.top + body_h]):
            y = body_top + i
            sel = (self.top + i) == self.idx
            arrow = ("▾ " if r.expanded else "▸ ") if r.expandable else "  "
            left = "  " * r.depth + arrow + r.text
            attr = curses.A_BOLD if r.kind in ("group", "project") else 0
            if r.kind == "dir":
                attr |= curses.color_pair(4)
            if r.pair:
                attr |= curses.color_pair(r.pair)
            if sel:
                attr |= curses.A_REVERSE
            put(scr, y, 0, left.ljust(tw - 1) if sel else left, attr, tw - 1)
            if r.info and len(left) + 3 < tw - 1:
                put(scr, y, len(left) + 3, r.info, curses.A_DIM | (curses.A_REVERSE if sel else 0), tw - len(left) - 4)
        if split and self.rows:
            for y in range(body_top, h - 2):
                put(scr, y, tw, "│", curses.A_DIM)
            lines = self.detail(self.rows[self.idx], w - tw - 3, body_h)[:body_h]
            for i, ln in enumerate(lines):
                put(scr, body_top + i, tw + 2, ln, curses.A_BOLD if i == 0 else 0, w - tw - 3)
            self.actions = []
            if self.rows[self.idx].kind == "skill":  # buttons: no key to remember
                y, x = body_top + min(len(lines) + 1, body_h - 1), tw + 2
                for what, label in (("open", "Open its code"), ("change", f"Change it with {self.app.cfg['agents']['edit_label']}")):
                    text = f" {label} "
                    put(scr, y, x, text, curses.A_REVERSE | curses.A_BOLD)
                    self.actions.append((y, x, x + len(text), what))
                    x += len(text) + 2
        hidden = "hide" if self.show_hidden else "show"
        if self.agents_only:
            put(scr, h - 1, 0, " click or ↑↓ choose · ←→ fold · Enter open its code · c change it · / search"
                + ("" if self.app.stay else " · q close"), curses.A_DIM)
            return
        put(scr, h - 1, 0, f" Enter open/focus · ←→ fold · / search · e edit · o system open · a answer · p prompt · + queue"
            f" · n new agent · . {hidden} hidden · ? help" + ("" if self.app.stay else " · q close"), curses.A_DIM)

    def detail(self, r: Row, width: int, height: int) -> list[str]:
        """Lines of the detail pane for a row: a card's facts, what a skill does, a file preview, a folder listing,
        or a summary of a project or group."""
        st = self.app.state
        wrap = lambda s: textwrap.wrap(s, width) or [""]
        if r.kind == "card" and r.card:
            c = r.card
            out = [r.text, ""]
            out += [f"status   {c.column}", f"project  {c.project}"]
            if c.pane:
                out.append(f"pane     {c.pane}")
            if c.agent:
                out.append(f"agent    {c.agent}")
            if c.cwd:
                out.append(f"folder   {c.cwd.replace(str(Path.home()), '~', 1)}")
            if c.modified:
                out.append(f"active   {age(c.modified)} ago")
            out.append("")
            if c.task:
                out += ["task:"] + wrap(c.task) + [""]
            if c.reserved:
                out += [f"🔒 holds {c.reserved} reserved path(s)", ""]
            if c.same_files:
                out += ["⚠ changed by two agents recently:"] + [f"  {f} ↔ {who}" for f, who in c.same_files] + [""]
            if c.info:
                out += wrap(one_line(c.info)) + [""]
            if c.last_msg and one_line(c.last_msg) != one_line(c.info):
                out += ["last message:"] + wrap(one_line(c.last_msg))
            return out
        if r.kind == "skill" and r.data:
            return agentinfo.explain(r.data, width)
        if r.kind in ("roster", "rgroup"):
            mine = [x for x in self.rows if x.kind == "skill" and (r.kind == "roster" or x.parent == r.key)]
            out = [r.text, "What this project's agents can be asked to do. Unfold a group, pick one to read about it.", ""]
            return out + [f"{x.text}  —  {x.info}"[:width] for x in mine[: height - 3]]
        if r.kind == "file" and r.path:
            key = (r.path, width, height)
            try:
                key += (os.stat(r.path).st_mtime,)
            except OSError:
                pass
            if not self._preview or self._preview[0] != key:
                self._preview = (key, [Path(r.path).name, *preview(r.path, width, height)])
            return self._preview[1]
        if r.kind in ("dir", "files") and r.path:
            entries, more = list_dir(r.path, self.app.cfg["files"]["hide"], self.show_hidden)
            out = [r.path.replace(str(Path.home()), "~", 1), f"{len(entries) + more} entries", ""]
            return out + [("📁 " if d else "   ") + n for n, d, _ in entries[: height - 3]]
        if r.kind == "project":
            mine = [c for c in st.cards if c.project == r.label]
            out = [r.text, ""]
            if r.ws:
                out.append(f"folder   {r.ws.dir.replace(str(Path.home()), '~', 1) or '?'}")
                out.append(f"space    {r.ws.id}" + (f" · group {r.ws.group}" if r.ws.group else ""))
            out.append("")
            for c in sorted(mine, key=lambda c: ("attention", "working", "idle", "program", "shell").index(c.shown)):
                if c.column != "shell":
                    out.append(f"{ICONS[c.shown]} {c.label}  —  {one_line(c.info)}"[:width])
            return out
        if r.kind == "group":
            out = [r.text, ""]
            for x in self.rows:
                if x.kind == "project" and x.parent == r.key:
                    out.append(f"{x.text}   {x.info}")
            return out
        return [r.text]

    # -- input ----------------------------------------------------------------
    def toggle(self, r: Row, value: bool | None = None) -> None:
        """Fold or unfold a row (or set it to value); it takes effect at the next build."""
        if r.expandable:
            self.open[r.key] = (not r.expanded) if value is None else value

    def activate(self, scr, r: Row) -> bool:
        """Enter or a click on a row: focus the card or the workspace, open the file, else fold or unfold. True when
        something was focused or opened."""
        app = self.app
        if r.kind == "card" and r.card:
            return app.focus(r.card)
        if r.kind == "project":
            if r.ws:
                return app.herdr.focus_workspace(r.ws.id)
            self.toggle(r)
            return False
        if r.kind in ("file", "skill") and r.path:
            return app.open_file(r.path, workspace=self.project_ws(r))
        self.toggle(r)
        return False

    def project_ws(self, r: Row) -> str | None:
        """Workspace id of the project a row belongs to (walks up the parents)."""
        by_key = {x.key: x for x in self.rows}
        while r is not None:
            if r.kind == "project":
                return r.ws.id if r.ws else None
            r = by_key.get(r.parent) if r.parent else None
        return None

    def key(self, scr, c: int, mouse) -> bool:
        """Handle a key or a mouse event. True when something was focused or opened, which closes the view unless it runs
        with --stay."""
        if not self.rows:
            return False
        h = scr.getmaxyx()[0] - 1  # the menu bar takes the first line
        r = self.rows[self.idx]
        if mouse:
            mx, my, bs = mouse
            if bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                for y, x0, x1, what in self.actions:
                    if my == y and x0 <= mx < x1 and r.kind == "skill":
                        if what == "open":
                            return self.activate(scr, r)
                        self.app.change_agent(scr, r.data, self.project_row(r))
                        return False
            if bs & curses.BUTTON4_PRESSED:
                self.move(-3)
            elif bs & getattr(curses, "BUTTON5_PRESSED", 0):
                self.move(3)
            elif bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                i = self.top + my - 2
                if 0 <= i < len(self.rows) and 2 <= my < h - 2:
                    hit = self.rows[i]
                    on_arrow = hit.expandable and mx < 2 * hit.depth + 2
                    if i == self.idx or on_arrow:
                        self.select(i)
                        if on_arrow:
                            self.toggle(hit)
                            return False
                        return self.activate(scr, hit)
                    self.select(i)
            return False
        if c in (curses.KEY_UP, ord("k")):
            self.move(-1)
        elif c in (curses.KEY_DOWN, ord("j")):
            self.move(1)
        elif c == curses.KEY_PPAGE:
            self.move(-(h - 4))
        elif c == curses.KEY_NPAGE:
            self.move(h - 4)
        elif c == curses.KEY_HOME:
            self.select(0)
        elif c == curses.KEY_END:
            self.select(len(self.rows) - 1)
        elif c in (curses.KEY_RIGHT, ord("l")):
            if r.expandable and not r.expanded:
                self.toggle(r, True)
            elif r.expandable:
                self.move(1)
        elif c in (curses.KEY_LEFT, ord("h")):
            if r.expandable and r.expanded:
                self.toggle(r, False)
            elif r.parent:
                self.select(next((i for i, x in enumerate(self.rows) if x.key == r.parent), self.idx))
        elif c == ord(" "):
            self.toggle(r)
        elif c in (10, 13, curses.KEY_ENTER):
            return self.activate(scr, r)
        elif c == ord("c") and r.kind == "skill":
            self.app.change_agent(scr, r.data, self.project_row(r))
        elif c == ord("e") and r.kind in ("file", "skill"):
            return self.app.open_file(r.path, how="split", workspace=self.project_ws(r))
        elif c == ord("t") and r.kind in ("file", "skill"):
            return self.app.open_file(r.path, how="tab", workspace=self.project_ws(r))
        elif c == ord("o") and r.path:
            self.app.open_file(r.path, how="system")
        elif c == ord("y"):
            path = r.path or (r.card.cwd if r.card else "") or (r.ws.dir if r.ws else "")
            if path:
                self.app.copy(path)
        elif c == ord("."):
            self.show_hidden = not self.show_hidden
        elif c == ord("/"):
            self.search(scr)
        elif c == ord("n"):
            ws = self.project_row(r)
            folder = r.path if r.kind == "dir" else str(Path(r.path).parent) if r.kind == "file" else ""
            self.app.new_agent(scr, ws.ws if ws else None, folder)
        elif c == ord("v") and r.kind == "file" and r.path:
            self.app.pager(scr, r.path.replace(str(Path.home()), "~", 1), preview(r.path, 10_000, 100_000), top=True)
        elif r.card:
            self.app.card_key(scr, c, r.card)
        return False

    def project_row(self, r: Row | None) -> Row | None:
        """The project row a row belongs to (walks up the parents); None when there is none."""
        by_key = {x.key: x for x in self.rows}
        while r is not None and r.kind != "project":
            r = by_key.get(r.parent) if r.parent else None
        return r

    # -- search -----------------------------------------------------------------
    def search(self, scr) -> None:
        """Jump to the next row or file whose name contains the query. Empty input repeats the last query."""
        q = self.app.ask(scr, f"search{f' [{self.query}]' if self.query else ''}:")
        if q is None:
            return
        fresh = bool(q) and q.casefold() != self.query.casefold()
        self.query = q or self.query
        if not self.query:
            return
        needle = self.query.casefold()
        # 1. rows already on screen, after the cursor
        for i in range(self.idx + 1, len(self.rows)):
            if needle in self.rows[i].text.casefold():
                self.select(i)
                return
        # 2. files that are still folded away: walk the project folders once per query
        if fresh or not self.hits:
            self.hits, self.hit_i = self.find_files(needle), 0
        shown = {r.path for r in self.rows if r.path}
        while self.hit_i < len(self.hits):
            path = self.hits[self.hit_i]
            self.hit_i += 1
            if path not in shown:
                self.reveal(path)
                return
        self.hit_i = 0
        first = next((i for i, r in enumerate(self.rows) if needle in r.text.casefold()), None)
        if first is not None:
            self.select(first)  # wrapped around
            self.app.message = "search wrapped to the top"
        else:
            self.app.message = f"nothing matches “{self.query}”"

    def find_files(self, needle: str, limit: int = 200, budget: float = 2.0) -> list[str]:
        """Paths in the project folders whose name contains needle (hidden entries skipped); stops at limit hits or
        after budget seconds."""
        hide, out, deadline = self.app.cfg["files"]["hide"], [], time.time() + budget
        for w in self.app.state.workspaces:
            if not w.dir or not os.path.isdir(w.dir):
                continue
            for base, dirs, files in os.walk(w.dir):
                keep = lambda n: (self.show_hidden or not n.startswith(".")) and not any(fnmatch.fnmatch(n, p) for p in hide)
                dirs[:] = sorted(d for d in dirs if keep(d))
                out += [os.path.join(base, n) for n in sorted(dirs + files) if keep(n) and needle in n.casefold()]
                if len(out) >= limit or time.time() > deadline:
                    return out[:limit]
        return out

    def reveal(self, path: str) -> None:
        """Unfold the project, its files node and every folder down to path, then select it."""
        ws = max((w for w in self.app.state.workspaces if w.dir and (path == w.dir or path.startswith(w.dir + os.sep))),
                 key=lambda w: len(w.dir), default=None)
        if not ws:
            return
        if ws.group or self.app.cfg["groups"]:
            self.open[f"g:{ws.group or OTHER}"] = True
        self.open[f"p:{ws.id}"] = True
        self.open[f"f:{ws.dir}"] = True
        p = Path(path).parent
        while str(p) != ws.dir and len(str(p)) > len(ws.dir):
            self.open[f"d:{p}"] = True
            p = p.parent
        self.sel_key = f"d:{path}" if os.path.isdir(path) else f"F:{path}"

    def move(self, d: int) -> None:
        """Move the selection by d rows."""
        self.select(self.idx + d)

    def select(self, i: int) -> None:
        """Select row i, clamped to the list."""
        if self.rows:
            self.idx = max(0, min(i, len(self.rows) - 1))
            self.sel_key = self.rows[self.idx].key

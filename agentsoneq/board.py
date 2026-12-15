"""Kanban view: NEEDS YOU | WORKING | DONE | PROGRAMS."""
from __future__ import annotations

import curses
import time

from . import config as cfgmod
from .util import age, one_line, time_left

# A click this soon after the cards moved may be aimed at what was there before: it only selects.
SETTLE_SECONDS = 1.0

COLUMNS = [("attention", "NEEDS YOU", 1), ("working", "WORKING", 2), ("idle", "DONE", 3),
           ("program", "PROGRAMS", 6)]


class Board:
    """The kanban view: one column per state, cards sorted by project, and a row of group and project filter buttons."""
    def __init__(self, app):
        self.app = app
        self.x = self.y = 0
        self.filter: tuple[str, str] | None = None  # ("group", name) | ("project", label)
        self.buttons: list[tuple[int, int, tuple | None]] = []
        self.cards: list[tuple] = []
        self.cols: dict[str, list] = {}
        self.layout: tuple = ()      # which card is where, as last drawn
        self.moved_at = 0.0          # when that last changed (time.monotonic)

    def filters(self) -> list[tuple[tuple | None, str]]:
        """The filter buttons: All, then the groups and the projects that have cards: [(filter, label)]."""
        st, cfg = self.app.state, self.app.cfg
        present = {c.project for c in st.cards if c.column != "shell"}
        groups = {w.group for w in st.workspaces if w.label in present and w.group}
        out: list[tuple[tuple | None, str]] = [(None, "All")]
        out += [(("group", g), f"{cfgmod.group_icon(cfg, g)} {g}".strip()) for g in cfgmod.group_order(cfg) if g in groups]
        icons = {w.label: w.icon for w in st.workspaces}
        order = [w.label for w in st.workspaces] + sorted(present - {w.label for w in st.workspaces})
        out += [(("project", p), f"{icons.get(p, cfg['default_icon'])} {p}") for p in order if p in present]
        return out

    def visible(self) -> list:
        """The cards that pass the current filter."""
        st = self.app.state
        if self.filter is None:
            return st.cards
        kind, val = self.filter
        if kind == "project":
            return [c for c in st.cards if c.project == val]
        labels = {w.label for w in st.workspaces if w.group == val}
        return [c for c in st.cards if c.project in labels]

    def draw(self, scr) -> None:
        """Draw the filter row and the columns; remember where buttons and cards are, for mouse clicks."""
        from .app import project_pair, put
        app, st = self.app, self.app.state
        h, w = scr.getmaxyx()
        icons = {ws.label: ws.icon for ws in st.workspaces}
        tint = {ws.label: curses.color_pair(project_pair(ws.color)) for ws in st.workspaces}  # a project keeps its color
        order = {ws.label: ws.number for ws in st.workspaces}
        cards = self.visible()
        self.cols = {k: sorted((c for c in cards if c.shown == k), key=lambda c: (bool(c.unseen), order.get(c.project, 999), c.project, c.name))  # what blocks an agent first, then unread messages
                     for k, _, _ in COLUMNS}
        width = max(w // len(COLUMNS), 20)
        self.x = min(self.x, len(COLUMNS) - 1)
        self.y = min(self.y, max(len(self.cols[COLUMNS[self.x][0]]) - 1, 0))
        # Row 0: filter buttons.
        self.buttons, px = [], 1
        for f, label in self.filters():
            text = f" {label} "
            n = len(text)
            if px + n >= w:
                break
            color = tint.get(f[1], 0) if f and f[0] == "project" else 0
            put(scr, 0, px, text, color | (curses.A_REVERSE | curses.A_BOLD if f == self.filter else curses.A_UNDERLINE))
            self.buttons.append((px, px + n, f))
            px += n + 1
        self.cards = []
        for i, (k, title, pair) in enumerate(COLUMNS):
            x0 = i * width
            put(scr, 1, x0, f" {title} — {len(self.cols[k])}", curses.color_pair(pair) | curses.A_BOLD | curses.A_REVERSE, width - 1)
            line = 3
            for j, c in enumerate(self.cols[k]):
                if line + 3 >= h - 2:
                    put(scr, line, x0, f"   … {len(self.cols[k]) - j} more", curses.A_DIM, width - 1)
                    break
                # The selected card keeps the window's background: a bar at its left edge marks it.
                if i == self.x and j == self.y:
                    for row in range(3):
                        put(scr, line + row, x0, "▌", curses.A_BOLD | tint.get(c.project, 0))
                put(scr, line, x0 + 1, f"{icons.get(c.project, app.cfg['default_icon'])} {c.project} · {c.label}", curses.A_BOLD | tint.get(c.project, 0), width - 2)
                meta = []
                if c.eta:
                    meta.append(time_left(c.eta, time.time()))
                if c.modified:
                    meta.append(f"done {age(c.modified)} ago" if k == "idle" else f"last active {age(c.modified)} ago")
                if c.same_files:
                    f, who = c.same_files[0]
                    meta.insert(0, f"⚠ same file: {f} ↔ {who}" + (f" +{len(c.same_files) - 1}" if len(c.same_files) > 1 else ""))
                elif c.conflict:
                    meta.insert(0, "⚠ shared folder")
                if c.twin:
                    meta.insert(0, f"⚠ same conversation as {c.twin}")
                if c.no_hooks and not c.stale:
                    meta.insert(0, "no hooks: read from its screen")
                if c.stale:
                    meta.insert(0, "↻ restart to load new settings")
                if c.reserved:
                    meta.insert(0, f"🔒 {c.reserved}")
                if c.queued:
                    meta.insert(0, f"⏭ {c.queued} queued")
                if c.unseen:
                    meta.insert(0, "new, not seen yet" + (" · job still running" if c.column == "working" else ""))  # in front of everything: this is what is new
                if c.parent:
                    meta.append(f"started by {c.parent}")
                if c.workers:
                    meta.append(f"{c.workers} started by it")
                if meta:
                    put(scr, line + 1, x0, "   ⏱ " + " · ".join(meta), 0, width - 1)
                put(scr, line + 2, x0, f"   {one_line(c.info) or ' '}", curses.A_DIM, width - 1)
                self.cards.append((x0, x0 + width, line, line + 3, i, j, c))
                line += 4
        layout = tuple((x0, y0, c.pane or c.session or c.name) for x0, _, y0, _, _, _, c in self.cards)
        if layout != self.layout:  # a card came, went or moved: a click on its old place must not open another one
            self.layout, self.moved_at = layout, time.monotonic()
        put(scr, h - 1, 0, " Enter open · i agent info · a answer · p prompt · + queue · n new agent · O open project · v conversation · m mark · f filter"
            " · Tab next view" + ("" if self.app.stay else " · q close"), curses.A_DIM)

    def selected(self):
        """The card under the cursor, or None."""
        col = self.cols.get(COLUMNS[self.x][0], [])
        return col[self.y] if self.y < len(col) else None

    def key(self, scr, c: int, mouse) -> bool:
        """Handle a key or a mouse click. True when an agent was focused, which closes the board unless it runs with --stay."""
        app = self.app
        if mouse:
            mx, my, bs = mouse
            if not bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                return False
            if my == 0:
                for a, b, f in self.buttons:
                    if a <= mx < b:
                        self.filter, self.x, self.y = f, 0, 0
                return False
            for x0, x1, y0, y1, i, j, card in self.cards:
                if x0 <= mx < x1 and y0 <= my < y1:
                    self.x, self.y = i, j
                    if time.monotonic() - self.moved_at < SETTLE_SECONDS:
                        app.message = (f"The cards moved as you clicked: {card.project} · {card.label} is selected. "
                                       "Click it again or press Enter to open it.")
                        return False
                    return app.focus(card)
            return False
        card = self.selected()
        if c == curses.KEY_LEFT:
            self.x = max(self.x - 1, 0)
        elif c == curses.KEY_RIGHT:
            self.x = min(self.x + 1, len(COLUMNS) - 1)
        elif c == curses.KEY_UP:
            self.y = max(self.y - 1, 0)
        elif c == curses.KEY_DOWN:
            self.y += 1
        elif c == ord("f"):
            fs = [f for f, _ in self.filters()]
            self.filter = fs[(fs.index(self.filter) + 1) % len(fs)] if self.filter in fs else None
            self.x = self.y = 0
        elif c in (10, 13, curses.KEY_ENTER) and card:
            return app.focus(card)
        elif c == ord("n"):
            # In the selected card's project, else in the filtered project, else in the focused workspace.
            st = app.state
            label = card.project if card else (self.filter[1] if self.filter and self.filter[0] == "project" else None)
            ws = next((w for w in st.workspaces if w.label == label), None) or next((w for w in st.workspaces if w.focused), None)
            app.new_agent(scr, ws, ws.dir if ws else "")
        elif card:
            app.card_key(scr, c, card)
        return False

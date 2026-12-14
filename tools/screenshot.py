#!/usr/bin/env python3
"""Make the README screenshots from made-up data: python3 tools/screenshot.py [theme ...]

Two pictures per theme: the board, and an agent at work beside the project tree.

The board is the real program (`agentsoneq board --demo`, run in tmux and read back with its
colors). Herdr's own parts, the sidebar and the tab bar, are drawn here from the same demo data and
the same theme colors, the way Herdr shows the $aoq_* tokens with the rows from the README.
In the second picture the project tree (`agentsoneq tree --demo`) and the notice about the other
agent's edit (worked out by agentsoneq.merge) are the program's own; the session around them is made up.
Writes docs/screenshot-<theme>.svg and docs/screenshot-work-<theme>.svg, and a .png of each when
rsvg-convert is installed. Needs tmux.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agentsoneq import config as cfgmod, demo, merge, sidebar, theme  # noqa: E402

COLS, ROWS, SIDE = 136, 33, 26          # the board's pane, and the sidebar's width in cells
TREE = 46                               # the project tree's pane in the second picture
CW, CH, FONT = 8.43, 19, 14             # cell size and font size in px (Menlo's advance is 0.602 em)
BASIC = ["#000000", "#cd0000", "#00cd00", "#cdcd00", "#0000ee", "#cd00cd", "#00cdcd", "#e5e5e5",
         "#7f7f7f", "#ff0000", "#00ff00", "#ffff00", "#5c5cff", "#ff00ff", "#00ffff", "#ffffff"]


def xterm(n: int, exact: dict | None = None) -> str:
    if exact and n in exact:  # a palette entry the board redefined to the theme's exact color
        return exact[n]
    if n < 16:
        return BASIC[n]
    if n < 232:
        n -= 16
        steps = (0, 95, 135, 175, 215, 255)
        return "#%02x%02x%02x" % (steps[n // 36], steps[n // 6 % 6], steps[n % 6])
    return "#%02x%02x%02x" % ((8 + 10 * (n - 232),) * 3)


def wide(ch: str) -> bool:
    return 0x1F150 <= ord(ch) <= 0x1F169  # the circled-letter project icons take two cells


class Grid:
    """Rows of cells: (char, fg, bg, bold, dim, underline). A wide char is followed by a None cell."""

    def __init__(self, cols: int, rows: int, fg: str, bg: str):
        self.cols, self.rows, self.fg, self.bg = cols, rows, fg, bg
        self.cells = [[(" ", fg, bg, False, False, False) for _ in range(cols)] for _ in range(rows)]

    def put(self, y: int, x: int, text: str, fg=None, bg=None, bold=False, dim=False, underline=False) -> int:
        for ch in text:
            if x >= self.cols or y >= self.rows:
                break
            keep = self.cells[y][x][2] if self.cells[y][x] else self.bg
            self.cells[y][x] = (ch, fg or self.fg, bg or keep, bold, dim, underline)
            x += 1
            if wide(ch) and x < self.cols:
                self.cells[y][x] = None
                x += 1
        return x

    def fill(self, y: int, x0: int, x1: int, bg: str) -> None:
        for x in range(x0, min(x1, self.cols)):
            c = self.cells[y][x]
            if c:
                self.cells[y][x] = (c[0], c[1], bg, *c[3:])

    def blit(self, other: "Grid", y0: int, x0: int) -> None:
        for y, row in enumerate(other.cells):
            self.cells[y0 + y][x0:x0 + other.cols] = row


def parse_ansi(text: str, cols: int, rows: int, fg0: str, bg0: str, exact: dict | None = None) -> Grid:
    g = Grid(cols, rows, fg0, bg0)
    for y, line in enumerate(text.split("\n")[:rows]):
        fg, bg, bold, dim, ul, rev, x = fg0, bg0, False, False, False, False, 0
        for part in re.split(r"(\x1b\[[0-9;]*m)", line):
            if part.startswith("\x1b["):
                codes = [int(c or 0) for c in part[2:-1].split(";")]
                i = 0
                while i < len(codes):
                    c = codes[i]
                    if c == 0:
                        fg, bg, bold, dim, ul, rev = fg0, bg0, False, False, False, False
                    elif c == 1: bold = True
                    elif c == 2: dim = True
                    elif c == 4: ul = True
                    elif c == 7: rev = True
                    elif c == 22: bold = dim = False
                    elif c == 24: ul = False
                    elif c == 27: rev = False
                    elif c == 39: fg = fg0
                    elif c == 49: bg = bg0
                    elif c in (38, 48) and codes[i + 1:i + 2] == [5]:
                        if c == 38: fg = xterm(codes[i + 2], exact)
                        else: bg = xterm(codes[i + 2], exact)
                        i += 2
                    elif 30 <= c <= 37: fg = BASIC[c - 30]
                    elif 90 <= c <= 97: fg = BASIC[c - 82]
                    elif 40 <= c <= 47: bg = BASIC[c - 40]
                    i += 1
            elif part:
                a, b = (bg, fg) if rev else (fg, bg)
                x = g.put(y, x, part, a, b, bold, dim, ul)
    return g


def capture(theme_name: str, view: str = "board", cols: int = COLS, keys: tuple = ()) -> str:
    """Run a demo view in tmux under the given Herdr theme and return the screen with its colors."""
    with tempfile.TemporaryDirectory() as d:
        Path(d, "herdr.toml").write_text(f'[theme]\nname = "{theme_name}"\n')
        Path(d, "commons.toml").write_text(f'[theme]\nherdr_config = "{d}/herdr.toml"\n')
        name = f"hk-shot-{os.getpid()}"
        cmd = f"{sys.executable} -m agentsoneq {view} --demo --stay"
        subprocess.run(["tmux", "new-session", "-d", "-s", name, "-x", str(cols), "-y", str(ROWS), "-c", str(ROOT),
                        "-e", f"AGENTSONEQ_CONFIG={d}/commons.toml", "-e", "TERM=xterm-256color", cmd], check=True)
        try:
            time.sleep(4)
            if keys:
                subprocess.run(["tmux", "send-keys", "-t", name, *keys], check=True)
                time.sleep(1)
            return subprocess.run(["tmux", "capture-pane", "-t", name, "-p", "-e"], check=True, capture_output=True, text=True).stdout
        finally:
            subprocess.run(["tmux", "kill-session", "-t", name], capture_output=True)


def chrome(theme_name: str, board: Grid) -> Grid:
    """The whole Herdr window: tab bar on top, sidebar on the left, the board's pane in the rest."""
    _, colors = theme.palette(f'[theme]\nname = "{theme_name}"')
    r = theme.roles(colors)
    text, bg, muted, sub = r["text"], r["bg"], r["muted"], r["bar"]
    active = bg  # with `active_row_bg = "…"  # agentsoneq` in Herdr's [theme.custom]: no block behind the focused row
    g = Grid(SIDE + 1 + COLS, ROWS + 1, text, bg)
    g.blit(board, 1, SIDE + 1)
    cfg = demo.config(cfgmod.load(Path("/nonexistent")))
    st = demo.state(cfg)
    n = st.counts()
    # tab bar: Herdr draws the command's output in overlay1 (here kept in step with the theme, see README)
    g.put(0, SIDE + 1, " 1 ", bg, r["accent"], bold=True)
    g.put(0, SIDE + 5, "+", sub)
    right = f"‼ {n['attention']} NEED YOU · {n['working']} working · {n['idle']} done   16:43 "
    g.put(0, g.cols - len(right), right, sub)
    # spaces
    g.put(0, 1, "spaces", sub, bold=True)
    for y in range(2, 6):
        g.fill(y, 0, SIDE, active)
    x = g.put(2, 1, "🅐 AGENTS", r["orange"], bold=True)
    x = g.put(2, x, " · ", muted)
    g.put(2, x, "QUEUE", bold=True)

    def numbers(y: int, x: int, counts: dict, zeros: bool) -> None:
        first = True
        for key, role in (("attention", "red"), ("working", "green"), ("idle", "yellow")):
            if counts[key] or zeros:
                if not first:
                    x = g.put(y, x, " · ", muted)
                x, first = g.put(y, x, str(counts[key]), r[role], bold=True), False

    numbers(3, 3, n, True)
    g.put(4, 3, "─" * 15, muted)
    y = 6
    for w in st.workspaces:
        g.put(y, 1, f"{w.icon} {w.label}", r[w.color], bold=True)   # $aoq_space_<color>
        x = g.put(y + 1, 3, w.group)
        mine = st.counts([c for c in st.cards if c.workspace == w.id])
        if any(mine.values()):
            numbers(y + 1, g.put(y + 1, x, " · ", muted), mine, False)
        y += 2
    g.put(y + 1, 1, "new", sub)
    g.put(y + 1, SIDE - 5, "menu", sub)
    g.put(y + 2, 0, "─" * SIDE, muted)
    # agents
    g.put(y + 3, 1, "agents", sub, bold=True)
    g.put(y + 3, SIDE - 9, "priority", sub, bold=True)
    y += 5
    colors_by_project = {w.label: r[w.color] for w in st.workspaces}
    icons_by_project = {w.label: w.icon for w in st.workspaces}
    order = {"attention": 0, "working": 1, "idle": 2}
    clip = lambda s, width: s if len(s) <= width else s[:width - 1] + "…"  # noqa: E731
    for c in sorted((c for c in st.cards if c.column in order), key=lambda c: order[c.column]):
        if y + 3 >= g.rows:
            break
        status = sidebar.status_text(c)
        role = next(v for k, v in theme.STATUS_ROLE.items() if status.startswith(k))
        # the four agent rows of docs/REFERENCE.md: $aoq_agent_<color>, $aoq_task, $aoq_status, $aoq_msg
        g.put(y, 1, clip(f"{icons_by_project[c.project]} {c.who}", SIDE - 2), colors_by_project[c.project], bold=True)
        g.put(y + 1, 3, clip(c.task_name, SIDE - 4))
        g.put(y + 2, 3, clip(status, SIDE - 4), r[role], bold=True)
        g.put(y + 3, 3, clip(c.last_msg, SIDE - 4), muted)
        y += 4
    return g


BASE = """def open_session(user):
    token = issue(user)
    store(user, token)
    return token


def refresh(token):
    if expired(token):
        return issue(token.user)
    return token
"""


def session(theme_name: str, tree: Grid) -> Grid:
    """An agent's pane with the project tree beside it. The agent's own lines are made up; the notice
    is what agentsoneq.hooks tells an agent whose edit lands in a file another agent just changed."""
    _, colors = theme.palette(f'[theme]\nname = "{theme_name}"')
    r = theme.roles(colors)
    width = COLS - TREE - 1
    g = Grid(COLS, ROWS, r["text"], r["bg"])
    g.blit(tree, 0, width + 1)
    for y in range(ROWS):
        g.put(y, width, "│", r["muted"])
    theirs = BASE.replace("    token = issue(user)\n", "    limits.check(user)\n    token = issue(user)\n")
    old, new = "        return issue(token.user)", "        return TokenService.refresh(token)"
    verdict, why = merge.analyze_edit(BASE, theirs, old, new, False)
    assert verdict == "compatible", verdict
    notice = ("[agentsoneq] Agent rate-limits changed session.py 2 min ago while working on: “Add per-user rate "
              f"limits”. Checked: {why}. Your edit is applied on top of their version. If your change and theirs "
              "contradict each other, tell the user.")
    y = 1

    def say(text: str, fg=None, indent: int = 1, mark: str = "", mark_fg=None, bold: bool = False) -> None:
        nonlocal y
        words, line, first = text.split(" "), "", True
        lines = []
        for w in words:
            if line and len(line) + 1 + len(w) > width - indent - 3:
                lines.append(line)
                line = w
            else:
                line = f"{line} {w}" if line else w
        lines.append(line)
        for ln in lines:
            if first and mark:
                g.put(y, indent, mark, mark_fg or fg, bold=True)
            g.put(y, indent + 2, ln, fg, bold=bold)
            y, first = y + 1, False

    say("Move token refresh into its own service.", mark=">", mark_fg=r["accent"], bold=True)
    y += 1
    say("Read api/session.py", mark="●", mark_fg=r["green"])
    say("Edit api/session.py", mark="●", mark_fg=r["green"])
    say(notice, r["orange"], indent=3, mark="⎿", mark_fg=r["muted"])
    say("Their change:", r["muted"], indent=3)
    for ln in merge.their_diff(BASE, theirs, "session.py").split("\n"):
        fg = r["green"] if ln.startswith("+") and not ln.startswith("+++") else r["red"] if ln.startswith("-") and not ln.startswith("---") else r["muted"]
        g.put(y, 5, ln[:width - 6], fg)
        y += 1
    y += 1
    say("Both changes are in session.py now: the rate-limit check that rate-limits added to open_session(), "
        "and refresh() calling the new TokenService. They do not touch each other. Running the tests.",
        mark="●", mark_fg=r["text"])
    y += 1
    say("Bash pytest tests/api/test_session.py", mark="●", mark_fg=r["green"])
    say("14 passed in 2.31s", r["muted"], indent=3, mark="⎿", mark_fg=r["muted"])
    g.put(ROWS - 3, 0, "─" * width, r["muted"])
    g.put(ROWS - 2, 1, ">", r["accent"], bold=True)
    g.put(ROWS - 1, 0, "─" * width, r["muted"])
    return g


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg(g: Grid, title: str = "herdr") -> str:
    """The grid as a terminal window: title bar, rounded corners, a soft shadow; transparent around it."""
    w, h = round(g.cols * CW), g.rows * CH
    pad, bar, m = 10, 30, 24  # inner padding, title bar height, margin for the shadow
    ww, wh = w + 2 * pad, h + bar + pad
    dark = sum(theme.rgb(g.bg)) < 384
    edge, chrome_bg = ("#00000066", theme.mix(g.bg, "#000000", 0.25)) if dark else ("#00000026", theme.mix(g.bg, "#000000", 0.07))
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{ww + 2 * m}" height="{wh + 2 * m}" viewBox="0 0 {ww + 2 * m} {wh + 2 * m}" '
           f'font-family="Menlo, DejaVu Sans Mono, Consolas, monospace" font-size="{FONT}">',
           '<defs><filter id="shadow" x="-10%" y="-10%" width="120%" height="130%">'
           '<feGaussianBlur in="SourceAlpha" stdDeviation="9"/><feOffset dy="6"/>'
           '<feComponentTransfer><feFuncA type="linear" slope="0.35"/></feComponentTransfer>'
           '<feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
           f'<clipPath id="win"><rect width="{ww}" height="{wh}" rx="10"/></clipPath></defs>',
           f'<g transform="translate({m},{m})">',
           f'<rect width="{ww}" height="{wh}" rx="10" fill="{g.bg}" stroke="{edge}" filter="url(#shadow)"/>',
           '<g clip-path="url(#win)">',
           f'<rect width="{ww}" height="{bar}" fill="{chrome_bg}"/>',
           *(f'<circle cx="{20 + 20 * i}" cy="{bar / 2}" r="6" fill="{c}"/>' for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840"))),
           f'<text x="{ww / 2}" y="{bar / 2 + 4.5}" text-anchor="middle" font-family="Helvetica, Arial, sans-serif" font-size="13" '
           f'fill="{g.fg}" opacity="0.7">{esc(title)}</text>',
           f'<g transform="translate({pad},{bar})">']
    for y, row in enumerate(g.cells):
        x = 0
        while x < g.cols:  # backgrounds, one rect per run
            c = row[x]
            x1 = x + 1
            while x1 < g.cols and (row[x1] is None or (c and row[x1][2] == c[2])):
                x1 += 1
            if c and c[2] != g.bg:
                out.append(f'<rect x="{x * CW:.2f}" y="{y * CH}" width="{(x1 - x) * CW + 0.5:.2f}" height="{CH}" fill="{c[2]}"/>')
            x = x1
        base = y * CH + CH * 0.72
        x = 0
        while x < g.cols:  # text, one element per run of the same style, every glyph on its cell
            c = row[x]
            if not c or c[0] == " ":
                x += 1
                continue
            if wide(c[0]):  # project icon: a filled circle with the letter cut out in the background color
                cx, cy = (x + 0.95) * CW, y * CH + CH * 0.5
                out.append(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{CH * 0.37:.2f}" fill="{c[1]}"/>'
                           f'<text x="{cx:.2f}" y="{cy + 3.9:.2f}" text-anchor="middle" font-size="11" font-weight="bold" '
                           f'font-family="Helvetica, Arial, sans-serif" fill="{c[2]}">{chr(ord("A") + ord(c[0]) - 0x1F150)}</text>')
                x += 2
                continue
            # one element per word: a renderer then cannot drift off the grid across spaces
            style, x0, chars = c[1:], x, []
            while x < g.cols and row[x] and row[x][1:] == style and row[x][0] != " " and not wide(row[x][0]):
                chars.append(row[x][0])
                x += 1
            fg, _, bold, dim, ul = style
            attrs = f' fill="{fg}"' + (' font-weight="bold"' if bold else "") + (' opacity="0.6"' if dim else "")
            out.append(f'<text x="{x0 * CW:.2f}" y="{base:.2f}"{attrs}>{esc("".join(chars))}</text>')
            if ul:
                out.append(f'<rect x="{x0 * CW:.2f}" y="{y * CH + CH - 2}" width="{(x - x0) * CW:.2f}" height="1" fill="{fg}"/>')
    out.append(f'<rect x="{(SIDE + 0.5) * CW:.2f}" y="0" width="1" height="{h}" fill="{g.cells[1][SIDE - 1][1]}" opacity="0.5"/>')  # sidebar edge
    out.append("</g></g></g></svg>")
    return "\n".join(out)


def main(names: list[str]) -> int:
    if not shutil.which("tmux"):
        print("tmux is needed to run the board", file=sys.stderr)
        return 1
    (ROOT / "docs").mkdir(exist_ok=True)
    for name in names or ["one-dark"]:
        _, colors = theme.palette(f'[theme]\nname = "{name}"')
        # tmux reports palette numbers; the board redefined these to the theme's exact colors (app.apply_theme)
        r = theme.roles(colors)
        exact: dict = {}
        for value in [r["bg"], r["text"], *(r[k] for k in ("red", "green", "yellow", "blue", "purple", "teal", "pink", "brown", "gray", "orange"))]:
            if theme.is_hex(value):
                exact.setdefault(theme.xterm256(value), value)
        board = parse_ansi(capture(name), COLS, ROWS, colors["text"], colors["panel_bg"], exact)
        tree = parse_ansi(capture(name, "tree", TREE, ("Down", "Right")), TREE, ROWS, colors["text"], colors["panel_bg"], exact)
        for stem, pane in ((f"screenshot-{name}", board), (f"screenshot-work-{name}", session(name, tree))):
            path = ROOT / "docs" / f"{stem}.svg"
            path.write_text(svg(chrome(name, pane)), encoding="utf-8")
            print(path)
            if shutil.which("rsvg-convert"):
                png = path.with_suffix(".png")
                subprocess.run(["rsvg-convert", "-z", "2", "-o", str(png), str(path)], check=True)
                print(png)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

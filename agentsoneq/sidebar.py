"""Tokens for Herdr's own sidebar and tab bar.

Herdr's sidebar is drawn by Herdr; a program can only fill $tokens in its rows. Pane tokens
(aoq_icon, aoq_agent, aoq_task, aoq_status, aoq_msg) go to agent rows, workspace tokens (aoq_icon,
aoq_group, aoq_counts) to space rows. They expire after ttl, so a stopped counter leaves
no stale text behind.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import config as cfgmod
from .collect import State
from .tools import Herdr
from .util import age, counts_text, one_line, time_left

TTL_MS = 45000
# Herdr colors a token, not a value. So what should take the project's color is reported in the token
# of that color: the project's icon and who is working (Card.who) in "aoq_agent_<color>", the project's icon in
# "aoq_mark_<color>", its icon and name in "aoq_space_<color>" ("…_plain" for a project without a color).
# A row lists all of them, each with its fg; empty ones take no room.
NAMES = [*cfgmod.COLORS, "plain"]


# Pictographs, with their variation selectors and joiners: the sidebar rows are plain text.
PICTURES = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2460-\u27BF\u2900-\u297F\u2B00-\u2BFF\uFE0F\u200D]+ *")


def status_text(card) -> str:
    """A card's state in a few words, for the aoq_status token."""
    if card.unseen:
        return "new · " + ("background job, " if card.column == "working" else "done, ") + "not seen yet"
    if card.column == "attention":
        return "decision pending" if card.dialog else "asked you a question" if card.question else "needs you"
    if card.column == "working":
        if card.eta:  # the agent's own estimate says more than the name of the tool it is using
            return ("background job" if "⏳" in card.info else "working") + " · " + time_left(card.eta, time.time())
        return "background job" if "⏳" in card.info else "working" + (f" · {card.info[:14]}" if card.info else "")
    a = age(card.modified)
    return "done" + (f" · {a} ago" if a else "")


def report(cfg: dict, herdr: Herdr, st: State) -> None:
    """Report the tokens of every agent pane, every workspace and the board's own workspace to Herdr, in parallel."""
    jobs = []
    icons = {w.label: w.icon for w in st.workspaces}
    colors = {w.label: w.color for w in st.workspaces}
    blank = lambda kind: dict.fromkeys(f"aoq_{kind}_{n}" for n in NAMES)  # reports from one source are merged
    for c in st.cards:
        if c.pane and c.column in ("attention", "working", "idle"):
            icon = icons.get(c.project, cfg["default_icon"])
            jobs.append((herdr.pane_meta, c.pane, {
                **blank("agent"), f"aoq_agent_{colors.get(c.project, 'plain')}": f"{icon} {c.who}".strip(),
                "aoq_icon": icon,
                "aoq_agent": c.who,
                "aoq_task": c.task_name or None,
                "aoq_status": status_text(c),
                "aoq_msg": PICTURES.sub("", one_line(c.ask or c.last_msg))[:70] or "—"}))
    def numbers(counts: dict, zeros: bool = False) -> dict:
        """One token per column, so each can have its color: aoq_n_attention, _working, _idle."""
        return {f"aoq_n_{k}": str(n) if n or zeros else None for k, n in counts.items()}

    for w in st.workspaces:
        mine = [c for c in st.cards if c.workspace == w.id]
        g = w.group
        jobs.append((herdr.workspace_meta, w.id, {
            **blank("mark"), f"aoq_mark_{w.color}": w.icon,
            **blank("space"), f"aoq_space_{w.color}": f"{w.icon} {w.label}".strip(),
            "aoq_icon": w.icon,
            "aoq_group": (f"{cfgmod.group_icon(cfg, g)} {g}".strip() if g else "—"),
            "aoq_counts": counts_text(st.counts(mine)) or "—", **numbers(st.counts(mine))}))
    for wid in st.dock:  # the board's own row: a marker to style, and the totals
        jobs.append((herdr.workspace_meta, wid, {
            "aoq_dock": cfg["dock"]["marker"], "aoq_dock_name": cfg["dock"]["label"], "aoq_counts": counts_text(st.counts(), zeros=True),
            **numbers(st.counts(), zeros=True),
            # A blank that is not whitespace (so it is not trimmed away): put "$aoq_gap" on a row of
            # its own to get an empty line under the board's workspace only.
            "aoq_gap": "\u2800", "aoq_rule": cfg["dock"]["rule"],
            # In case this workspace was reported as an ordinary project before it became the dock.
            "aoq_icon": None, "aoq_group": None}))
    # Herdr takes at most 16 tokens in one report.
    jobs = [(fn, target, dict(list(tokens.items())[i:i + 16])) for fn, target, tokens in jobs for i in range(0, len(tokens), 16)]
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(lambda j: j[0](j[1], j[2], TTL_MS), jobs))

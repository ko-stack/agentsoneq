"""Work done on every tab-bar tick (`agentsoneq bar`), so it happens while the board is closed:
notifications on state changes, time accounting, and delivery of queued prompts."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from . import marks as store
from .collect import Card, State
from .tools import Herdr, system_notify
from .util import one_line, span

AGENT_COLUMNS = ("attention", "working", "idle")
MAX_STEP = 60.0   # a longer gap between ticks means the counter was not running; do not count it
KEEP_DAYS = 30


def card_key(c: Card) -> str | None:
    """Key of a card in the tick and statistics files: its pane id, else its session id."""
    return c.pane or c.session


# -- queue ---------------------------------------------------------------------
def queue_add(pane: str, text: str) -> int:
    """Append a prompt to the pane's queue. Returns how many are waiting now."""
    return store.update_json("queue.json", lambda d: len(d.setdefault(pane, []).__iadd__([text])))


def queue_clear(pane: str) -> None:
    """Drop the pane's queue."""
    store.update_json("queue.json", lambda d: d.pop(pane, None))


def deliver_queue(herdr: Herdr, st: State) -> list[str]:
    """Send the next queued prompt to every agent that is free. Returns what was sent (for messages)."""
    queue = store.read_json("queue.json")
    if not queue:
        return []
    sent = []
    agent_panes = {c.pane for c in st.cards if c.pane and c.agent}
    gone = [p for p in queue if p not in agent_panes]
    if gone:  # the agent's pane is closed: its queue has nobody to go to
        store.update_json("queue.json", lambda d: [d.pop(p, None) for p in gone])
    for c in st.cards:
        if not (c.pane and c.column == "idle" and not c.dialog and queue.get(c.pane)):
            continue
        def take(d, pane=c.pane):
            """Remove and return the pane's first queued prompt; None when there is none."""
            items = d.get(pane) or []
            text = items.pop(0) if items else None
            if not items:
                d.pop(pane, None)
            return text
        text = store.update_json("queue.json", take)  # taken under the lock: never sent twice
        if text is None:
            continue
        err = herdr.prompt(c.pane, text)
        if err:  # put it back at the front and try again on the next tick
            store.update_json("queue.json", lambda d, pane=c.pane, t=text: d.setdefault(pane, []).insert(0, t))
        else:
            sent.append(f"{c.project} · {c.name}")
    return sent


def seen(key: str | None, offer: bool = False) -> None:
    """You looked at this agent (jumped to it from the board): its finished work is no longer new, and an offer
    it ended with has been read."""
    if key and (offer or key in (store.read_json("tick.json").get("unseen") or {})):
        def fn(d):
            (d.get("unseen") or {}).pop(key, None)
            if offer:
                d.setdefault("offers_read", {})[key] = time.time()
        store.update_json("tick.json", fn)


# -- watches -------------------------------------------------------------------
# An agent that waits for something outside itself (a file to appear, a process to end, a command to
# succeed) leaves a watch and stops. The heartbeat checks the condition without any model and, when it
# holds, queues the agent's follow-up prompt. Cheaper and more reliable than an agent that polls.
WATCH_KINDS = ("file", "gone", "pid", "cmd")
MAX_CMD_PROBES = 3   # shell probes per tick: the heartbeat has a timeout of its own
PROBE_TIMEOUT = 4


def watch_add(pane: str, kind: str, arg: str, prompt: str, every: float, hours: float, cwd: str = "") -> str:
    """Store a watch. Returns its id."""
    now = time.time()
    what = {"file": f"file {arg}", "gone": f"{arg} to disappear", "pid": f"pid {arg} to exit", "cmd": f"`{arg}`"}[kind]

    def fn(d):
        d["n"] = int(d.get("n", 0)) + 1
        d.setdefault("items", {})[str(d["n"])] = {"pane": pane, "kind": kind, "arg": arg, "what": what, "prompt": prompt,
                                                   "every": max(float(every), 10.0), "until": now + hours * 3600,
                                                   "last": 0.0, "cwd": cwd, "t": now}
        return str(d["n"])
    return store.update_json("watches.json", fn)


def watch_holds(w: dict) -> bool:
    """Is the watched condition true now? A probe that fails or times out counts as not yet."""
    kind, arg = w["kind"], w["arg"]
    try:
        if kind == "file":
            return os.path.exists(arg)
        if kind == "gone":
            return not os.path.exists(arg)
        if kind == "pid":
            try:
                os.kill(int(arg), 0)
                return False
            except ProcessLookupError:
                return True
            except PermissionError:  # alive, somebody else's
                return False
        return subprocess.run(arg, shell=True, cwd=w.get("cwd") or None, timeout=PROBE_TIMEOUT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def tab_names(st) -> list[tuple[str, str]]:
    """Tabs Herdr named with a bare number, whose agent works under a skill: [(tab id, new name)]. The name is the
    skill, with -2, -3… when the workspace already has a tab called that."""
    out = []
    taken: dict[str, set[str]] = {}
    for t in st.tabs:
        taken.setdefault(t.workspace, set()).add(t.label.lower())
    for c in st.cards:
        if not (c.agent and c.tab and c.skill and c.name.isdigit()):
            continue
        used, name, n = taken.setdefault(c.workspace or "", set()), c.skill, 2
        while name.lower() in used:
            name, n = f"{c.skill}-{n}", n + 1
        used.add(name.lower())
        out.append((c.tab, name))
    return out


def name_tabs(herdr, st) -> None:
    """Give numbered agent tabs the name of the agent's skill (see tab_names)."""
    for tab, name in tab_names(st):
        herdr.act("tab", "rename", tab, name)


def dock_command(view: str) -> str:
    """The shell command that runs the board (or the tree) in the pane of its own workspace."""
    launcher = Path(__file__).resolve().parent.parent / "bin" / "agentsoneq"
    exe = str(launcher) if launcher.exists() else "agentsoneq"
    return f"clear; '{exe}' {view} --stay"


def restore_dock(herdr: Herdr, st: State) -> list[str]:
    """Start the board again in its workspace after a restart of Herdr's server: Herdr brings the workspace
    back with a bare shell in it. Once per shell, so a board you closed yourself stays closed. Returns the
    panes it was started in."""
    if not st.dock_panes:
        return []
    saved = store.read_json("dock.json")
    known, shells, started = saved.get("shells") or {}, {}, []
    for pane in st.dock_panes:
        info = herdr.process_info(pane) or {}
        shell = info.get("shell_pid")
        if not shell:
            continue
        shells[pane] = shell
        if known.get(pane) == shell:
            continue
        if all(f.get("pid") == shell for f in info.get("foreground_processes") or []):   # nothing runs in it
            if herdr.act("pane", "run", pane, dock_command(saved.get("view") or "board")) is None:
                started.append(pane)
    if shells != known:
        store.update_json("dock.json", lambda d: d.update(shells=shells))
    return started


def run_watches(herdr: Herdr, st: State) -> list[str]:
    """Check the watches that are due; queue the prompt of each one whose condition holds. Returns what fired."""
    items = store.read_json("watches.json").get("items") or {}
    if not items:
        return []
    now, panes = time.time(), {c.pane: c for c in st.cards if c.pane and c.agent}
    fired, gone, checked, probes = [], [], [], 0
    for wid, w in items.items():
        if w["pane"] not in panes or now > w["until"]:
            gone.append(wid)
            continue
        if now - w.get("last", 0) < w["every"]:
            continue
        if w["kind"] == "cmd":
            if probes >= MAX_CMD_PROBES:
                continue
            probes += 1
        checked.append(wid)
        if watch_holds(w):
            fired.append(wid)
    if fired or gone or checked:
        def fn(d):
            for wid in fired + gone:
                d.get("items", {}).pop(wid, None)
            for wid in checked:
                if wid in d.get("items", {}):
                    d["items"][wid]["last"] = now
        store.update_json("watches.json", fn)
    out = []
    for wid in fired:
        w, c = items[wid], panes[items[wid]["pane"]]
        queue_add(w["pane"], w["prompt"] or f"What you were waiting for has happened: {w['what']}. Continue.")
        herdr.notify(f"{c.project} · {c.name}: {w['what']}", "the agent is being told", "none")
        out.append(f"{c.name}: {w['what']}")
    return out


# -- questions with a default ---------------------------------------------------
# An agent that asks with `--default` says what it will do when no answer comes. When the time it named is up
# and it has stopped, the heartbeat tells it to go ahead. Your answer, any time before, withdraws the question.
GO_AHEAD = ("[agentsoneq] Your question got no answer in {wait}: “{text}” Go ahead with the default you named: "
            "“{default}”. Say in your report that you went ahead on the default.")


def ask_defaults(cfg: dict, herdr: Herdr, st: State) -> list[str]:
    """Tell every agent whose question with a default is past its time to go ahead with that default. Only an
    agent in a Herdr pane that has stopped and has no dialog on its screen. Returns the names of those told."""
    if not cfg["ask"]["act_on_default"]:
        return []
    now, out = time.time(), []
    for c in st.cards:
        if not (c.pane and c.agent and c.ask_default and c.ask_due and c.ask_waits and now >= c.ask_due):
            continue

        def take(d, keys=(c.session, c.pane)):
            """Remove and return (key, question), under the lock so that it is never sent twice; None when it is gone."""
            return next(((k, d.pop(k)) for k in keys if k and k in d), None)
        taken = store.update_json("asks.json", take)
        if not taken:
            continue
        key, ask = taken
        err = herdr.prompt(c.pane, GO_AHEAD.format(wait=span(now - ask.get("t", now)), text=ask.get("text", ""),
                                                   default=ask.get("default", "")))
        if err:  # put it back and try again on the next tick
            store.update_json("asks.json", lambda d, k=key, a=ask: d.setdefault(k, a))
            continue
        herdr.notify(f"{c.project} · {c.name}: no answer, goes ahead with its default", one_line(ask.get("default"))[:140], "none")
        out.append(c.name)
    return out


# -- notifications and time accounting ----------------------------------------
def tick(cfg: dict, herdr: Herdr, st: State) -> None:
    """Compare each agent's column with the previous tick: add the time since then to today's statistics, and notify
    when an agent starts needing you or goes from working to waiting."""
    now = time.time()
    cards = {card_key(c): c for c in st.cards if c.column in AGENT_COLUMNS and card_key(c)}

    def step(d):
        """Store the current columns and time; returns the previous columns and the seconds since then, capped at
        MAX_STEP (0.0 on the first tick)."""
        prev, last = d.get("columns") or {}, d.get("t") or 0
        d["columns"], d["t"] = {k: c.column for k, c in cards.items()}, now
        # A message not looked at yet: set when an agent's turn ends while you are elsewhere (also when it left a
        # job running in the background), cleared when its pane has the focus or it gets new work.
        was_over, d["over"] = d.get("over"), {k: c.over or c.column == "idle" for k, c in cards.items()}
        if was_over is None:  # state written by an older version
            was_over = {k: col != "working" for k, col in prev.items()}
        unseen = d.setdefault("unseen", {})
        for k, c in cards.items():
            if d["over"][k] and was_over.get(k) is False and c.pane != st.focused_pane:
                unseen[k] = now
        # An offer you have read: set while the agent's pane has the focus, kept until the agent gets new work.
        read = d.setdefault("offers_read", {})
        for k, c in cards.items():
            if c.offer and c.pane == st.focused_pane:
                read[k] = now
        for k in [k for k in read if k not in cards or not cards[k].offer]:
            read.pop(k)
        for k in [k for k in unseen if k not in cards or not d["over"][k] or cards[k].pane == st.focused_pane]:
            unseen.pop(k)
        return prev, (min(now - last, MAX_STEP) if last else 0.0)

    prev, dt = store.update_json("tick.json", step)

    if dt:
        today = time.strftime("%Y-%m-%d")
        def account(d):
            """Add dt to each agent's current column for today, and drop days beyond KEEP_DAYS."""
            day = d.setdefault(today, {})
            for k, c in cards.items():
                e = day.setdefault(k, {"project": c.project, "name": c.name, "attention": 0, "working": 0, "idle": 0})
                e["project"], e["name"] = c.project, c.name
                e[c.column] = round(e[c.column] + dt, 1)
            for old in sorted(d)[:-KEEP_DAYS]:
                d.pop(old)
        store.update_json("stats.json", account)

    n = cfg["notify"]
    if not n["enabled"] or not prev:
        return
    for k, c in cards.items():
        before = prev.get(k)
        if before == c.column:
            continue
        if c.column == "attention" and "attention" in n["on"]:
            title, sound = f"🔴 {c.project} · {c.name} needs you", "request"
        elif c.column == "idle" and before == "working" and "done" in n["on"]:
            title, sound = f"🟡 {c.project} · {c.name} is done", "done"
        else:
            continue
        body = one_line(c.info)[:140]
        if n["method"] in ("herdr", "both"):
            herdr.notify(title, body, sound if n["sound"] else "none")
        if n["method"] in ("system", "both"):
            system_notify(title, body)


def stats_lines(days: int = 1) -> list[str]:
    """Per-agent time in each state, and how long agents sat waiting for you."""
    data = store.read_json("stats.json")
    out = []
    fmt = lambda s: f"{int(s // 3600)} h {int(s % 3600 // 60):02d} min" if s >= 3600 else f"{int(s // 60)} min"
    for day in sorted(data)[-days:][::-1]:
        rows = sorted(data[day].values(), key=lambda e: -(e["attention"] + e["idle"]))
        tot = {k: sum(e[k] for e in rows) for k in AGENT_COLUMNS}
        out += [f"{day}   agents worked {fmt(tot['working'])} · waited for your decision {fmt(tot['attention'])}"
                f" · sat finished, waiting for input {fmt(tot['idle'])}", ""]
        out.append(f"  {'project':<16} {'agent':<28} {'working':>12} {'needs you':>12} {'done':>12}")
        for e in rows:
            out.append(f"  {e['project'][:16]:<16} {e['name'][:28]:<28} {fmt(e['working']):>12} {fmt(e['attention']):>12}"
                       f" {fmt(e['idle']):>12}")
        out.append("")
    return out or ["No statistics yet. They are collected by the tab-bar command (agentsoneq bar); see the README."]

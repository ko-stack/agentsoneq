"""Command line: board, tree, bar, overview, mark, unmark, theme, config, doctor."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path

from . import __version__
from . import config as cfgmod
from . import marks as marksmod
from . import badge as badgemod
from . import coord
from . import tick as tickmod
from .collect import HerdrUnavailable, collect, is_self
from .tools import Herdr
from .util import counts_text, one_line, parse_eta, time_left

EXAMPLE = Path(__file__).resolve().parent / "config.example.toml"

SECTIONS = [("attention", "NEEDS YOU (a question, a permission, or a message you have not read)", "\033[1;31m"),
            ("working", "WORKING", "\033[1;32m"),
            ("idle", "DONE (your turn)", "\033[1;33m"),
            ("program", "PROGRAMS (other than shell or agent)", "\033[1;36m")]
RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"


def sync_theme(cfg, herdr) -> bool:
    """Recolor the $aoq_* sidebar tokens in Herdr's config from its theme and have Herdr reload it."""
    from . import theme
    if not theme.sync(cfg):
        return False
    if herdr.bin:
        herdr.act("server", "reload-config")
    return True


def cmd_theme(cfg, args) -> int:
    """Print the colors taken from Herdr's theme; with --apply, recolor the sidebar tokens in Herdr's config to match."""
    from . import theme
    herdr = Herdr(cfg["herdr_bin"])
    name, colors = theme.load(cfg)
    print(f"Herdr theme: {name}  ({theme.herdr_config_path(cfg)})")
    for role, value in colors.items():
        if role in ("white", "plain"):
            continue
        shown = theme.sidebar_hex(role, value)
        r, g, b = theme.rgb(shown) if shown else (0, 0, 0)
        swatch = f"\033[38;2;{r};{g};{b}m██ sample\033[0m" if shown and sys.stdout.isatty() else ""
        print(f"  {role:<8} {value or 'terminal text':<14} {swatch}")
    if args.apply:
        print("sidebar tokens recolored, Herdr reloaded" if sync_theme(cfg, herdr) else "sidebar tokens already match the theme")
    return 0


def focused_project(cfg, snap: dict | None) -> str | None:
    """The label of the focused workspace; None for the board's own workspace or when Herdr does not answer."""
    if not snap:
        return None
    wid = snap.get("focused_workspace_id")
    ws = next((w for w in snap.get("workspaces", []) if w.get("workspace_id") == wid), None)
    if not ws or ws.get("label") == cfg["dock"]["label"]:
        return None
    return ws["label"].strip()


def here_text(cfg, snap: dict | None) -> str:
    """The focused project for the tab bar: its icon and its name; '' for the board's own workspace."""
    label = focused_project(cfg, snap)
    return f"{cfgmod.project_settings(cfg, label)['icon']} {label}" if label else ""


def cmd_app(cfg, args) -> int:
    """Install the window of its own: AgentsOneQ.app on macOS, a desktop entry on Linux."""
    from . import desktop
    return desktop.install(cfg)


def cmd_here(cfg, args) -> int:
    """One short line for Herdr's tab bar: which project the focused tab belongs to. With [theme] tab_accent the
    active tab also takes the project's color. Reads only Herdr's snapshot, so it can run every second."""
    from . import theme
    herdr = Herdr(cfg["herdr_bin"])
    snap = herdr.snapshot()
    print(here_text(cfg, snap), flush=True)
    if snap and cfg["theme"]["tab_accent"] and theme.set_accent(cfg, theme.project_accent(cfg, focused_project(cfg, snap))):
        herdr.act("server", "reload-config")
    return 0


def cmd_bar(cfg, args) -> int:
    """One line for Herdr's tab bar. The same tick refreshes sidebar tokens, sends notifications,
    accounts time and delivers queued prompts, so all of that works while the board is closed."""
    from .sidebar import report
    herdr = Herdr(cfg["herdr_bin"])
    try:
        st = collect(cfg, herdr, light=True)
    except HerdrUnavailable:
        print("herdr?")
        return 0
    # The counter first; the rest may take a moment. Words, not colors: Herdr strips styles from this line.
    n = st.counts()
    need = f"‼ {n['attention']} NEED YOU" if n["attention"] else "0 need you"  # no color here, so it has to shout
    print(f"{need} · {n['working']} working · {n['idle']} done", flush=True)
    if not args.no_sidebar:
        if cfg["theme"]["sync_sidebar"]:
            sync_theme(cfg, herdr)
        report(cfg, herdr, st)
    if not args.no_tick:
        tickmod.tick(cfg, herdr, st)           # notifications, time accounting
        tickmod.run_watches(herdr, st)         # conditions agents wait for; a prompt is queued when one holds
        tickmod.ask_defaults(cfg, herdr, st)   # questions with a default that got no answer in time
        if cfg["agents"]["name_tabs"]:
            tickmod.name_tabs(herdr, st)       # a tab Herdr numbered gets the name of its agent's skill
        tickmod.deliver_queue(herdr, st)       # queued prompts for agents that are free
        tickmod.restore_dock(herdr, st)        # the board back in its workspace after a restart of Herdr
        badgemod.update(cfg, n["attention"])   # macOS: the number on the Dock icon ([notify] badge)
    return 0


def render_text(st, width: int) -> str:
    """The plain-text overview: cards by column, with ANSI colors."""
    icons = {w.label: w.icon for w in st.workspaces}
    out = [f"{BOLD}HERDR AGENTS{RESET}  {DIM}{time.strftime('%H:%M:%S')}{RESET}", ""]
    for key, title, color in SECTIONS:
        part = [c for c in st.cards if c.shown == key]
        out.append(f"{color}{title} — {len(part)}{RESET}")
        for c in sorted(part, key=lambda c: (c.project, c.name)):
            info = one_line(c.info)[: max(20, width - 60)]
            out.append(f"  {icons.get(c.project, '▫️')} {c.project:<14} {c.label:<36} {DIM}{info}{RESET}")
        out.append("")
    return "\n".join(out)


def cmd_overview(cfg, args) -> int:
    """Print the overview once, as JSON, or redrawn every --loop seconds."""
    herdr = Herdr(cfg["herdr_bin"])
    while True:
        try:
            st = collect(cfg, herdr)
        except HerdrUnavailable as e:
            print(e, file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"workspaces": [asdict(w) for w in st.workspaces],
                              "cards": [asdict(c) for c in st.cards if c.column != "shell"]},
                             ensure_ascii=False, indent=1))
            return 0
        txt = render_text(st, shutil.get_terminal_size((140, 40)).columns)
        if not args.loop:
            print(txt)
            return 0
        print("\033[H\033[2J" + txt, flush=True)
        time.sleep(args.loop)


def agent_key(cfg, target: str) -> str:
    """The key an agent's marks and estimates are stored under: the pane's agent session when it has one, else
    the target as given (a session id, or a pane id)."""
    if ":p" in target:
        herdr = Herdr(cfg["herdr_bin"])
        try:
            st = collect(cfg, herdr, light=True)
            return next((c.session for c in st.cards if c.pane == target and c.session), target)
        except HerdrUnavailable:
            pass
    return target


def set_eta(key: str, text: str) -> str:
    """Store an agent's estimate of when it will be done; "-" removes it. Returns a line to print."""
    if text == "-":
        marksmod.update_json("eta.json", lambda d: d.pop(key, None))
        return f"estimate of {key} removed"
    now = time.time()
    due = parse_eta(text, now)
    if due is None:
        return f"cannot read {text!r}: use 40m, 2h, 1h30m, 90 (minutes) or a clock time such as 18:30"
    marksmod.update_json("eta.json", lambda d: d.__setitem__(key, {"due": due, "set": now}))
    return f"{key}: {time_left(due, now)} (until {time.strftime('%H:%M', time.localtime(due))})"


def cmd_eta(cfg, args) -> int:
    """An agent's own estimate of when it will be done, shown on its card and in the sidebar."""
    out = set_eta(agent_key(cfg, args.target), args.when)
    print(out)
    return 1 if out.startswith("cannot read") else 0


def cmd_ask(cfg, args) -> int:
    """An agent puts a question to the user itself: its card goes to NEEDS YOU with the question on it. With
    --default it also says what it will do when no answer comes; the heartbeat then tells it to go ahead."""
    key, text = agent_key(cfg, args.target), " ".join(args.question).strip()
    if text in ("", "-"):
        marksmod.update_json("asks.json", lambda d: d.pop(key, None))
        print(f"question of {key} withdrawn")
        return 0
    now = time.time()
    entry = {"text": text[:300], "t": now}
    default = (args.default or "").strip()
    if default:
        wait = args.after or str(cfg["ask"]["default_after"])
        due = parse_eta(wait, now)
        if due is None:
            print(f"cannot read --after {wait!r}: use 40m, 2h, 1h30m or a clock time such as 18:30", file=sys.stderr)
            return 2
        entry.update(default=default[:300], due=due)
    marksmod.update_json("asks.json", lambda d: d.__setitem__(key, entry))
    print(f"{key} asks: {text[:300]}")
    if default and cfg["ask"]["act_on_default"]:
        print(f"with no answer you are told to go ahead with: {default[:300]} "
              f"({time_left(due, now)}, at {time.strftime('%H:%M', time.localtime(due))})")
    elif default:
        print("the default is shown on your card, but going ahead on it is switched off ([ask] act_on_default): wait for the answer")
    return 0


def cmd_watch(cfg, args) -> int:
    """Leave a condition for the heartbeat to check; when it holds, the agent gets its follow-up prompt."""
    if args.list or not args.target:
        items = marksmod.read_json("watches.json").get("items") or {}
        for wid, w in items.items():
            print(f"{wid:>3}  {w['pane']:<10} {w['what']}  (every {w['every']:.0f} s, {time_left(w['until'], time.time())})")
        if not items:
            print("no watches")
        return 0
    if args.cancel:
        marksmod.update_json("watches.json", lambda d: d.get("items", {}).pop(args.cancel, None))
        print(f"watch {args.cancel} cancelled")
        return 0
    pane = resolve_pane(cfg, args.target)
    if not pane:
        print(f"no agent pane for {args.target!r}: a watch needs an agent in a Herdr pane to prompt", file=sys.stderr)
        return 1
    given = [(k, v) for k, v in (("file", args.file), ("gone", args.gone), ("pid", args.pid), ("cmd", args.shell)) if v]
    if len(given) != 1:
        print("give exactly one of --file, --gone, --pid, --cmd", file=sys.stderr)
        return 2
    kind, arg = given[0]
    if kind in ("file", "gone"):
        arg = os.path.abspath(os.path.expanduser(arg))
    wid = tickmod.watch_add(pane, kind, str(arg), " ".join(args.then or []), args.every, args.hours, os.getcwd())
    print(f"watch {wid}: waiting for {marksmod.read_json('watches.json')['items'][wid]['what']}; {pane} is prompted when it happens")
    return 0


def cmd_mark(cfg, args) -> int:
    """Mark an agent as waiting for a background job, or remove the mark. A pane id is stored under the pane's
    agent session when it has one."""
    key = agent_key(cfg, args.target)
    if args.unmark or args.note == ["-"]:
        marksmod.update(lambda d: d.pop(key, None))
        print(f"unmarked {key}")
    else:
        e = marksmod.entry(" ".join(args.note), args.pid)
        marksmod.update(lambda d: d.__setitem__(key, e))
        print(f"marked {key}: {e['note']}" + (f" (until pid {', '.join(map(str, e['pids']))} exit)" if e["pids"] else ""))
        if args.eta:
            print(set_eta(key, args.eta))
    return 0


def resolve_pane(cfg, target: str) -> str | None:
    """Pane id for a pane id or an agent name."""
    herdr = Herdr(cfg["herdr_bin"])
    try:
        st = collect(cfg, herdr, light=True)
    except HerdrUnavailable:
        return None
    return next((c.pane for c in st.cards if c.pane and c.agent and target in (c.pane, c.name)), None)


def cmd_queue(cfg, args) -> int:
    """List the queues, queue a prompt for an agent, or clear the agent's queue."""
    if args.list or not args.target:
        q = marksmod.read_json("queue.json")
        for pane, items in q.items():
            for i, text in enumerate(items, 1):
                print(f"{pane}  {i}. {text}")
        if not q:
            print("queue is empty")
        return 0
    pane = resolve_pane(cfg, args.target)
    if not pane:
        print(f"no agent pane named or numbered {args.target!r}", file=sys.stderr)
        return 1
    if args.clear:
        tickmod.queue_clear(pane)
        print(f"cleared queue of {pane}")
    elif args.text:
        n = tickmod.queue_add(pane, " ".join(args.text))
        print(f"queued for {pane} ({n} waiting); sent when the agent is free")
    else:
        print("nothing to queue: give the prompt text", file=sys.stderr)
        return 1
    return 0


def cmd_stats(cfg, args) -> int:
    """Print the time statistics of the last --days days."""
    print("\n".join(tickmod.stats_lines(args.days)))
    return 0


def cmd_inspect(cfg, args) -> int:
    """Hooks, MCP servers, skills, subagents, plugins and permissions of an agent (or of a folder)."""
    from . import agentinfo
    target, started, head = args.target or os.getcwd(), None, []
    if args.focused or not os.path.isdir(target):
        herdr = Herdr(cfg["herdr_bin"])
        try:
            st = collect(cfg, herdr)
        except HerdrUnavailable as e:
            print(e, file=sys.stderr)
            return 1
        if args.focused:
            target = st.focused_pane or ""
        card = next((c for c in st.cards if c.agent and target in (c.pane, c.name, c.session)), None)
        if not card:
            print("the focused pane is not an agent: click an agent first" if args.focused
                  else f"no agent named or numbered {target!r}, and it is not a folder", file=sys.stderr)
            return 1
        target, started = card.cwd, card.started
        head = [f"{card.project} · {card.label} ({card.agent}, {card.pane or card.session})", ""]
    info = agentinfo.gather(os.path.abspath(target), started)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=1))
    else:
        print("\n".join(agentinfo.render(info, shutil.get_terminal_size((110, 40)).columns, head or [agentinfo.short(target), ""])))
    return 0


def cmd_dock(cfg, args) -> int:
    """A workspace of its own for the board, first in Herdr's sidebar, so project tab bars stay
    free for agents. Safe to run again: it finds the workspace by its label."""
    herdr = Herdr(cfg["herdr_bin"])
    snap = herdr.snapshot()
    if snap is None:
        print("herdr is not answering", file=sys.stderr)
        return 1
    label = args.label or cfg["dock"]["label"]
    ws = next((w for w in snap["workspaces"] if w["label"] == label), None)
    if ws is None:
        # Its own empty folder as working directory, so no project or session is ever mapped to it.
        home = marksmod.state_dir() / "dock"
        home.mkdir(parents=True, exist_ok=True)
        d = herdr("workspace", "create", "--label", label, "--cwd", str(home), "--no-focus")
        res = (d or {}).get("result", {})
        wid = (res.get("workspace") or {}).get("workspace_id")
        pane = (res.get("root_pane") or {}).get("pane_id")
        if not wid:
            print("herdr could not create the workspace", file=sys.stderr)
            return 1
    else:
        wid = ws["workspace_id"]
        pane = next((p["pane_id"] for p in snap["panes"] if p["workspace_id"] == wid), None)
    running = False
    if pane:
        pi = herdr.process_info(pane) or {}
        running = any(is_self(f.get("argv") or []) for f in pi.get("foreground_processes") or [])
    if pane and not running:
        herdr.act("pane", "run", pane, tickmod.dock_command(args.view))
    marksmod.update_json("dock.json", lambda d: d.update(view=args.view))   # what tick.restore_dock starts after a restart
    moved = herdr.request("workspace.move", {"workspace_id": wid, "insert_index": 0})
    ok = bool(moved) and "error" not in moved
    print(f"{label}: workspace {wid}, {args.view} {'already running' if running else 'started'}, "
          + ("first in the sidebar" if ok else "could not be moved to the top (drag it there)"))
    return 0


def cmd_hook(cfg, args) -> int:
    """Handle one Claude Code hook event from stdin (__main__ takes a shorter path to the same code)."""
    from . import hooks
    return hooks.main(cfg)


def cmd_hooks(cfg, args) -> int:
    """Print the hooks section for a Claude Code settings.json, or install it (default: ./.claude/settings.json)."""
    from . import hooks
    if args.action == "print":
        print(json.dumps(hooks.snippet(), indent=2))
        return 0
    settings = (Path(args.settings).expanduser() if args.settings else Path.home() / ".claude" / "settings.json" if args.user
                else Path.cwd() / ".claude" / "settings.json")
    print(hooks.install(settings))
    return 0


def my_key(args) -> str | None:
    """The calling agent's key: --as, else what coord.agent_key() finds. Prints an error and returns None when there is none."""
    key = args.as_ or coord.agent_key()
    if not key:
        print("cannot tell which agent you are: run inside a Herdr pane or pass --as <pane or session id>", file=sys.stderr)
    return key


def cmd_claim(cfg, args) -> int:
    """Reserve paths and/or announce a task for the calling agent. Exit code 1 when somebody else holds one of the paths."""
    key = my_key(args)
    if not key:
        return 1
    now, cwd = time.time(), os.getcwd()
    paths = [coord.norm(p, cwd) for p in args.paths]
    ttl = args.minutes or cfg["coordination"]["claim_minutes"]

    def fn(d):
        """Record the agent and its task, then add the claim; returns the paths somebody else holds."""
        coord.prune(d, now)
        coord.touch_agent(d, key, now, cwd=cwd, pane=os.environ.get("HERDR_PANE_ID"),
                          **({"task": args.task, "task_t": now} if args.task else {}))
        return coord.add_claim(d, key, paths, args.task or "", ttl, now) if paths else []
    taken = coord.update(fn)
    for p, who in taken:
        print(f"NOT reserved, held by {who}: {p}")
    got = [p for p in paths if p not in {t for t, _ in taken}]
    if got:
        print(f"reserved for {ttl:g} min: " + ", ".join(got))
    if args.task:
        print(f"task announced: {args.task}")
    return 1 if taken else 0


def cmd_release(cfg, args) -> int:
    """Drop all reservations of the calling agent."""
    key = my_key(args)
    if not key:
        return 1
    n = coord.update(lambda d: len(d["claims"].pop(key, [])))
    print(f"released {n} reservation(s)")
    return 0


def cmd_claims(cfg, args) -> int:
    """Print the active agents with their tasks, reservations and recently edited files (or the raw state as JSON)."""
    d, now = coord.load(), time.time()
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
        return 0
    active = cfg["coordination"]["active_minutes"] * 60
    turns = marksmod.read_json("turns.json")
    rows = [(k, a) for k, a in d["agents"].items() if now - a.get("seen", 0) <= active and not a.get("ended")]
    if not rows:
        print("no active agents recorded (are the hooks installed? see: agentsoneq hooks print)")
        return 0
    for k, a in sorted(rows, key=lambda r: -r[1].get("seen", 0)):
        print(f"{a.get('name') or k}  ({k})  {a.get('cwd', '')}")
        if a.get("task"):
            print(f"    task     {int((now - a.get('task_t', now)) // 60)} min ago: {a['task']}")
        if a.get("then"):
            print(f"    then     {int((now - a.get('then_t', now)) // 60)} min ago: {a['then']}")
        if (turns.get(k) or {}).get("head"):
            print(f"    said     {turns[k]['head']}")
        for c in d["claims"].get(k, []):
            if c["until"] > now:
                print(f"    reserved {int((c['until'] - now) // 60) + 1} min left: " + ", ".join(c["paths"]))
        files = coord.files_of(d, k, now, active)
        if files:
            print("    edited   " + ", ".join(os.path.relpath(p, a.get("cwd") or "/") for p in files[:12]))
    return 0


def cmd_config(cfg, args) -> int:
    """Print the config path; with --init, write the example config there (never over an existing file)."""
    path = cfgmod.config_path()
    if args.init:
        if path.exists():
            print(f"{path} exists; not overwriting", file=sys.stderr)
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"wrote {path}")
        return 0
    print(path)
    return 0


def cmd_doctor(cfg, args) -> int:
    """Report what was found: config, marks file, herdr and its server, the hooks. Exit code 1 when herdr is missing
    or its server does not answer."""
    herdr = Herdr(cfg["herdr_bin"])
    ok = True
    print(f"agentsoneq {__version__} · Python {sys.version.split()[0]}")
    print(f"config    {cfgmod.config_path()} ({'found' if cfgmod.config_path().exists() else 'not found, using defaults'})")
    print(f"marks     {marksmod.marks_path()}")
    if herdr.bin:
        snap = herdr.snapshot()
        print(f"herdr     {herdr.bin} · " + (f"server {snap.get('version')} · {len(snap.get('panes', []))} panes"
                                              if snap else "server not answering"))
        ok &= snap is not None
    else:
        print("herdr     NOT FOUND (install herdr or set herdr_bin in the config)")
        ok = False
    from . import hooks
    dirs = sorted({p.get("cwd") for p in (snap or {}).get("panes", []) if p.get("agent") == "claude" and p.get("cwd")}) if herdr.bin else []
    missing = [d for d in dirs if not hooks.reporting(d)]
    if hooks.reporting(str(Path.home() / ".agentsoneq-no-project")):
        print("hooks     installed for every project (~/.claude/settings.json)")
    elif missing:
        print("hooks     NOT installed where these Claude Code agents run (their state is read from the screen):")
        print("".join(f"            {d}\n" for d in missing) + "          install once for every project: agentsoneq hooks install --user")
    else:
        print("hooks     installed in the projects open now; for every project: agentsoneq hooks install --user")
    if sys.platform == "darwin":
        if cfg["notify"]["badge"]:
            print("badge     on · its application is " + ("running" if badgemod.running() else "not running (the heartbeat starts it)"))
            error = marksmod.state_dir() / "badge.error"
            if error.exists():
                print(f"            last error: {one_line(error.read_text(encoding='utf-8', errors='replace'))[:200]}")
        else:
            print("badge     off ([notify] badge = true: the number of agents that need you on a Dock icon)")
    return 0 if ok else 1


def cmd_open_link(cfg, args) -> int:
    """Open the file or folder of a clicked file:// link: Herdr opens only web links by itself."""
    import subprocess
    from .tools import link_path, system_opener
    url = args.url or os.environ.get("HERDR_PLUGIN_CLICKED_URL", "")
    path = link_path(url)
    if not path:
        print(f"not a link to a local file: {url}", file=sys.stderr)
        return 2
    if not os.path.exists(path):
        print(f"no such file or folder: {path}", file=sys.stderr)
        return 1
    subprocess.Popen([system_opener(), path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run the command (default: board). Returns the exit code; 2 for a config error."""
    ap = argparse.ArgumentParser(prog="agentsoneq", description="Several coding agents in one working copy, for Herdr: a board of who needs you, shared tasks, edits that do not collide.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    for name, help_ in (("board", "kanban board (default)"), ("tree", "project tree with files")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--stay", action="store_true", help="keep running after opening an agent (for a pane or tab)")
        p.add_argument("--demo", action="store_true", help="show a made-up team of agents (no Herdr needed)")
        if name == "tree":
            p.add_argument("--agents", action="store_true", help="start at the agents and skills of the focused project")
    p = sub.add_parser("bar", help="one-line counter for Herdr's tab bar; refreshes sidebar tokens")
    p.add_argument("--no-sidebar", action="store_true", help="do not report sidebar tokens")
    p.add_argument("--no-tick", action="store_true", help="no notifications, time accounting or queue delivery")
    p = sub.add_parser("app", help="a window of its own for Herdr, with the AgentsOneQ icon (macOS: an app; Linux: a desktop entry)")
    p.add_argument("action", choices=["install"])
    sub.add_parser("here", help="the focused project with a dot in its color, for Herdr's tab bar")
    p = sub.add_parser("queue", help="queue a prompt for an agent; it is sent when the agent is free")
    p.add_argument("target", nargs="?", help="agent name or pane id")
    p.add_argument("text", nargs="*", help="the prompt")
    p.add_argument("--list", action="store_true", help="show all queues")
    p.add_argument("--clear", action="store_true", help="drop the agent's queue")
    p = sub.add_parser("stats", help="time agents spent working, needing you and done, waiting for you")
    p.add_argument("--days", type=int, default=1)
    p = sub.add_parser("overview", help="plain-text overview")
    p.add_argument("--loop", type=int, default=0, metavar="SEC", help="redraw every SEC seconds")
    p.add_argument("--json", action="store_true", help="print raw data as JSON")
    p = sub.add_parser("mark", help="mark an agent as waiting for a background job")
    p.add_argument("target", help="session id or pane id (e.g. \"$HERDR_PANE_ID\")")
    p.add_argument("note", nargs="*", help="what runs and when the result is due")
    p.add_argument("--pid", type=int, action="append", default=[], help="expire the mark when these pids exit")
    p.add_argument("--unmark", action="store_true", help="remove the mark")
    p.add_argument("--eta", help="when the job should be done: 40m, 2h, 1h30m or 18:30")
    p = sub.add_parser("ask", help="an agent's own question to you: its card goes to NEEDS YOU with the question")
    p.add_argument("target", help="session id or pane id (e.g. \"$HERDR_PANE_ID\")")
    p.add_argument("question", nargs="*", help="the question; - or nothing withdraws it")
    p.add_argument("--default", help="what you will do when no answer comes; you are then told to go ahead with it")
    p.add_argument("--after", help="how long to wait for the answer first: 40m, 2h, 18:30 (default: [ask] default_after)")
    p = sub.add_parser("watch", help="wait for a file, a process or a command without spending the agent's time")
    p.add_argument("target", nargs="?", help="agent name or pane id to prompt when it happens")
    p.add_argument("--file", help="fires when this path exists")
    p.add_argument("--gone", help="fires when this path no longer exists")
    p.add_argument("--pid", type=int, help="fires when this process has exited")
    p.add_argument("--cmd", dest="shell", help="fires when this shell command exits with 0 (run in the current folder, 4 s limit)")
    p.add_argument("--then", nargs="+", help="the prompt the agent gets (default: a note that it happened)")
    p.add_argument("--every", type=float, default=30, help="seconds between checks (default 30, at least 10)")
    p.add_argument("--hours", type=float, default=24, help="give up after this long (default 24)")
    p.add_argument("--list", action="store_true", help="show all watches")
    p.add_argument("--cancel", metavar="ID", help="remove a watch")
    p = sub.add_parser("eta", help="an agent's own estimate of when it will be done")
    p.add_argument("target", help="session id or pane id (e.g. \"$HERDR_PANE_ID\")")
    p.add_argument("when", help="40m, 2h, 1h30m, 90 (minutes), a clock time such as 18:30, or - to remove")
    p = sub.add_parser("inspect", help="what an agent has: hooks, MCP servers, skills, subagents, permissions")
    p.add_argument("--focused", action="store_true", help="the agent in the focused pane (for a key binding)")
    p.add_argument("target", nargs="?", help="agent name, pane id or a folder (default: current folder)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("dock", help="give the board its own workspace, first in Herdr's sidebar")
    p.add_argument("--label", help="workspace label (default: [dock] label in the config)")
    p.add_argument("--view", choices=["board", "tree"], default="board")
    sub.add_parser("hook", help="agent hook entry point (reads a Claude Code hook event on stdin)")
    p = sub.add_parser("hooks", help="print or install the agent hooks that feed coordination")
    p.add_argument("action", choices=["print", "install"])
    p.add_argument("--user", action="store_true", help="install into ~/.claude/settings.json: once, for every project")
    p.add_argument("--settings", help="settings.json to install into (default: ./.claude/settings.json)")
    p = sub.add_parser("claim", help="reserve paths and/or announce your task to the other agents")
    p.add_argument("paths", nargs="*", help="files, folders or glob patterns")
    p.add_argument("--task", help="what you are doing")
    p.add_argument("--minutes", type=float, help="lifetime of the reservation")
    p.add_argument("--as", dest="as_", help="agent key (default: $HERDR_PANE_ID)")
    p = sub.add_parser("release", help="drop your reservations")
    p.add_argument("--as", dest="as_", help="agent key (default: $HERDR_PANE_ID)")
    p = sub.add_parser("claims", help="who is working on what: tasks, reservations, edited files")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("theme", help="the colors taken from Herdr's theme")
    p.add_argument("--apply", action="store_true", help="recolor the $aoq_* sidebar tokens in Herdr's config to match")
    p = sub.add_parser("config", help="print the config path")
    p.add_argument("--init", action="store_true", help="write the example config there")
    sub.add_parser("doctor", help="check that herdr, the config and the agent hooks are found")
    p = sub.add_parser("open-link", help="open a clicked file:// link with the system's default app (Herdr's link handler)")
    p.add_argument("url", nargs="?", help="the link (default: $HERDR_PLUGIN_CLICKED_URL)")
    args = ap.parse_args(argv)
    try:
        cfg = cfgmod.load()
    except cfgmod.ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    cmd = args.cmd or "board"
    if cmd in ("board", "tree"):
        from .app import run
        return run(cfg, cmd, getattr(args, "stay", False), getattr(args, "agents", False), getattr(args, "demo", False))
    return {"eta": cmd_eta, "ask": cmd_ask, "watch": cmd_watch, "bar": cmd_bar, "overview": cmd_overview, "mark": cmd_mark, "config": cmd_config,
            "queue": cmd_queue, "stats": cmd_stats, "dock": cmd_dock, "inspect": cmd_inspect, "hook": cmd_hook, "hooks": cmd_hooks,
            "claim": cmd_claim, "release": cmd_release, "claims": cmd_claims,
            "theme": cmd_theme, "doctor": cmd_doctor, "open-link": cmd_open_link, "here": cmd_here, "app": cmd_app}[cmd](cfg, args)

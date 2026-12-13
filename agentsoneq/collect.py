"""One pass over Herdr and the process table -> a State the views draw from."""
from __future__ import annotations

import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import agentinfo
from . import config as cfgmod
from . import coord as coordmod
from . import hooks as hooksmod
from . import marks as marksmod
from .tools import Herdr, descendants, elapsed, elapsed_seconds, process_cwd, processes
from .util import span, time_left

SHELLS = {"zsh", "-zsh", "bash", "-bash", "fish", "-fish", "sh", "-sh", "dash", "-dash", "ksh", "tcsh", "nu", "login"}


def is_self(argv: list[str]) -> bool:
    """True for this program's own process (python -m agentsoneq, or the agentsoneq launcher)."""
    return "agentsoneq" in argv[1:3] or any(Path(a).name == "agentsoneq" for a in argv[:3])

HELPERS = {"herdr", "ps", "lsof"}

# Columns: attention = needs you, working, idle = done, your turn, program = non-agent process.
# shell = a pane with only a shell in it (shown in the tree, not on the board).
COLUMNS = ("attention", "working", "idle", "program")
ICONS = {"attention": "🔴", "working": "🟢", "idle": "🟡", "program": "⚙", "shell": "·"}


class HerdrUnavailable(Exception):
    """Herdr is not installed, or its server does not answer."""
    pass


@dataclass
class Workspace:
    """A Herdr workspace shown as a project, with the icon, color, group and folder its config gives it."""
    id: str
    label: str
    number: int
    icon: str
    group: str
    dir: str
    color: str = "plain"
    focused: bool = False


@dataclass
class Tab:
    """A Herdr tab."""
    id: str
    workspace: str
    label: str
    number: int


@dataclass
class Card:
    """One card: an agent, a program, or a pane with only a shell in it (column 'shell': in the tree, not on the board)."""
    column: str
    project: str
    name: str
    info: str = ""
    skill: str = ""     # the skill the agent is working under, if any
    persona: str = ""   # the name that skill's agent goes by ("Mary"), when its description gives one
    workspace: str | None = None
    tab: str | None = None
    pane: str | None = None
    session: str | None = None
    agent: str = ""
    modified: str | None = None
    last_msg: str = ""
    dialog: bool = False
    question: bool = False   # the agent ended its turn by asking you something
    no_hooks: bool = False   # a Claude Code agent that does not report its turns itself: read from its screen
    over: bool = False       # its turn is over: its message stands on the screen, whatever still runs in the background
    offer: bool = False      # ... by offering or proposing something: it needs you only until you have read it
    cwd: str = ""
    conflict: int = 0   # other active agents in the same working directory
    queued: int = 0     # prompts waiting to be sent when the agent is free
    task: str = ""      # current task, from the agent hooks
    same_files: list = field(default_factory=list)  # [(file name, other agent)] both changed recently
    reserved: int = 0   # paths this agent holds
    started: float | None = None  # when the agent process started (epoch seconds)
    stale: list = field(default_factory=list)  # config files changed since then: restart to load them
    pid: int | None = None  # a process card that is not a pane of its own (an agent's job, a watched server)
    unseen: float | None = None  # when it finished, if you have not looked at its pane since (epoch seconds)
    ask: str = ""        # a question the agent put to you itself (`agentsoneq ask`)
    ask_default: str = ""         # ... what it will do when you do not answer (`ask --default`)
    ask_due: float | None = None  # ... and from when on (epoch seconds)
    ask_waits: bool = False       # ... it has stopped and waits: nothing runs and no dialog is on its screen
    watching: str = ""   # what the agent waits for (`agentsoneq watch`); it is prompted when that happens
    parent: str = ""     # name of the agent that started this one
    workers: int = 0     # agents this one started that are still around
    eta: float | None = None  # when the agent expects to be done (its own estimate, `agentsoneq eta`), epoch seconds
    twin: str = ""       # name of another agent that has the same conversation open (one session resumed in two panes)

    @property
    def shown(self) -> str:
        """The column the views put the card in. A message you have not read yet is shown under NEEDS YOU, whether
        the agent is done or left a job running; once you have looked at it the card is where its state says."""
        return "attention" if self.unseen and self.column in ("idle", "working") else self.column

    @property
    def label(self) -> str:
        """Who is working: the agent's name, and its skill when the name does not already say it."""
        if not self.skill or self.skill.lower() in self.name.lower():
            return self.name
        return f"{self.name} · {self.skill}"

    @property
    def who(self) -> str:
        """The agent that is working, in a few characters: the persona of its skill ("Mary · analyst"), else the
        skill, else the kind of agent. The pane's own name is the task (see task_name), not the agent."""
        skill = self.skill.rsplit(":", 1)[-1]
        if self.persona and self.persona.lower() != skill.lower():
            role = skill.rsplit("agent-", 1)[-1] if "agent-" in skill else ""
            return f"{self.persona} · {role}" if role else self.persona
        return skill or self.agent or self.name

    @property
    def task_name(self) -> str:
        """What this agent is on: the name its pane or tab was given, unless that only repeats who it is."""
        return "" if self.name.lower() in (self.who.lower(), self.skill.lower()) else self.name


@dataclass
class State:
    """Everything the views draw from: the workspaces, tabs and cards of one collect() pass."""
    workspaces: list[Workspace] = field(default_factory=list)
    tabs: list[Tab] = field(default_factory=list)
    cards: list[Card] = field(default_factory=list)
    focused_pane: str | None = None
    dock: list[str] = field(default_factory=list)  # workspaces that hold the board itself
    dock_panes: list[str] = field(default_factory=list)  # the pane of each workspace made by `agentsoneq dock`

    def workspace(self, wid: str | None) -> Workspace | None:
        """The workspace with this id, or None."""
        return next((w for w in self.workspaces if w.id == wid), None)

    def counts(self, cards: list[Card] | None = None) -> dict[str, int]:
        """Number of cards in each agent column (attention, working, idle); of all cards unless a list is given."""
        c = Counter(x.shown for x in (self.cards if cards is None else cards))
        return {k: c.get(k, 0) for k in ("attention", "working", "idle")}


def classify(herdr_status: str | None, dialog: bool) -> str:
    """Column of an agent from Herdr's status and a dialog on its screen: attention wins over working, anything
    else is idle."""
    if herdr_status == "blocked" or dialog:
        return "attention"
    return "working" if herdr_status == "working" else "idle"


def short_command(argv: list[str], width: int = 44) -> str:
    """'python -u scripts/run.py --n 4' -> 'python run.py --n 4': program, script, first arguments."""
    if not argv:
        return "?"
    words = [Path(argv[0]).name] + [Path(a).name if "/" in a else a for a in argv[1:] if a not in ("-u", "-m", "-c")]
    return " ".join(words)[:width]


def compile_any(patterns: list[str]) -> re.Pattern | None:
    """One case-insensitive, multi-line regex that matches any of the patterns; None when there are none."""
    if isinstance(patterns, str):
        patterns = [patterns]
    pats = [p for p in patterns or [] if p]
    return re.compile("|".join(f"(?:{p})" for p in pats), re.I | re.M) if pats else None


def project_for_path(path: str, dirs: dict[str, str]) -> str | None:
    """Label of the project whose directory contains path (deepest match wins)."""
    if not path:
        return None
    try:
        p = Path(path).resolve()
    except OSError:
        return None
    best, depth = None, -1
    for label, d in dirs.items():
        if not d:
            continue
        try:
            dd = Path(d).resolve()
        except OSError:
            continue
        if (p == dd or dd in p.parents) and len(dd.parts) > depth:
            best, depth = label, len(dd.parts)
    return best


def bottom(text: str, n: int = 16) -> str:
    """The last n non-empty lines of a screen."""
    return "\n".join([ln for ln in text.splitlines() if ln.strip()][-n:])


RULE = re.compile(r"^\s*[─━═-]{20,}\s*$")
RECAP = re.compile(r"^\s*※ ")
NOISE = re.compile(r"^\s*(✻|✢|✳|⏵|\[)")  # timing line, mode line, status line
# Claude Code's own notes at the right edge above the input box: "new task? /clear to save 187.3k tokens", "196190 tokens"
ASIDE = re.compile(r"^\s{30,}\S|^\s*new task\? /clear\b")
FENCE = "```"
# Words in quotation marks with more of the sentence after them: something the agent mentions (another agent's
# question, a prompt), not something it asks. A quoted question that ends the line stays.
MENTION = re.compile(r"[«“\"][^«»“”\"]*[»”\"](?=.*\w)")


def message_tail(screen: str, n: int = 8) -> str:
    """The last lines of the agent's final message: what stands above its input box."""
    lines = screen.splitlines()
    rules = [i for i, ln in enumerate(lines) if RULE.match(ln)]
    if len(rules) >= 2:  # the input box is drawn between the last two rules
        lines = lines[: rules[-2]]
    recap = [i for i, ln in enumerate(lines) if RECAP.match(ln)]
    if recap:  # Claude Code's own summary, added below the message after a while: not part of it
        lines = lines[: recap[-1]]
    keep = [ln for ln in lines if ln.strip() and not NOISE.match(ln) and not RULE.match(ln) and not ASIDE.match(ln)]
    return "\n".join(keep[-n:])


def reported_tail(rec: dict, n: int = 8) -> str:
    """The last lines of the final message the agent reported itself when its turn ended (hooks.py: Stop); empty
    when it reported none. Unlike the screen, this does not depend on how the agent draws its interface."""
    if rec.get("state") != "over":
        return ""
    lines = (rec.get("msg") or "").splitlines()
    # What the agent quotes or shows is not what it asks: a block quote or a code block can hold somebody
    # else's question. An odd number of fences means the kept end of the message starts inside a code block.
    fenced = sum(ln.lstrip().startswith(FENCE) for ln in lines) % 2 == 1
    keep = []
    for ln in lines:
        if ln.lstrip().startswith(FENCE):
            fenced = not fenced
        elif not fenced and ln.strip() and not NOISE.match(ln) and not ln.lstrip().startswith(">"):
            keep.append(ln)
    return "\n".join(keep[-n:])


def request_line(tail: str, question_re: re.Pattern | None, offer_re: re.Pattern | None) -> tuple[str, bool]:
    """What the agent wants from you, if its final lines ask or offer something: the question, or the sentence
    that offers a choice or proposes a next step, and whether it is only an offer. ("", False) for a plain report."""
    for line in reversed(tail.splitlines()):
        line = " ".join(MENTION.sub("", line).split())
        if question_re and question_re.search(line):
            end = [m.end() for m in question_re.finditer(line)][-1]
            start = max(line.rfind(". ", 0, end - 1), line.rfind(": ", 0, end - 1)) + 2
            return line[start if start > 1 else 0: end], False
        if offer_re and (found := list(offer_re.finditer(line))):
            m = found[-1]  # the last one: "I recommend A. If you want B, say so." is about B
            start = line.rfind(". ", 0, m.start()) + 2
            stop = line.find(". ", m.end())
            return line[start if start > 1 else 0: stop + 1 if stop > 0 else len(line)], True
    return "", False


def waiting_note(seconds: float) -> str:
    """Info line of an idle agent whose background job is still running. From ten minutes on it says for how
    long, so that a job that hangs stands out from one that is simply long."""
    return "⏳ background job running" + (f" for {span(seconds)}" if seconds >= 600 else "") + " (agent is waiting for it)"


def common_dir(paths: list[str]) -> str:
    """Most frequent pane directory of a workspace (its project directory, unless configured)."""
    paths = [p for p in paths if p]
    return Counter(paths).most_common(1)[0][0] if paths else ""


def signals(st: State) -> None:
    """What agents and the heartbeat left for the cards: a finished agent you have not looked at yet (tick.py),
    a question an agent asked on its own, and what an agent is waiting for (cli.py: ask, watch)."""
    key_of = lambda c, d: next((k for k in (c.session, c.pane) if k and k in d), None)  # noqa: E731
    ticked = marksmod.read_json("tick.json")
    unseen, read = ticked.get("unseen") or {}, ticked.get("offers_read") or {}
    asks = marksmod.read_json("asks.json")
    watches = (marksmod.read_json("watches.json").get("items") or {}).values()
    arm, drop = [], []
    for c in st.cards:
        if not c.agent:
            continue
        if c.offer and c.column == "attention" and key_of(c, read):
            # An offer is not a blocked agent: once you have read it, the card is a finished one.
            c.column, c.question, c.info = "idle", False, c.info.replace("❓ ", "offers: ", 1)
        k = key_of(c, unseen)
        if k and (c.over or c.column == "idle") and c.column in ("idle", "working"):
            c.unseen = unseen[k]
            if c.column == "working" and c.last_msg:  # what it said is the news, not the job it left running
                c.info = c.last_msg
        mine = [w for w in watches if w.get("pane") and w["pane"] == c.pane]
        if mine:
            c.watching = mine[0]["what"] + (f" +{len(mine) - 1}" if len(mine) > 1 else "")
            if c.column == "idle":  # it waits for something outside itself, like an agent with a background job
                c.column, c.info = "working", f"⏳ waiting for: {c.watching}"
        k = key_of(c, asks)
        if k:
            # The question stands until the agent is seen working again after it stopped to wait for the answer.
            if c.column == "working" and asks[k].get("armed"):
                drop.append(k)
                continue
            if c.column != "working" and not asks[k].get("armed"):
                arm.append(k)
            c.ask, c.ask_default, c.ask_due = asks[k].get("text", ""), asks[k].get("default", ""), asks[k].get("due")
            c.ask_waits = c.column != "working" and not c.dialog
            c.column, c.question, c.info = "attention", True, f"asks: {c.ask}"
            if c.ask_default and c.ask_due:
                c.info += f" · if no answer: {c.ask_default} ({time_left(c.ask_due, time.time())})"
    if arm or drop:
        def fn(d):
            for k in drop:
                d.pop(k, None)
            for k in arm:
                if k in d:
                    d[k]["armed"] = True
        marksmod.update_json("asks.json", fn)


def collect(cfg: dict, herdr: Herdr, light: bool = False) -> State:
    """light=True skips plain-shell panes and standalone processes (enough for the tab-bar counter)."""
    snap = herdr.snapshot()
    if snap is None:
        raise HerdrUnavailable("herdr is not answering (is the server running?)" if herdr.bin else "herdr not found")
    panes = snap.get("panes", [])
    agent_names = {a["pane_id"]: a["name"] for a in snap.get("agents", []) if a.get("name") and a.get("pane_id")}
    det, procs = cfg["detect"], cfg["processes"]
    dialog_re = compile_any(det["dialog_patterns"])
    bg_re = compile_any(det["background_patterns"])
    watch_re = compile_any(procs["watch"])
    question_re = compile_any(det["question_patterns"])
    offer_re = compile_any(det["offer_patterns"])
    reports: dict[str, bool] = {}  # folder -> do agents started there report their turns (hooks installed)
    turns = marksmod.read_json("turns.json")  # what the agents reported about their own turns (hooks)
    thr = float(procs["cpu_threshold"])
    min_job = int(procs["min_job_seconds"])
    markers = tuple(det["background_process_markers"] or ())

    with ThreadPoolExecutor(max_workers=16) as ex:
        f_ps = ex.submit(processes)
        f_scr = {p["pane_id"]: ex.submit(herdr.screen, p["pane_id"]) for p in panes if p.get("agent")}
        # An agent's processes always; what runs in a plain pane only for the views (the tab-bar counter does not need it).
        f_pi = {p["pane_id"]: ex.submit(herdr.process_info, p["pane_id"]) for p in panes if p.get("agent") or not light}
        ps = f_ps.result()
        screens = {k: f.result() for k, f in f_scr.items()}
        pinfo = {k: f.result() for k, f in f_pi.items()}

    # A workspace that holds only this program (the docked board) is not a project.
    self_panes = {k for k, pi in pinfo.items() if any(is_self(f.get("argv") or []) for f in (pi or {}).get("foreground_processes") or [])}
    own_only = ({p.get("workspace_id") for p in panes if p["pane_id"] in self_panes}
                - {p.get("workspace_id") for p in panes if p["pane_id"] not in self_panes})
    st = State(focused_pane=snap.get("focused_pane_id"))
    pane_dirs: dict[str, list[str]] = {}
    for p in panes:
        pane_dirs.setdefault(p.get("workspace_id"), []).append(p.get("cwd") or "")
    for w in sorted(snap.get("workspaces", []), key=lambda w: w.get("number", 0)):
        if w["workspace_id"] in own_only or w["label"] == cfg["dock"]["label"]:
            st.dock.append(w["workspace_id"])
            continue
        s = cfgmod.project_settings(cfg, w["label"])
        st.workspaces.append(Workspace(
            id=w["workspace_id"], label=w["label"], number=w.get("number", 0),
            icon=s["icon"], color=s["color"], group=s.get("group", ""),
            dir=s.get("dir") or common_dir(pane_dirs.get(w["workspace_id"], [])),
            focused=w.get("focused", False)))
    # The board's workspace is known by its label and has one pane (tick.restore_dock starts the board in it again).
    named = {w["workspace_id"] for w in snap.get("workspaces", []) if w["label"] == cfg["dock"]["label"]}
    st.dock_panes = [ids[0] for wid in sorted(named)
                     if len(ids := [p["pane_id"] for p in panes if p.get("workspace_id") == wid]) == 1]
    st.tabs = [Tab(t["tab_id"], t["workspace_id"], t.get("label", "?"), t.get("number", 0))
               for t in sorted(snap.get("tabs", []), key=lambda t: t.get("number", 0))]
    labels = {w.id: w.label for w in st.workspaces}
    tab_labels = {t.id: t.label for t in st.tabs}
    dirs = {w.label: w.dir for w in st.workspaces}

    live = set(ps)
    all_marks = marksmod.read()
    valid = {k: v for k, v in all_marks.items() if marksmod.describe(v, live)[1]}
    drop: set[str] = set(all_marks) - set(valid)
    busy_pids: set[int] = set()   # counted already (agent children, pane programs)

    for p in panes:
        pid_, wid, tid = p["pane_id"], p.get("workspace_id"), p.get("tab_id")
        proj, tab = labels.get(wid, "?"), tab_labels.get(tid, "?")
        pi = pinfo.get(pid_) or {}
        fg = pi.get("foreground_processes") or []
        if pid_ in self_panes:
            continue  # this program's own pane
        if p.get("agent"):
            sid = (p.get("agent_session") or {}).get("value")
            screen = bottom(screens.get(pid_, ""))
            dialog = bool(dialog_re and dialog_re.search(screen))
            col = classify(p.get("agent_status"), dialog)
            info = "❓ waiting for your decision (dialog on screen)" if dialog else ""
            key = sid if sid in valid else pid_ if pid_ in valid else None
            if key and col == "working":  # the agent picked up work itself: the mark is done
                drop.add(key)
                valid.pop(key)
                key = None
            elif key and col == "idle":
                col = "working"
            agent_pid = pi.get("foreground_process_group_id")
            kids = descendants(ps, agent_pid) if agent_pid else []
            question = offer = False
            started = time.time() - elapsed_seconds(ps[agent_pid][3]) if agent_pid in ps else None
            rec = turns.get(sid) or turns.get(pid_) or {}
            if started and (rec.get("t") or 0) < started:  # left by an earlier agent in this pane
                rec = {}
            turn_over = col == "idle"
            if turn_over and (question_re or offer_re):
                # Finished its turn, and the turn ends in a question, a choice or a proposal: that is a request,
                # not a result. It outranks a job the agent left running in the background (found further down):
                # the request is what the user has to see.
                n = int(det["question_lines"])
                asked, offer = request_line(reported_tail(rec, n) or message_tail(screens.get(pid_, ""), n),
                                            question_re, offer_re)
                if asked:
                    col, question, info = "attention", True, "❓ " + asked
            if col != "idle":
                busy_pids.update(kids)  # its children belong to this card, not to PROGRAMS
            if col == "idle":
                if agent_pid:
                    hot = [c for c in kids if ps[c][1] >= thr]
                    wrappers = [c for c in kids if markers and any(m in ps[c][2] for m in markers)]
                    if hot:
                        col, info = "working", f"⏳ child process: {ps[hot[0]][2][:60]}"
                        busy_pids.update(hot)
                    elif wrappers or (bg_re and bg_re.search(screen[-600:])):
                        col, info = "working", waiting_note(max((elapsed_seconds(ps[c][3]) for c in wrappers), default=0))
                        busy_pids.update(wrappers)
            if key:
                info = f"⏳ {marksmod.describe(valid[key], live)[0]}"
            agent_name = p.get("name") or agent_names.get(pid_) or tab
            if not light:
                # What the agent is running: its busy children show up under PROGRAMS too, so a long
                # simulation is visible as a job (with CPU and run time), not only as "agent working".
                # Workers of one job (mpirun ranks, a process pool) share a command line: one card for all.
                jobs: dict[str, list[int]] = {}
                for k in kids:
                    row = ps[k]
                    if (row[1] >= thr and elapsed_seconds(row[3]) >= min_job and not any(m in row[2] for m in markers)
                            and not is_self(row[2].split())):
                        jobs.setdefault(row[2], []).append(k)
                for cmd, pids in jobs.items():
                    cpu = sum(ps[k][1] for k in pids)
                    st.cards.append(Card(column="program", project=proj, name=short_command(cmd.split()),
                                         info=f"CPU {cpu:.0f}%" + (f" ×{len(pids)}" if len(pids) > 1 else "")
                                              + f" · {elapsed(ps[pids[0]][3])} · run by {agent_name}",
                                         workspace=wid, pane=pid_, cwd=p.get("cwd", ""), pid=pids[0]))
            cwd_ = p.get("cwd", "")
            if p.get("agent") == "claude" and not light and not rec and cwd_ not in reports:
                reports[cwd_] = hooksmod.reporting(cwd_)
            said = " ".join(rec["msg"].split())[:300] if turn_over and rec.get("state") == "over" and rec.get("msg") else ""
            # Without a reported turn (just started or resumed, or no hooks) the transcript says what it said last.
            latest = "" if said else agentinfo.last_message(sid)[:300]
            if col == "idle" and not info:
                info = said or latest
            st.cards.append(Card(
                started=started,
                stale=[] if light else [s["file"] for s in agentinfo.stale(p.get("cwd", ""), started)],
                column=col, project=proj, name=agent_name, info=info, workspace=wid, tab=tid, pane=pid_,
                session=sid, agent=p.get("agent", ""), modified=agentinfo.transcript_time(sid),
                last_msg=said or latest, dialog=dialog, question=question, offer=offer, over=turn_over,
                no_hooks=p.get("agent") == "claude" and not light and not rec and not reports[cwd_], cwd=p.get("cwd", "")))
            continue
        prog = [f for f in fg if f.get("name") not in SHELLS and f.get("name") not in HELPERS
                and "herdr " not in (f.get("cmdline") or "")]
        busy_pids.update(f["pid"] for f in fg if f.get("pid"))
        if prog:
            argv = prog[0].get("argv") or [prog[0].get("name", "?")]
            st.cards.append(Card(column="program", project=proj, name=tab, info=" ".join([Path(argv[0]).name, *argv[1:]]),
                                 workspace=wid, tab=tid, pane=pid_, cwd=p.get("cwd", "")))
        elif not light and pid_ in pinfo:
            st.cards.append(Card(column="shell", project=proj, name=tab, info="shell", workspace=wid, tab=tid,
                                 pane=pid_, cwd=p.get("cwd", "")))

    # Standalone heavy processes (e.g. a solver server an agent started and then detached from).
    if not light and watch_re:
        for pid, (_, cpu, cmd, etime) in ps.items():
            if cpu >= thr and pid not in busy_pids and watch_re.search(cmd) and not is_self(cmd.split()):
                cwd = process_cwd(pid)
                proj = project_for_path(cwd, dirs) or (Path(cwd).name if cwd else "?")
                wid = next((w.id for w in st.workspaces if w.label == proj), None)
                st.cards.append(Card(column="program", project=proj, name=short_command(cmd.split()),
                                     info=f"CPU {cpu:.0f}% · {elapsed(etime)}", workspace=wid, cwd=cwd, pid=pid))
                busy_pids.add(pid)

    if drop:
        marksmod.update(lambda d: [d.pop(k, None) for k in drop])
    # Two agents writing in one folder overwrite each other's files (worktrees have separate folders).
    if cfg["conflicts"]["enabled"]:
        # Active = working, or stopped at a permission dialog in the middle of work. An agent that has
        # finished and asks you a question is not writing anything.
        active = [c for c in st.cards if c.agent and c.cwd
                  and (c.column == "working" or (c.column == "attention" and not c.question))]
        per_dir = Counter(c.cwd for c in active)
        for c in active:
            c.conflict = per_dir[c.cwd] - 1
    if cfg["coordination"]["enabled"]:
        co, now = coordmod.load(), time.time()
        shared = coordmod.shared_files(co, now, cfg["coordination"]["recent_minutes"] * 60)
        for c in st.cards:
            key = c.pane if c.pane in co["agents"] else c.session if c.session in co["agents"] else None
            if key and c.agent:
                c.task = co["agents"][key].get("task", "")
                c.same_files = sorted(set(map(tuple, shared.get(key, []))))[:5]
                c.reserved = sum(len(x["paths"]) for x in co["claims"].get(key, []) if x["until"] > now)
        # Who started whom (recorded by the hook when an agent's shell command starts another agent).
        live = {k: c for c in st.cards if c.agent for k in (c.pane, c.session) if k}
        for c in st.cards:
            a = co["agents"].get(c.pane) or co["agents"].get(c.session) or {}
            p = a.get("parent")
            if c.agent and p and p in live and live[p] is not c:
                c.parent = live[p].name
                live[p].workers += 1
    # An agent's own estimate of when it will be done. It ends with the work: dropped once the agent is
    # waiting for input, and when it is long past.
    etas = marksmod.read_json("eta.json")
    if etas:
        now, gone = time.time(), set()
        for c in st.cards:
            key = next((k for k in (c.session, c.pane) if k and k in etas), None)
            if key and c.agent:
                if c.column == "idle":
                    gone.add(key)
                else:
                    c.eta = etas[key].get("due")
        gone |= {k for k, v in etas.items() if now - v.get("due", 0) > 6 * 3600}
        if gone:
            marksmod.update_json("eta.json", lambda d: [d.pop(k, None) for k in gone])
    # One session resumed in two panes: both cards show the same message, question and time.
    by_session: dict[str, list[Card]] = {}
    for c in st.cards:
        if c.agent and c.session:
            by_session.setdefault(c.session, []).append(c)
    for same in by_session.values():
        for c in same if len(same) > 1 else []:
            c.twin = next(o.name for o in same if o is not c)
    signals(st)
    queue = marksmod.read_json("queue.json")
    skills = agentinfo.active_skills([c.session for c in st.cards if c.session and c.agent])
    for c in st.cards:
        if c.pane and c.agent and queue.get(c.pane):
            c.queued = len(queue[c.pane])
        c.skill = skills.get(c.session, "") if c.agent else ""
        c.persona = agentinfo.persona(c.cwd, c.skill) if c.skill else ""
    return st

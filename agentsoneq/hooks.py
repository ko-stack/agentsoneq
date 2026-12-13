"""Agent hooks: `agentsoneq hook` reads a Claude Code hook event on stdin.

  UserPromptSubmit  the prompt becomes the agent's task; the other agents' tasks come back as context;
                    a prompt typed by a person settles the question the agent had put on its card
  PreToolUse        Edit/Write: when another agent changed the file meanwhile, fit the edit to the new
                    version: let it through, merge it, or hand the agent what it needs to combine both
  PostToolUse       Edit/Write: record the change and tell the agents that changed the file before;
                    Read: record that the agent has seen the file, and tell it what another agent
                    changed since it last saw it;
                    Bash: files known to the agents whose modification time moved count as changed
  Stop              the turn is over: its final message goes on the card. With [ask] enforce, a turn that ends
                    with a question or an offer the agent did not put on its card goes on once, so that the
                    agent writes the question out for the user or ends without one
  SessionEnd        forget the agent

A hook must never break the agent: any failure here ends silently with exit 0.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import coord, marks, merge

WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read"}
EVENTS = {
    "UserPromptSubmit": None,
    "PreToolUse": "Edit|Write|MultiEdit|NotebookEdit",
    "PostToolUse": "Edit|Write|MultiEdit|NotebookEdit|Read|Bash",
    "SessionEnd": None,
    "Stop": None,          # the turn is over: its final message goes on the card
    "Notification": None,  # a permission prompt or a question dialog is waiting
}
TURN_MSG = 6000  # characters of the final message kept (its end: that is where a question or an offer stands)
TURN_HEAD = 240  # and of its beginning, on one line: what the other agents are told the agent said last
NEEDS = {"permission_prompt", "elicitation_dialog", "agent_needs_input"}
# A prompt that starts like this was not typed by a person: a command, a finished background task, another
# agent's report, a prompt of ours. It neither answers the agent's question nor becomes its task.
NOT_AN_ANSWER = ("/", "<task-notification", "<agent-message", "[agentsoneq]")
# What an agent is told when its turn ends with a question or an offer that is not on its card ([ask] enforce).
ASK_FIRST = """[agentsoneq] Your reply ends with {what} for the user: “{asked}”. The user follows many agents on one \
board and reads your card first, not your whole reply. Before you stop, do one of these two:
1. You need their answer or go-ahead to go on: end your reply with the question as a section of its own, in the \
user's language, written so that it can be answered without reading the conversation: what has to be decided and why \
now (two or three sentences), the options with what each one costs or changes, the one you recommend, and the \
question itself as the last line. Put that question on your card too:
   agentsoneq ask {pane} "<the question with its options, at most 300 characters>"
2. You need nothing from them (the work is done; it was a courtesy offer or a rhetorical question): reply with one \
line that states the result, with no question and no offer in it.
Do not repeat the rest of your reply."""


def tool_path(ev: dict) -> str | None:
    """Absolute path of the file a tool call reads or writes; None when its input names no file."""
    ti = ev.get("tool_input") or {}
    p = ti.get("file_path") or ti.get("notebook_path")
    return coord.norm(p, ev.get("cwd", "")) if p else None


def herdr_name(cfg: dict, pane: str | None) -> str:
    """The agent's name in Herdr (one quick call, only when a prompt arrives)."""
    if not pane:
        return ""
    from .tools import Herdr  # only needed here; keeps the other hook events light
    snap = Herdr(cfg["herdr_bin"]).snapshot() or {}
    a = next((a for a in snap.get("agents", []) if a.get("pane_id") == pane), {})
    if a.get("name"):
        return a["name"]
    tab = next((t for t in snap.get("tabs", []) if t.get("tab_id") == a.get("tab_id")), {})
    return tab.get("label", "")


def context(event: str, text: str) -> dict | None:
    """Hook output that adds text to the agent's context; None for empty text."""
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}} if text else None


# A shell command that starts another agent through Herdr, and the pane ids Herdr prints for it.
STARTS = re.compile(r"\bherdr\b[^|;&\n]*\b(agent\s+start|tab\s+create|pane\s+split|workspace\s+create)\b")
PANE_ID = re.compile(r"\bw[0-9A-Za-z]+:p\d+\b")


def started_panes(ev: dict, own: str | None) -> list[str]:
    """Panes an agent's shell command opened: the pane ids in a `herdr … agent start / tab create / pane split`
    command and in what it printed, other than the agent's own. They become that agent's children on the board."""
    command = (ev.get("tool_input") or {}).get("command") or ""
    if not STARTS.search(command):
        return []
    out = ev.get("tool_response")
    text = command + " " + (json.dumps(out) if isinstance(out, (dict, list)) else str(out or ""))
    return sorted({p for p in PANE_ID.findall(text) if p != own})


def record_turn(ev: dict, key: str, pane: str | None, now: float) -> None:
    """What the agent itself reports about its turn, for the board (turns.json): working, over with its final
    message, or waiting for a permission or an answer. The board reads this instead of the agent's screen."""
    event = ev.get("hook_event_name")
    if event not in ("UserPromptSubmit", "Stop", "Notification", "PostToolUse", "SessionEnd"):
        return
    kind = ev.get("notification_type") or ""
    if event == "Notification" and kind not in NEEDS:
        return
    if event == "PostToolUse" and not (marks.read_json("turns.json").get(key) or {}).get("need"):
        return  # nothing to clear: no write on every tool call

    def fn(d):
        if event == "SessionEnd":
            d.pop(key, None)
            return
        e = d.setdefault(key, {})
        e.update(session=ev.get("session_id"), pane=pane, t=now)
        if event == "Stop":
            said = ev.get("last_assistant_message") or ""
            # msg for the board, head for the other agents: how the message began says what the agent is doing
            e.update(state="over", msg=said[-TURN_MSG:], head=" ".join(said.split())[:TURN_HEAD], need="",
                     jobs=len(ev.get("background_tasks") or []))  # what it left running in the background
        elif event == "Notification":
            e.update(need=kind, need_text=" ".join((ev.get("message") or "").split())[:300])
        else:  # a prompt arrived or a tool ran: it works, and what it waited for has been given
            e.update(state="working", need="")
            if event == "UserPromptSubmit":  # a turn begins
                e["began"] = now
                e.pop("sent_back", None)
        for k in [k for k, v in d.items() if now - (v.get("t") or 0) > 14 * 86400]:
            d.pop(k)
    marks.update_json("turns.json", fn)


def unattended(rows: list[tuple[int, int, str, str]], pid: int) -> bool:
    """Is the agent that runs this hook one no person reads: a run with -p, or an agent that another agent started
    from its shell (it inherits the pane's id, but the pane's card is not its own)? rows: (pid, ppid, tty, command
    line) of every process; pid: this hook's. True also when no agent is found above the hook: better no question
    put to an agent than one put to the wrong one."""
    by_pid = {r[0]: r for r in rows}
    agents = []
    while pid in by_pid and len(agents) < 2:
        _, pid, _, command = by_pid[pid]
        argv = command.split()
        if argv and (Path(argv[0]).name == "claude" or "/claude/" in argv[0]):
            agents.append(argv)
    return len(agents) != 1 or bool({"-p", "--print"} & set(agents[0]))


def ask_first(cfg: dict, ev: dict, key: str, pane: str | None, now: float) -> dict | None:
    """[ask] enforce: the turn ends with a question or an offer that the agent did not put on its card. Sent back
    once a turn, it either writes the question out for the user and puts it on the card, or ends with neither.
    Returns the hook output that keeps the agent going, or None to let the turn end."""
    if ev.get("hook_event_name") != "Stop" or not pane or not cfg["ask"]["enforce"] or ev.get("stop_hook_active"):
        return None
    rec = marks.read_json("turns.json").get(key) or {}
    if rec.get("sent_back"):
        return None
    from .collect import compile_any, reported_tail, request_line  # the board's own reading of a final message
    det = cfg["detect"]
    tail = reported_tail({"state": "over", "msg": (ev.get("last_assistant_message") or "")[-TURN_MSG:]}, int(det["question_lines"]))
    asked, offer = request_line(tail, compile_any(det["question_patterns"]), compile_any(det["offer_patterns"]))
    if not asked:
        return None
    asks = marks.read_json("asks.json")
    mine = next((asks[k] for k in (ev.get("session_id"), key) if k and k in asks), None)
    if mine and (mine.get("t", 0) >= rec.get("began", now) or not mine.get("armed")):
        return None  # asked on its card in this turn
    from .tools import tty_processes
    if unattended(tty_processes(), os.getpid()):
        return None
    marks.update_json("turns.json", lambda d: d.setdefault(key, {}).update(sent_back=now))
    return {"decision": "block", "reason": ASK_FIRST.format(
        what="an offer or a proposal" if offer else "a question", asked=asked[:300], pane=pane)}


def answered(ev: dict, key: str) -> None:
    """A prompt typed by a person settles the question the agent had put on its card (`agentsoneq ask`), also
    when it arrives while the agent is still working. A finished background task or a prompt of ours does not."""
    prompt = (ev.get("prompt") or "").lstrip()
    if ev.get("hook_event_name") != "UserPromptSubmit" or not prompt or prompt.startswith(NOT_AN_ANSWER):
        return
    keys = {k for k in (key, ev.get("session_id")) if k}
    if keys & set(marks.read_json("asks.json")):
        marks.update_json("asks.json", lambda d: [d.pop(k, None) for k in keys])


def catch_up(cfg: dict, d: dict, key: str, path: str, now: float) -> str:
    """The agent reads a file that another agent changed since it last saw it: what changed, and for which task.
    Where Claude Code itself refuses an edit of a file that changed since the agent read it, before any hook sees
    the edit (seen with 2.1.337 for edits made from a script), this read is where the agent learns what it has to
    build on. Empty when nobody else changed the file since, or when there is no record of what the agent saw.
    Call it before the agent's snapshot is replaced."""
    if cfg["coordination"]["stale_writes"] == "off":
        return ""
    mine = max(d["reads"].get(key, {}).get(path, 0), d["writes"].get(path, {}).get(key, 0))
    newer = sorted(((t, k) for k, t in d["writes"].get(path, {}).items() if k != key and t > mine), reverse=True)
    if not mine or not newer:
        return ""
    base = merge.load_snapshot(key, path)
    try:
        if base is None or os.path.getsize(path) > merge.MAX_BYTES:
            return ""
        current = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    if base == current:
        return ""
    t, other = newer[0]
    who = coord.name_of(d, other) + (f" (and {len(newer) - 1} more)" if len(newer) > 1 else "")
    task, name = (d["agents"].get(other) or {}).get("task", ""), Path(path).name
    return (f"[agentsoneq] Agent {who} changed {name} {int((now - t) // 60)} min ago"
            + (f" while working on: “{task[:160]}”" if task else "")
            + ". What changed since you last saw the file:\n" + merge.their_diff(base, current, name)
            + "\nBuild on this version. If your change and theirs contradict each other, tell the user.")


def handle(cfg: dict, ev: dict) -> dict | None:
    """Returns the JSON to print for Claude Code, or None."""
    event, session, cwd = ev.get("hook_event_name"), ev.get("session_id"), ev.get("cwd", "")
    key = coord.agent_key(session)
    if not key:
        return None
    now = time.time()
    pane = os.environ.get("HERDR_PANE_ID")
    back = ask_first(cfg, ev, key, pane, now)
    if back:
        return back  # the turn goes on: it is not over yet
    record_turn(ev, key, pane, now)
    answered(ev, key)
    if not cfg["coordination"]["enabled"] or event in ("Stop", "Notification"):
        return None

    if event == "UserPromptSubmit":
        prompt = " ".join((ev.get("prompt") or "").split())
        name = herdr_name(cfg, pane)

        def fn(d):
            """Record the agent and, when a person typed the prompt, its new task; returns its notices and the briefing."""
            coord.prune(d, now)
            a = coord.touch_agent(d, key, now, session=session, pane=pane, cwd=cwd, name=name)
            if prompt and not prompt.startswith(NOT_AN_ANSWER):
                coord.set_task(a, prompt[:300], now)
            brief = coord.briefing(d, key, cwd, now, cfg, marks.read_json("turns.json")) if cfg["coordination"]["share_tasks"] else ""
            return "\n".join(x for x in (coord.take_notices(d, key), brief) if x)
        text = coord.update(fn)
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}} if text else None

    if event == "SessionEnd":
        coord.update(lambda d: coord.end(d, key, now))
        return None

    tool = ev.get("tool_name")
    co = cfg["coordination"]
    window = co["recent_minutes"] * 60 if co["stale_writes"] != "off" else 0  # whose change counts as fresh
    if event == "PostToolUse" and tool == "Bash":
        def fn(d):
            """Count files the shell command changed as this agent's; returns its notices."""
            coord.touch_agent(d, key, now, session=session, pane=pane, cwd=cwd)
            coord.record_shell_changes(d, key, cwd, now, window)
            for child in started_panes(ev, pane):
                coord.touch_agent(d, child, now, parent=key)
            return coord.take_notices(d, key)
        return context(event, coord.update(fn))
    path = tool_path(ev)
    if not path:
        return None

    if event == "PreToolUse" and tool in WRITE_TOOLS:
        d = coord.load()
        verdict, msg = coord.check_write(d, key, path, now, cfg)
        if verdict == "deny":
            return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                           "permissionDecisionReason": "[agentsoneq] " + msg}}
        if verdict == "warn":
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "[agentsoneq] " + msg}}
        if verdict == "stale":
            return judge(cfg, ev, d, key, path, now)
        return None

    if event == "PostToolUse":
        news = catch_up(cfg, coord.load(), key, path, now) if tool in READ_TOOLS else ""
        if tool in WRITE_TOOLS or tool in READ_TOOLS:
            merge.save_snapshot(key, path)  # the version this agent now knows

        def fn(d):
            """Record the write or the read; returns the agent's notices."""
            coord.touch_agent(d, key, now, session=session, pane=pane, cwd=cwd)
            if tool in WRITE_TOOLS:
                if window:
                    coord.tell_others(d, key, path, now, window)
                coord.record_write(d, key, path, now)
            elif tool in READ_TOOLS:
                coord.record_read(d, key, path, now)
            return coord.take_notices(d, key)
        return context(event, "\n".join(x for x in (news, coord.update(fn)) if x))
    return None


def judge(cfg: dict, ev: dict, d: dict, key: str, path: str, now: float) -> dict | None:
    """Another agent changed the file since this one read it: fit this edit to the file as it is now."""
    event, tool, ti = ev["hook_event_name"], ev.get("tool_name"), ev.get("tool_input") or {}
    mine = max(d["reads"].get(key, {}).get(path, 0), d["writes"].get(path, {}).get(key, 0))
    t, other = max((t, k) for k, t in d["writes"].get(path, {}).items() if k != key and t > mine)
    who, task = coord.name_of(d, other), (d["agents"].get(other) or {}).get("task", "")
    me, my_task = coord.name_of(d, key), (d["agents"].get(key) or {}).get("task", "")
    name = Path(path).name
    base = merge.load_snapshot(key, path)
    try:
        current = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        current, base = "", None
    margin = int(cfg["coordination"]["merge_margin_lines"])
    if tool == "Edit":
        verdict, why = merge.analyze_edit(base, current, ti.get("old_string", ""), ti.get("new_string", ""),
                                          bool(ti.get("replace_all")), margin)
    elif tool == "MultiEdit":
        results = [merge.analyze_edit(base, current, e.get("old_string", ""), e.get("new_string", ""),
                                      bool(e.get("replace_all")), margin) for e in ti.get("edits") or []]
        rank = {"unknown": 0, "conflict": 1, "adjacent": 2, "compatible": 3}
        verdict, why = min(results, key=lambda r: rank[r[0]], default=("compatible", "nothing to change"))
    elif tool == "Write":
        verdict, why = merge.analyze_write(base, current, ti.get("content", ""))
    else:
        verdict, why = "unknown", "this kind of edit cannot be checked"
    head = (f"[agentsoneq] Agent {who} changed {name} {int((now - t) // 60)} min ago"
            + (f" while working on: “{task[:160]}”" if task else "") + ". ")
    diff = merge.their_diff(base, current, name) if base is not None and base != current else ""
    shown = f"\nTheir change:\n{diff}" if diff else ""
    about_me = f"Agent {me}" + (f" (task: “{my_task[:120]}”)" if my_task else "")

    def tell_other(text: str) -> None:  # the other agent hears about it at its next step
        """Leave a notice for the other agent."""
        coord.update(lambda dd: coord.add_notice(dd, other, f"[agentsoneq] {about_me} {text}"))

    out = {"hookEventName": event}
    if verdict == "compatible" and not diff:
        return None
    if verdict in ("compatible", "adjacent"):
        care = ("Check the result: the two changes sit next to each other and must make sense together. "
                if verdict == "adjacent" else "")
        out["additionalContext"] = (head + f"Checked: {why}. Your edit is applied on top of their version. " + care
                                    + "If your change and theirs contradict each other, tell the user." + shown)
        tell_other(f"edited {name} after you, {'right next to' if verdict == 'adjacent' else 'away from'} the lines "
                   f"you changed. Both changes are in the file; read it again before your next edit there.")
    elif verdict == "merged":
        # Claude Code itself refuses a whole-file write over a file that changed since it was read, so
        # the agent has to read again anyway. Tell it that the two versions do combine, and how.
        out["permissionDecision"] = "deny"
        out["permissionDecisionReason"] = (
            head + "You are writing the whole file from an older version, which would drop their change. Checked: "
            "their change and yours are in different places, so both fit. Read the file again and write your "
            "version on top of theirs (or use small edits instead of rewriting the file)." + shown)
    elif verdict == "conflict":
        out["permissionDecision"] = "deny"
        out["permissionDecisionReason"] = (
            head + f"Your edit cannot be applied as written: {why}. Combine the two: read the file again and make one "
            f"edit that keeps what they did and adds what you need. Their task tells you what their change is for. "
            f"Only if the two goals truly exclude each other, stop and tell the user which one to keep." + shown)
        tell_other(f"needs to change the same lines of {name} that you changed and was asked to build on your version. "
                   f"Read the file again before your next edit there.")
    else:
        out["permissionDecision"] = "deny"
        out["permissionDecisionReason"] = head + "Read the file again so your edit builds on their version, then retry."
    return {"hookSpecificOutput": out}


def main(cfg: dict) -> int:
    """Read one hook event from stdin and print the answer for Claude Code. Always returns 0 and swallows every
    error, so a failing hook never breaks the agent."""
    try:
        out = handle(cfg, json.load(sys.stdin))
        if out:
            print(json.dumps(out, ensure_ascii=False))
    except Exception:
        pass
    return 0


# -- installing the hooks into a Claude Code settings file -----------------------------
def command() -> str:
    """The shell command of the hook: the launcher next to this package if it exists, else agentsoneq from PATH.
    Quoted when the path has a space in it."""
    launcher = Path(__file__).resolve().parent.parent / "bin" / "agentsoneq"
    exe = str(launcher) if launcher.exists() else (shutil.which("agentsoneq") or "agentsoneq")
    return f'"{exe}" hook' if " " in exe else f"{exe} hook"


def is_ours(cmd: str) -> bool:
    """Is this hook command agentsoneq's own?"""
    return "agentsoneq" in cmd and cmd.rstrip().rstrip("'\"").endswith(" hook")


def reporting(cwd: str) -> bool:
    """Do the Claude Code settings that apply in cwd (user, project, local) have our Stop hook, so that an agent
    started there reports the end of its turn?"""
    from . import agentinfo
    return any(h["event"] == "Stop" and is_ours(h["run"]) for h in agentinfo.hooks(cwd))


def start_args(kind: str, cwd: str) -> list[str]:
    """Extra arguments for an agent the board starts: for Claude Code in a folder without our hooks, a settings
    file with them (written to the state directory), so that the agent reports to the board anyway."""
    if kind != "claude" or reporting(cwd):
        return []
    path = marks.private_dir() / "agent-hooks.json"
    text = json.dumps(snippet(), indent=2) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return ["--", "--settings", str(path)]


def snippet() -> dict:
    """The hooks section for a Claude Code settings.json: one command hook per event in EVENTS, with a 10 s timeout."""
    hooks = {}
    for event, matcher in EVENTS.items():
        group = {"hooks": [{"type": "command", "command": command(), "timeout": 10}]}
        if matcher:
            group = {"matcher": matcher, **group}
        hooks[event] = [group]
    return {"hooks": hooks}


def install(settings: Path) -> str:
    """Merge the hooks into a settings.json (a backup is written next to it). Idempotent."""
    data = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    before = json.dumps(data, sort_keys=True)
    hooks = data.setdefault("hooks", {})
    ours = lambda h: is_ours(h.get("command", ""))
    added = 0
    for event, groups in snippet()["hooks"].items():
        have = hooks.setdefault(event, [])
        # Replace our own entries (an upgrade may change the matcher); leave everybody else's alone.
        for g in have:
            g["hooks"] = [h for h in g.get("hooks", []) if not ours(h)]
        have[:] = [g for g in have if g.get("hooks")] + groups
        added += 1
    if json.dumps(data, sort_keys=True) == before:
        return f"{settings}: hooks already installed"
    if settings.exists():
        shutil.copy2(settings, settings.with_name(settings.name + f".bak-{time.strftime('%Y-%m-%d')}"))
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return f"{settings}: added hooks for {added} events (restart running agents to pick them up)"

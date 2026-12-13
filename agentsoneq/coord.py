"""Coordination between agents that share files: who does what, who touched which file.

Three mechanisms, all fed by agent hooks (see hooks.py) and stored in one local state file:

  tasks    every prompt an agent receives becomes its current task; a new prompt is answered
           with the tasks of the other agents active in the same project, so overlap is noticed
           before work starts.
  stale    when another agent changed the file after this agent last read it, the edit is analyzed
           (merge.py): it goes through if it does not touch what the other changed, and is refused
           with the other's diff if it does. Nothing is locked. Where Claude Code refuses such an
           edit by itself before the hook sees it, the agent gets the other's diff and task when it
           reads the file again (hooks.catch_up).
  claims   an agent can announce the paths it is working on (agentsoneq claim). Others are told
           when they edit there; nobody is locked out unless [coordination] claims = "block".
  notices  when one agent changes a file another one changed recently, the other hears about it at its
           next step (tell_others).

Checks happen when the file is written, not at commit time, so nothing is overwritten silently.
"""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path

from . import marks as store
from . import merge as mergemod

FILE = "coord.json"
KEEP = 24 * 3600


def agent_key(session: str | None = None) -> str | None:
    """Herdr pane id when the agent runs in Herdr (stable and matches the board), else the session id."""
    return os.environ.get("HERDR_PANE_ID") or session


def empty() -> dict:
    """A coordination state with every section present and empty."""
    return {"agents": {}, "claims": {}, "writes": {}, "reads": {}, "mtimes": {}, "notices": {}}


def load() -> dict:
    """The coordination state, read without the lock; sections missing in the file are empty."""
    return {**empty(), **store.read_json(FILE)}


def update(fn):
    """Read-modify-write of the coordination state under the lock. Returns what fn(d) returns."""
    def wrapped(d):
        """Fill in missing sections before fn sees the state."""
        for k, v in empty().items():
            d.setdefault(k, v)
        return fn(d)
    return store.update_json(FILE, wrapped)


def norm(path: str, cwd: str = "") -> str:
    """Absolute, normalized form of a path; a relative one is taken from cwd (default: the current directory)."""
    p = Path(path).expanduser()
    return os.path.normpath(p if p.is_absolute() else Path(cwd or os.getcwd()) / p)


def name_of(d: dict, key: str) -> str:
    """Display name of an agent: its recorded name, else its key (a long session id is shortened)."""
    a = d["agents"].get(key) or {}
    return a.get("name") or (f"session {key[:8]}" if len(key) > 20 else key)


def prune(d: dict, now: float) -> None:
    """Drop what is older than KEEP: agents not seen since, writes, reads, the mtimes and snapshots nobody needs
    any more, and expired claims."""
    for key in [k for k, a in d["agents"].items() if now - a.get("seen", 0) > KEEP]:
        forget(d, key)
    for path in [p for p, w in d["writes"].items() if all(now - t > KEEP for t in w.values())]:
        d["writes"].pop(path)
    seen = {p for r in d["reads"].values() for p, t in r.items() if now - t <= KEEP} | set(d["writes"])
    for path in [p for p in d["mtimes"] if p not in seen]:
        d["mtimes"].pop(path)
    for key in list(d["reads"]):
        d["reads"][key] = {p: t for p, t in d["reads"][key].items() if now - t <= KEEP}
    mergemod.prune_snapshots(now)
    for key, cl in list(d["claims"].items()):
        d["claims"][key] = [c for c in cl if c["until"] > now]
        if not d["claims"][key]:
            d["claims"].pop(key)


def forget(d: dict, key: str) -> None:
    """Remove every trace of an agent: its record, claims, reads, notices and its entries in writes."""
    d["agents"].pop(key, None)
    d["claims"].pop(key, None)
    d["reads"].pop(key, None)
    d["notices"].pop(key, None)
    for w in d["writes"].values():
        w.pop(key, None)


def end(d: dict, key: str, now: float) -> None:
    """The agent's session ended: it holds nothing and does nothing any more, but what it changed
    stays on record until it ages out, so others still learn that a file moved under them."""
    d["claims"].pop(key, None)
    a = d["agents"].get(key)
    if a:
        a.pop("task", None)
        a["ended"] = now


def touch_agent(d: dict, key: str, now: float, **fields) -> dict:
    """Mark the agent as seen now (and not ended) and update its record with the non-empty fields. Returns the record."""
    a = d["agents"].setdefault(key, {})
    a.pop("ended", None)
    a.update({k: v for k, v in fields.items() if v})
    a["seen"] = now
    return a


# -- claims --------------------------------------------------------------------
def covers(claim_path: str, path: str) -> bool:
    """A claim on a folder covers everything in it; glob patterns are matched on the full path."""
    return path == claim_path or path.startswith(claim_path.rstrip(os.sep) + os.sep) or fnmatch.fnmatch(path, claim_path)


def claim_holder(d: dict, key: str, path: str, now: float) -> tuple[str, dict] | None:
    """(other agent's key, claim) for an unexpired claim of somebody else that covers path; None when there is none."""
    for other, claims in d["claims"].items():
        if other == key:
            continue
        for c in claims:
            if c["until"] > now and any(covers(p, path) for p in c["paths"]):
                return other, c
    return None


def add_claim(d: dict, key: str, paths: list[str], note: str, ttl_min: float, now: float) -> list[tuple[str, str]]:
    """Reserve paths. Returns [(path, holder name)] for paths somebody else already holds (not reserved)."""
    taken, free = [], []
    for p in paths:
        h = claim_holder(d, key, p, now)
        if h:
            taken.append((p, name_of(d, h[0])))
        else:
            free.append(p)
    if free:
        d["claims"].setdefault(key, []).append({"paths": free, "note": note, "t": now, "until": now + ttl_min * 60})
    return taken


# -- the write check ----------------------------------------------------------
def check_write(d: dict, key: str, path: str, now: float, cfg: dict) -> tuple[str, str]:
    """('allow' | 'warn' | 'deny' | 'stale', message for the agent). 'stale' (mode "merge") means another
    agent changed the file since this one read it and the caller should analyze whether the edit still fits."""
    co = cfg["coordination"]
    announced = ""
    held = claim_holder(d, key, path, now)
    if held and co["claims"] != "off":
        other, c = held
        left = int((c["until"] - now) // 60) + 1
        msg = (f"{Path(path).name} is reserved by agent {name_of(d, other)}"
               + (f" (task: {c['note']})" if c.get("note") else "") + f" for another {left} min. ")
        if co["claims"] == "block":
            return "deny", msg + ("Do not edit it. Work on something else, or tell the user that you need this file. "
                                  "`agentsoneq claims` lists who holds what.")
        if key not in d["writes"].get(path, {}):  # say it once per file, not on every edit
            announced = msg.replace("is reserved by", "is in the area announced by") + (
                "Your edit is applied. Keep it compatible with their task, and mention in your report that you changed it.")
    if co["stale_writes"] != "off":
        mine = max(d["reads"].get(key, {}).get(path, 0), d["writes"].get(path, {}).get(key, 0))
        window = co["recent_minutes"] * 60
        newer = [(t, k) for k, t in d["writes"].get(path, {}).items() if k != key and t > mine and now - t <= window]
        if newer:
            t, other = max(newer)
            task = (d["agents"].get(other) or {}).get("task", "")
            msg = (f"Agent {name_of(d, other)} changed {Path(path).name} {int((now - t) // 60)} min ago"
                   + (f" while working on: “{task[:160]}”" if task else "")
                   + ". Read the file again so your edit builds on their version, then retry. "
                     "If both of you need to keep changing this file, tell the user.")
            return {"block": "deny", "warn": "warn"}.get(co["stale_writes"], "stale"), msg
    return ("warn", announced) if announced else ("allow", "")


def mtime(path: str) -> float:
    """Modification time of a file; 0.0 when it does not exist or cannot be read."""
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def record_write(d: dict, key: str, path: str, now: float) -> None:
    """Note that the agent changed the file now, and the modification time the file has after it."""
    d["writes"].setdefault(path, {})[key] = now
    d["mtimes"][path] = mtime(path)


def record_read(d: dict, key: str, path: str, now: float) -> None:
    """Note that the agent has read the file now. Past 2000 reads per agent only the newest 1500 are kept."""
    d["mtimes"][path] = mtime(path)  # the agent has seen the file as it is now, whoever changed it
    r = d["reads"].setdefault(key, {})
    r[path] = now
    if len(r) > 2000:  # keep the newest
        for p, _ in sorted(r.items(), key=lambda kv: kv[1])[: len(r) - 1500]:
            r.pop(p)


def tell_others(d: dict, key: str, path: str, now: float, window: float) -> list[str]:
    """This agent is changing the file: leave a notice for every agent that changed it within the last window
    seconds and has had it in front of it since this agent's previous change. So an agent hears once per run of
    edits, not once per edit. Call it before the change is recorded. Returns the keys of those told."""
    w = d["writes"].get(path, {})
    before = w.get(key, 0)
    me, name = name_of(d, key), Path(path).name
    task = (d["agents"].get(key) or {}).get("task", "")
    told = []
    for other, t in w.items():
        if other == key or now - t > window:
            continue
        if max(t, d["reads"].get(other, {}).get(path, 0)) <= before:
            continue  # it heard of this agent's earlier change and has not looked at the file since
        if any(f"Agent {me}" in n and name in n for n in d["notices"].get(other, [])):
            continue  # the edit check has told it already
        add_notice(d, other, f"[agentsoneq] Agent {me}" + (f" (task: “{task[:120]}”)" if task else "")
                   + f" changed {name} after you. Read it again before your next edit there.")
        told.append(other)
    return told


def record_shell_changes(d: dict, key: str, cwd: str, now: float, window: float = 0.0) -> list[str]:
    """After an agent's shell command: files that agents know about (read or changed recently) and
    whose modification time moved are counted as changed by this agent. Shell edits (sed -i, >>,
    a formatter, a script) bypass the edit tools, and this is how they are still noticed. With a
    window, the agents that changed such a file within it are told (see tell_others)."""
    changed = []
    for path, known in list(d["mtimes"].items()):
        if not related(os.path.dirname(path), cwd) and not path.startswith(cwd.rstrip(os.sep) + os.sep):
            continue
        m = mtime(path)
        if m == 0.0:
            d["mtimes"].pop(path)       # deleted
        elif m > known + 1e-6:
            if window:
                tell_others(d, key, path, now, window)
            d["writes"].setdefault(path, {})[key] = now
            d["mtimes"][path] = m
            changed.append(path)
    return changed


# -- notices: what an agent should hear at its next step -------------------------------------
def add_notice(d: dict, key: str, text: str) -> None:
    """Queue a message for an agent that is known and has not ended; only its last five are kept."""
    if key in d["agents"] and not d["agents"][key].get("ended"):
        d["notices"].setdefault(key, []).append(text)
        del d["notices"][key][:-5]


def take_notices(d: dict, key: str) -> str:
    """The agent's pending notices as one text; they are removed."""
    return "\n".join(d["notices"].pop(key, []))


# -- awareness -------------------------------------------------------------------
def related(a: str, b: str) -> bool:
    """Two working directories belong together when one contains the other."""
    if not a or not b:
        return False
    a, b = a.rstrip(os.sep) + os.sep, b.rstrip(os.sep) + os.sep
    return a.startswith(b) or b.startswith(a)


def files_of(d: dict, key: str, now: float, window: float) -> list[str]:
    """Files the agent changed within the last window seconds, sorted."""
    return sorted(p for p, w in d["writes"].items() if now - w.get(key, 0) <= window)


FOLLOW_UP_WORDS = 3   # a prompt of at most this many words goes on with the task: "yes", "try it", "go ahead"


def set_task(a: dict, prompt: str, now: float) -> None:
    """A person's prompt becomes the agent's task. A prompt of a few words ("yes, do it") tells another agent
    nothing about the work: then the task stays, and the prompt is kept beside it as what was said since."""
    if a.get("task") and len(prompt.split()) <= FOLLOW_UP_WORDS:
        a.update(then=prompt, then_t=now)
        return
    a.update(task=prompt, task_t=now)
    a.pop("then", None)
    a.pop("then_t", None)


def others(d: dict, key: str, cwd: str, now: float, cfg: dict, turns: dict | None = None) -> list[dict]:
    """Other agents recently active in the same project: [{key, name, task, then, said, age_min, files, claims}].
    turns: what the agents reported about their turns (turns.json); said is how an agent's last message began."""
    active = cfg["coordination"]["active_minutes"] * 60
    out = []
    for k, a in d["agents"].items():
        if k == key or a.get("ended") or now - a.get("seen", 0) > active or not related(a.get("cwd", ""), cwd):
            continue
        claims = [p for c in d["claims"].get(k, []) if c["until"] > now for p in c["paths"]]
        files = files_of(d, k, now, active)
        if a.get("task") or claims or files:
            asked = max(a.get("task_t", 0), a.get("then_t", 0)) or a.get("seen", now)
            out.append({"key": k, "name": a.get("name") or k, "task": a.get("task", ""), "then": a.get("then", ""),
                        "said": ((turns or {}).get(k) or {}).get("head", ""),
                        "age_min": int((now - asked) // 60), "files": files, "claims": claims})
    return sorted(out, key=lambda o: o["age_min"])


def briefing(d: dict, key: str, cwd: str, now: float, cfg: dict, turns: dict | None = None) -> str:
    """Text added to an agent's new prompt: what the others are doing. Empty when it is alone."""
    rows = others(d, key, cwd, now, cfg, turns)
    if not rows:
        return ""
    short = lambda p: os.path.relpath(p, cwd) if related(os.path.dirname(p), cwd) else p
    lines = ["[agentsoneq] Other agents are working in this project right now. Before you start, check whether "
             "your task overlaps with one of theirs. If it does, tell the user instead of doing the same work twice. "
             "Do not edit files they reserved."]
    for o in rows[:8]:
        line = f"- {o['name']}, {o['age_min']} min ago: “{o['task'][:200]}”" if o["task"] else f"- {o['name']}"
        if o["then"]:
            line += f", then: “{o['then'][:80]}”"
        if o["said"]:
            line += f" · its last message began: “{o['said'][:200]}”"
        if o["files"]:
            line += " · editing: " + ", ".join(short(p) for p in o["files"][:6])
        if o["claims"]:
            line += " · reserved: " + ", ".join(short(p) for p in o["claims"][:6])
        lines.append(line)
    return "\n".join(lines)


def shared_files(d: dict, now: float, window: float) -> dict[str, list[tuple[str, str]]]:
    """{agent key: [(file name, other agent's name)]} for files two agents both changed recently."""
    out: dict[str, list[tuple[str, str]]] = {}
    for path, w in d["writes"].items():
        recent = [k for k, t in w.items() if now - t <= window]
        if len(recent) > 1:
            for k in recent:
                out.setdefault(k, []).extend((Path(path).name, name_of(d, o)) for o in recent if o != k)
    return out

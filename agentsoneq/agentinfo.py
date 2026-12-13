"""What an agent has to work with: hooks, MCP servers, skills, subagents, plugins, permissions and
instruction files, read from the files Claude Code itself reads.

This is the *configured* state. A session loads most of it when it starts, so a file changed later
is not in effect yet; stale() finds those, and the views flag the session for a restart.
Secrets are never shown: for MCP servers only the command or the URL without its query string.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

HOME = Path.home()
TRANSCRIPTS = HOME / ".claude" / "projects"  # <folder>/<session id>.jsonl
SKILL_RE = re.compile(rb'"attributionSkill":"([^"\\]+)"')


def short(p: str | Path) -> str:
    """Path as text, with the home directory written as ~."""
    s = str(p)
    return "~" + s[len(str(HOME)):] if s == str(HOME) or s.startswith(str(HOME) + os.sep) else s


def load_json(p: Path) -> dict:
    """A JSON object from a file; {} when it is missing, unreadable or not an object."""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def settings_files(cwd: str) -> list[tuple[str, Path]]:
    """(scope, path) of the Claude Code settings files that apply in cwd: user, project, local."""
    c = Path(cwd)
    return [("user", HOME / ".claude" / "settings.json"), ("project", c / ".claude" / "settings.json"),
            ("local", c / ".claude" / "settings.local.json")]


def ancestors(cwd: str) -> list[Path]:
    """cwd and its parents, up to (not including) the home directory or the filesystem root."""
    out, p = [], Path(cwd)
    while p != p.parent and p != HOME:
        out.append(p)
        p = p.parent
    return out


def hooks(cwd: str) -> list[dict]:
    """Hooks from all settings files, one entry per command: [{event, matcher, run, scope}]."""
    out = []
    for scope, f in settings_files(cwd):
        for event, groups in (load_json(f).get("hooks") or {}).items():
            for g in groups if isinstance(groups, list) else []:
                for h in g.get("hooks") or []:
                    what = h.get("command") or h.get("url") or h.get("prompt") or h.get("type", "?")
                    out.append({"event": event, "matcher": g.get("matcher") or "*", "run": " ".join(str(what).split()),
                                "scope": scope})
    return out


def mcp_servers(cwd: str) -> list[dict]:
    """MCP servers of the project (.mcp.json), then the local and the user's from ~/.claude.json: [{name, type, run, scope}].
    run is the program name with its first arguments, or the URL without its query string."""
    def rows(servers: dict, scope: str) -> list[dict]:
        """One entry per server of an mcpServers table."""
        out = []
        for name, s in (servers or {}).items():
            if not isinstance(s, dict):
                continue
            if s.get("url"):
                run = str(s["url"]).split("?")[0]
            else:
                run = " ".join([Path(str(s.get("command", "?"))).name, *map(str, (s.get("args") or [])[:4])])
            out.append({"name": name, "type": s.get("type") or ("http" if s.get("url") else "stdio"), "run": run,
                        "scope": scope})
        return out
    state = load_json(HOME / ".claude.json")
    local = ((state.get("projects") or {}).get(cwd) or {}).get("mcpServers")
    return (rows(load_json(Path(cwd) / ".mcp.json").get("mcpServers"), "project (.mcp.json)")
            + rows(local, "local") + rows(state.get("mcpServers"), "user"))


def named_dirs(cwd: str, sub: str, pattern: str) -> list[dict]:
    """Skills or subagents from every .claude/<sub> between cwd and home, then the user's own."""
    out, seen = [], set()
    for base in [*ancestors(cwd), HOME]:
        d = base / ".claude" / sub
        try:
            entries = sorted(d.glob(pattern))
        except OSError:
            continue
        for e in entries:
            name = e.parent.name if e.name == "SKILL.md" else e.stem
            if name not in seen:
                seen.add(name)
                out.append({"name": name, "from": "user" if base == HOME else short(base)})
    return out


def permissions(cwd: str) -> dict:
    """Default permission mode (the last settings file that sets one wins) and the number of allow, ask and deny rules
    over all settings files."""
    out = {"mode": "", "allow": 0, "ask": 0, "deny": 0}
    for _, f in settings_files(cwd):
        p = load_json(f).get("permissions") or {}
        out["mode"] = p.get("defaultMode") or out["mode"]
        for k in ("allow", "ask", "deny"):
            out[k] += len(p.get(k) or [])
    return out


def plugins(cwd: str) -> list[str]:
    """Names of the enabled plugins; a later settings file overrides an earlier one."""
    on: dict[str, bool] = {}
    for _, f in settings_files(cwd):
        on.update({k: bool(v) for k, v in (load_json(f).get("enabledPlugins") or {}).items()})
    return sorted(k for k, v in on.items() if v)


def instructions(cwd: str) -> list[dict]:
    """CLAUDE.md, CLAUDE.local.md and AGENTS.md files in cwd and its parents below home, then in ~/.claude: [{file, lines}]."""
    out = []
    for base in [*ancestors(cwd), HOME / ".claude"]:
        for name in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"):
            f = base / name
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    n = sum(1 for _ in fh)
            except OSError:
                continue
            out.append({"file": short(f), "lines": n})
    return out


def active_skills(sessions: list[str]) -> dict[str, str]:
    """The skill each session is working under: the last one its transcript attributes a message to.

    Transcripts grow to tens of megabytes, so each is read once and then only from where the last
    read stopped; the position is kept in the state directory, shared by the board and the bar.
    """
    from . import marks
    cache = marks.read_json("skills.json")
    new: dict[str, dict] = {}
    for sid in sessions:
        e = dict(cache.get(sid) or {})
        try:
            path = Path(e["path"]) if e.get("path") else next(TRANSCRIPTS.glob(f"*/{sid}.jsonl"), None)
            if path is None:
                continue
            size = path.stat().st_size
            start = e.get("offset", 0)
            if size < start:
                start, e["skill"] = 0, ""
            if size > start:
                with open(path, "rb") as f:
                    f.seek(max(start - 80, 0))  # a match may straddle the previous end
                    found = SKILL_RE.findall(f.read())
                if found:
                    e["skill"] = found[-1].decode("utf-8", "replace")
        except OSError:
            continue
        new[sid] = {"path": str(path), "offset": size, "skill": e.get("skill", "")}
    if new != cache:
        marks.update_json("skills.json", lambda d: (d.clear(), d.update(new)))
    return {sid: e["skill"] for sid, e in new.items() if e["skill"]}


# "Mary, the Business Analyst", "Smithy the Toolsmith builds ...", or later in the text: "... asks to talk to Mary"
def transcript(sid: str | None) -> Path | None:
    """The transcript file of a session; None when there is none."""
    if not sid or not re.fullmatch(r"[\w-]+", sid):
        return None
    return next(TRANSCRIPTS.glob(f"*/{sid}.jsonl"), None)


_times: dict[Path, tuple[tuple[int, int], str | None]] = {}  # transcript -> ((size, mtime), time found): read again only when it changed


def transcript_time(sid: str | None, tail: int = 256 * 1024) -> str | None:
    """When the agent was last active in a session, as an ISO time: the time of the last entry it wrote itself (a
    message, a tool call). Not the file's modification time: Claude Code keeps writing its own notes into the
    transcript of an idle session (cost figures, a compaction while idle), and a conversation that ended a week
    ago would look minutes old. Before the agent's first entry, the time of the last dated entry; None without a
    transcript or when the last `tail` bytes (then the last 16 times as many) hold no dated entry."""
    path = transcript(sid)
    try:
        st = path.stat()
    except (AttributeError, OSError):
        return None
    stamp = (st.st_size, st.st_mtime_ns)
    if _times.get(path, (None,))[0] != stamp:
        found = None
        for n in (tail, tail * 16):
            found = _last_time(path, st.st_size, n)
            if found or n >= st.st_size:
                break
        _times[path] = (stamp, found)
    return _times[path][1]


def _last_time(path: Path, size: int, tail: int) -> str | None:
    """transcript_time for the last `tail` bytes of the file."""
    try:
        with open(path, "rb") as f:
            f.seek(max(size - tail, 0))
            lines = f.read().splitlines()
    except OSError:
        return None
    any_time = None
    for raw in reversed(lines):
        if b'"timestamp"' not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue  # the first line of the tail is cut
        if not isinstance(entry, dict) or not isinstance(entry.get("timestamp"), str) or entry.get("isSidechain"):
            continue
        if entry.get("type") == "assistant":
            return entry["timestamp"]
        any_time = any_time or entry["timestamp"]
    return any_time


def last_message(sid: str | None, tail: int = 512 * 1024) -> str:
    """The last thing the agent said in a session, from the end of its transcript; '' when the last `tail` bytes
    hold none. For a session that has not reported a turn yet (it was just started or resumed, or has no hooks)."""
    path = transcript(sid)
    try:
        with open(path, "rb") as f:
            f.seek(max(path.stat().st_size - tail, 0))
            lines = f.read().splitlines()
    except (TypeError, OSError):
        return ""
    for raw in reversed(lines):
        if b'"assistant"' not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue  # the first line of the tail is cut
        if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        blocks = (entry.get("message") or {}).get("content") or []
        text = " ".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
        if text:
            return " ".join(text.split())
    return ""


PERSONA = re.compile(r"^([A-Z][\w-]+),? the\b|\b(?:talk to|asks? for) ((?:Dr\. )?[A-Z][\w-]+)")
_personas: dict[tuple[str, str], str] = {}


def persona(cwd: str, skill: str) -> str:
    """The name a skill's agent goes by, when its description opens with one ("Mary, the Business Analyst");
    "" for a skill without one. Read from the first SKILL.md of that name between cwd and home, then the user's own."""
    name = skill.rsplit(":", 1)[-1]  # a plugin's or a nested project's skill is reported as "<owner>:<skill>"
    if not name:
        return ""
    if (cwd, name) not in _personas:
        found = ""
        for base in [*ancestors(cwd), HOME]:
            f = base / ".claude" / "skills" / name / "SKILL.md"
            if f.is_file():
                m = PERSONA.search(front_matter(f).get("description", ""))
                found = (m.group(1) or m.group(2)) if m else ""
                break
        _personas[(cwd, name)] = found
    return _personas[(cwd, name)]


def front_matter(path: Path) -> dict:
    """The key: value header of a skill or subagent file (enough YAML for those: no nesting)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read(16384)
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    out, key = {}, None
    for ln in text.split("\n")[1:]:
        if ln.strip() == "---":
            break
        if ln[:1] in (" ", "\t") and key:  # a wrapped or block value continues
            out[key] = (out[key] + " " + ln.strip()).strip()
        elif ":" in ln:
            key, _, v = ln.partition(":")
            key, v = key.strip(), v.strip()
            out[key] = "" if v in (">", "|", ">-", "|-") else v.strip("\"'")
    return out


_roster: dict[str, tuple[float, list[dict]]] = {}


def roster(cwd: str, max_age: float = 30) -> list[dict]:
    """The agents a project defines: subagents and skills from every .claude between cwd and home, then
    the user's own. Each with its description, tool limits and file, for a view a person can read."""
    hit = _roster.get(cwd)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    out, seen = [], set()
    for base in [*ancestors(cwd), HOME]:
        for kind, sub, pattern in (("subagent", "agents", "*.md"), ("skill", "skills", "*/SKILL.md")):
            try:
                entries = sorted((base / ".claude" / sub).glob(pattern))
            except OSError:
                continue
            for e in entries:
                name = e.parent.name if kind == "skill" else e.stem
                if (kind, name) in seen:
                    continue
                seen.add((kind, name))
                fm = front_matter(e)
                scripts = []
                if kind == "skill":
                    try:
                        scripts = sorted(p.name for p in (e.parent / "scripts").iterdir() if p.is_file())[:12]
                    except OSError:
                        pass
                out.append({"kind": kind, "name": fm.get("name") or name, "path": str(e),
                            "from": "user" if base == HOME else short(base),
                            "description": fm.get("description", ""), "model": fm.get("model", ""),
                            "tools": fm.get("allowed-tools") or fm.get("tools") or "", "scripts": scripts})
    _roster[cwd] = (time.time(), out)
    return out


WHEN = re.compile(r"\b(Use (this )?when|Use for|Kasuta,? kui|TRIGGER|Triggers on)\b")


def explain(m: dict, width: int) -> list[str]:
    """One roster entry in plain words: what it does, when to use it, what it may touch, where its code is."""
    import textwrap
    wrap = lambda s: textwrap.wrap(s, max(width - 2, 20), initial_indent="  ", subsequent_indent="  ") or ["  —"]
    desc = m["description"] or "(no description in the file)"
    cut = WHEN.search(desc)
    what, when = (desc[:cut.start()].strip(), desc[cut.start():].strip()) if cut and cut.start() > 0 else (desc, "")
    kind = "Subagent (runs on its own, reports back)" if m["kind"] == "subagent" else "Skill (instructions an agent loads when asked)"
    out = [m["name"], f"{kind} · from {m['from']}", "", "WHAT IT DOES", *wrap(what)]
    if when:
        out += ["", "WHEN TO USE IT", *wrap(when)]
    out += ["", "TOOLS", *(wrap(m["tools"]) if m["tools"] else wrap("No limit set: it can use every tool its session has."))]
    if m["scripts"]:
        out += wrap("Its own scripts: " + ", ".join(m["scripts"]))
    if m["model"]:
        out += ["", "MODEL", f"  {m['model']}"]
    return out + ["", "CODE", f"  {short(m['path'])}"]


def config_files(cwd: str) -> list[Path]:
    """Files a running session does not pick up on its own when they change."""
    return [f for _, f in settings_files(cwd)] + [Path(cwd) / ".mcp.json"]


# The parts of a settings file a session reads once, at its start. Claude Code rewrites the user file on
# its own (a model or effort switch, an "always allow"), and applies those live: no reason to restart.
RESTART_KEYS = ("hooks", "env", "mcpServers", "enabledMcpjsonServers", "disabledMcpjsonServers", "enabledPlugins")


def fingerprint(f: Path) -> str:
    """Hash of what a restart would newly load from a config file: RESTART_KEYS of a settings file, all of .mcp.json."""
    import hashlib
    try:
        raw = f.read_bytes()
    except OSError:
        return ""
    if f.name != ".mcp.json":
        try:
            d = json.loads(raw)
            raw = json.dumps({k: d[k] for k in RESTART_KEYS if k in d}, sort_keys=True).encode()
        except (ValueError, TypeError, AttributeError):
            pass  # not readable as an object: any change counts
    return hashlib.sha1(raw).hexdigest()


def changed_at(files: list[Path]) -> dict[Path, float]:
    """When each config file last changed in a way a running session does not pick up.

    A file's modification time moves on every write; the time kept here (state file config-seen.json) moves
    only when the fingerprint does. A file seen for the first time counts as changed at its modification time.
    """
    from . import marks
    seen, out, new = marks.read_json("config-seen.json"), {}, {}
    for f in files:
        try:
            m = f.stat().st_mtime
        except OSError:
            continue
        e = seen.get(str(f))
        if not e or e.get("mtime") != m:
            h = fingerprint(f)
            e = {"mtime": m, "hash": h, "changed": e["changed"] if e and e.get("hash") == h else m}
            new[str(f)] = e
        out[f] = e["changed"]
    if new:
        marks.update_json("config-seen.json", lambda d: d.update(new))
    return out


def stale(cwd: str, started: float | None) -> list[dict]:
    """Config files whose hooks, environment or MCP servers changed after the session started: [{file, minutes_ago}]."""
    if not started or not cwd:
        return []
    now = time.time()
    return [{"file": short(f), "minutes_ago": int((now - t) // 60)}
            for f, t in changed_at(config_files(cwd)).items() if t > started + 2]


def gather(cwd: str, started: float | None = None) -> dict:
    """Everything the inspect view shows for a folder, as one dict (render() turns it into text)."""
    return {"cwd": cwd, "stale": stale(cwd, started), "hooks": hooks(cwd), "mcp": mcp_servers(cwd),
            "skills": named_dirs(cwd, "skills", "*/SKILL.md"), "subagents": named_dirs(cwd, "agents", "*.md"),
            "plugins": plugins(cwd), "permissions": permissions(cwd), "instructions": instructions(cwd)}


def wrap_names(names: list[str], width: int, indent: str = "  ") -> list[str]:
    """Names joined with commas and wrapped to width; every line starts with indent."""
    lines, cur = [], indent
    for n in names:
        if len(cur) + len(n) + 2 > width and cur.strip():
            lines.append(cur.rstrip(", ").rstrip())
            cur = indent
        cur += n + ", "
    if cur.strip():
        lines.append(cur.rstrip(", ").rstrip())
    return lines


def render(info: dict, width: int = 100, header: list[str] | None = None) -> list[str]:
    """The inspect report as text lines: restart warnings, hooks, MCP servers, skills, subagents, plugins, permissions
    and instruction files. One command hooked on several events is shown once."""
    out = list(header or [])
    for s in info["stale"]:
        out.append(f"⚠ {s['file']} changed {s['minutes_ago']} min ago, after this session started: restart the agent to load it")
    if info["stale"]:
        out.append("")
    hk = info["hooks"]
    out.append(f"HOOKS ({len(hk)})")
    w = width - 40
    same: dict[tuple, list[str]] = {}  # one command on many events is one line
    for h in hk:
        same.setdefault((h["run"], h["scope"]), []).append(h["event"] + ("" if h["matcher"] == "*" else f"({h['matcher'][:24]})"))
    for (run, scope), events in same.items():
        out.append(f"  {run[: width - 14]}  [{scope}]")
        out += wrap_names(events, width, "      on ") if len(events) > 1 else [f"      on {events[0]}"]
    out += ["", f"MCP SERVERS ({len(info['mcp'])})"]
    for m in info["mcp"]:
        out.append(f"  {m['name']:<22} {m['type']:<6} {m['run'][:max(w, 20)]}  [{m['scope']}]")
    for title, key in (("SKILLS", "skills"), ("SUBAGENTS", "subagents")):
        rows = info[key]
        by: dict[str, list[str]] = {}
        for r in rows:
            by.setdefault(r["from"], []).append(r["name"])
        out += ["", f"{title} ({len(rows)})"]
        for src, names in by.items():
            out.append(f"  from {src} ({len(names)}):")
            out += wrap_names(names, width, "    ")
    out += ["", f"PLUGINS ({len(info['plugins'])})"] + wrap_names(info["plugins"], width)
    p = info["permissions"]
    out += ["", "PERMISSIONS", f"  default mode: {p['mode'] or '(not set)'} · allow rules {p['allow']} · ask {p['ask']} · deny {p['deny']}"]
    out += ["", f"INSTRUCTION FILES ({len(info['instructions'])})"]
    out += [f"  {i['file']}  ({i['lines']} lines)" for i in info["instructions"]]
    out += ["", "Read from the configuration files. What the running session actually loaded can differ if a file",
            "changed after it started; in the agent itself, /hooks /mcp /skills /permissions show the live state."]
    return out

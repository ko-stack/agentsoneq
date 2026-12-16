"""Thin wrappers around the external programs: herdr, ps, lsof, git."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERDR_FALLBACKS = ("/opt/homebrew/bin/herdr", "/usr/local/bin/herdr", "~/.local/bin/herdr", "~/.cargo/bin/herdr")


def find_bin(name: str, configured: str = "", fallbacks: tuple = (), env: str | None = None) -> str | None:
    """Path of a program: the configured one, the environment variable, PATH, then the fallbacks. None when not found."""
    # Herdr's server runs tab-bar commands with a short PATH, so look in the usual install places too.
    for c in (configured, os.environ.get(env) if env else None):
        if c and Path(c).expanduser().exists():
            return str(Path(c).expanduser())
    w = shutil.which(name)
    if w:
        return w
    for c in fallbacks:
        p = Path(c).expanduser()
        if p.exists():
            return str(p)
    return None


def run(cmd: list[str], timeout: float = 10) -> subprocess.CompletedProcess | None:
    """Run a command and capture its output; None when it cannot be started or times out."""
    try:
        # A session of its own, so that the command is not among the foreground processes of the pane this
        # program runs in (Herdr would show it there).
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired):
        return None


def run_json(cmd: list[str], timeout: float = 10):
    """The JSON a command prints; None when it fails or prints something else."""
    p = run(cmd, timeout)
    if p is None or p.returncode != 0:
        return None
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return None


class Herdr:
    """Client for Herdr: its CLI for commands, its socket API for the frequent read-only calls (the CLI as fallback)."""
    def __init__(self, configured: str = ""):
        self.bin = find_bin("herdr", configured, HERDR_FALLBACKS, env="HERDR_BIN_PATH")
        self._socket_broken = False

    def __call__(self, *args: str, timeout: float = 10):
        """Run a herdr command and return its JSON answer; None when herdr is missing, fails or prints no JSON."""
        if not self.bin:
            return None
        return run_json([self.bin, *args], timeout)

    def act(self, *args: str, timeout: float = 10) -> str | None:
        """Run a herdr command for its effect. Returns None on success, else herdr's error message."""
        if not self.bin:
            return "herdr not found"
        p = run([self.bin, *args], timeout)
        if p is None:
            return "herdr did not answer"
        if p.returncode == 0:
            return None
        for out in (p.stdout, p.stderr):
            try:
                return json.loads(out)["error"]["message"]
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
        return (p.stderr or p.stdout).strip()[:200] or f"herdr exit {p.returncode}"

    def send_keys(self, pane: str, *keys: str) -> str | None:
        """Press keys in a pane. Returns None on success, else the error message."""
        return self.act("pane", "send-keys", pane, *keys)

    def prompt(self, pane: str, text: str) -> str | None:
        """Send a prompt to the agent in a pane. Returns None on success, else the error message."""
        return self.act("agent", "prompt", pane, text)

    def notify(self, title: str, body: str = "", sound: str = "none") -> None:
        """Show a notification inside Herdr."""
        self.act("notification", "show", title, "--body", body, "--sound", sound, timeout=5)

    def start_agent(self, workspace: str, cwd: str, name: str, kind: str, task: str = "") -> str | None:
        """New tab in the workspace, start an agent there and optionally give it its first prompt."""
        d = self("tab", "create", "--workspace", workspace, "--cwd", cwd, "--label", name, "--no-focus")
        pane = ((d or {}).get("result", {}).get("root_pane") or {}).get("pane_id")
        if not pane:
            return "herdr could not create a tab"
        from . import hooks  # here, not at the top: hooks.py is also the light entry point of the agents
        err = self.act("agent", "start", name, "--kind", kind, "--pane", pane, *hooks.start_args(kind, cwd), timeout=60)
        if err:
            return f"agent start: {err}"
        if task:
            err = self.prompt(pane, task)
            if err:
                return f"agent started, but the prompt failed: {err}"
        return None

    def open_workspace(self, cwd: str, label: str, index: int | None = None) -> tuple[dict, str | None]:
        """Create a workspace named label in cwd and focus it: ({"workspace", "tab", "pane"} ids, error or None).
        index, when given, is its place in the sidebar (0 = first)."""
        d = self("workspace", "create", "--cwd", cwd, "--label", label, "--focus")
        root = ((d or {}).get("result") or {}).get("root_pane") or {}
        if not root.get("pane_id"):
            return {}, "herdr could not create the workspace"
        if index is not None:
            self.request("workspace.move", {"workspace_id": root.get("workspace_id"), "insert_index": index})
        return {"workspace": root.get("workspace_id"), "tab": root.get("tab_id"), "pane": root["pane_id"]}, None

    def start_agent_in(self, pane: str, tab: str, name: str, kind: str, cwd: str = "") -> str | None:
        """Start an agent in an existing pane at its shell prompt and name the tab after it."""
        from . import hooks
        extra = hooks.start_args(kind, cwd) if cwd else []
        err = self.act("agent", "start", name, "--kind", kind, "--pane", pane, *extra, timeout=60)
        if err:
            return f"agent start: {err}"
        self.act("tab", "rename", tab, name)
        return None

    def request(self, method: str, params: dict) -> dict | None:
        """A raw socket-API request, for the few methods the CLI does not expose (workspace.move)."""
        path = os.environ.get("HERDR_SOCKET_PATH") or str(Path.home() / ".config" / "herdr" / "herdr.sock")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(5)
                s.connect(path)
                s.sendall((json.dumps({"id": f"agentsoneq:{time.time_ns()}", "method": method, "params": params}) + "\n").encode())
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            return json.loads(buf.decode())
        except (OSError, ValueError):
            return None

    # The read-only calls below run dozens of times per refresh. Over the socket one takes about a
    # millisecond; through the CLI it costs a process start (~20 ms). The CLI stays as the fallback,
    # so a socket that is missing or speaks another protocol only makes things slower.
    def rpc(self, method: str, params: dict) -> dict | None:
        """result of a socket request; None when the socket is unusable or the server reports an error."""
        if self._socket_broken:
            return None
        r = self.request(method, params)
        if r is None:
            self._socket_broken = True
            return None
        return r.get("result")

    def snapshot(self) -> dict | None:
        """Herdr's session snapshot (workspaces, tabs, panes, agents); None when the server does not answer."""
        r = self.rpc("session.snapshot", {})
        if r and "snapshot" in r:
            return r["snapshot"]
        d = self("api", "snapshot")
        return (d or {}).get("result", {}).get("snapshot")

    def screen(self, pane: str, lines: int = 40, source: str = "visible") -> str:
        """The last lines of a pane's text; '' when it cannot be read. The CLI is tried only once the socket has failed."""
        r = self.rpc("pane.read", {"pane_id": pane, "source": source.replace("-", "_"), "lines": lines})
        if r and "read" in r:
            return r["read"].get("text", "")
        if not self.bin or not self._socket_broken:
            return ""
        p = run([self.bin, "pane", "read", pane, "--source", source, "--lines", str(lines)], timeout=8)
        return p.stdout if p and p.returncode == 0 else ""

    def process_info(self, pane: str) -> dict | None:
        """What Herdr knows about the processes of a pane; None when it cannot tell."""
        r = self.rpc("pane.process_info", {"pane_id": pane})
        if r and "process_info" in r:
            return r["process_info"]
        if not self._socket_broken:
            return None
        d = self("pane", "process-info", "--pane", pane)
        return (d or {}).get("result", {}).get("process_info")

    def focus_pane(self, pane: str, tab: str | None = None, workspace: str | None = None) -> bool:
        """Focus the workspace, the tab and then the pane. True when the pane focus was answered, or a tab was given."""
        if workspace:
            self("workspace", "focus", workspace)
        if tab:
            self("tab", "focus", tab)
        return self("agent", "focus", pane) is not None or bool(tab)

    def focus_workspace(self, workspace: str) -> bool:
        """True when Herdr answered the focus request."""
        return self("workspace", "focus", workspace) is not None

    def pane_meta(self, pane: str, tokens: dict, ttl_ms: int) -> None:
        """Report sidebar tokens for a pane; they expire after ttl_ms. A value of None clears that token."""
        if self.rpc("pane.report_metadata", {"pane_id": pane, "source": "agentsoneq", "tokens": tokens,
                                             "ttl_ms": ttl_ms}) is not None:
            return
        if self.bin:
            cmd = [self.bin, "pane", "report-metadata", pane, "--source", "agentsoneq", "--ttl-ms", str(ttl_ms)]
            for k, v in tokens.items():
                cmd += ["--clear-token", k] if v is None else ["--token", f"{k}={v}"]
            run(cmd, timeout=5)

    def workspace_meta(self, workspace: str, tokens: dict, ttl_ms: int) -> None:
        """A value of None clears that token (reports from one source are merged, not replaced)."""
        if self.rpc("workspace.report_metadata", {"workspace_id": workspace, "source": "agentsoneq",
                                                  "tokens": tokens, "ttl_ms": ttl_ms}) is not None:
            return
        if self.bin:
            cmd = [self.bin, "workspace", "report-metadata", workspace, "--source", "agentsoneq", "--ttl-ms", str(ttl_ms)]
            for k, v in tokens.items():
                cmd += ["--clear-token", k] if v is None else ["--token", f"{k}={v}"]
            run(cmd, timeout=5)

    def open_command(self, command: str, cwd: str, how: str, workspace: str | None, near_pane: str | None,
                     label: str) -> str | None:
        """Run a shell command in a new split (next to near_pane) or a new tab. Returns an error or None."""
        if how == "tab" or not near_pane:
            if not workspace:
                return "no workspace to open a tab in"
            d = self("tab", "create", "--workspace", workspace, "--cwd", cwd, "--label", label[:24], "--focus")
            pane = ((d or {}).get("result", {}).get("root_pane") or {}).get("pane_id")
        else:
            d = self("pane", "split", near_pane, "--direction", "right", "--cwd", cwd, "--focus")
            pane = ((d or {}).get("result", {}).get("pane") or {}).get("pane_id")
        if not pane:
            return "herdr could not create a pane"
        p = run([self.bin, "pane", "run", pane, command])
        return None if p and p.returncode == 0 else "herdr pane run failed"


def processes() -> dict[int, tuple[int, float, str]]:
    """pid -> (ppid, cpu %, command line, elapsed time), from one `ps` call."""
    ps = shutil.which("ps") or "/bin/ps"
    p = run([ps, "-axo", "pid=,ppid=,%cpu=,etime=,command="], timeout=10)
    out = {}
    for ln in (p.stdout if p else "").splitlines():
        a = ln.split(None, 4)
        if len(a) == 5:
            try:
                out[int(a[0])] = (int(a[1]), float(a[2].replace(",", ".")), a[4], a[3])
            except ValueError:
                continue
    return out


def elapsed_seconds(etime: str) -> int:
    """ps etime ([[dd-]hh:]mm:ss) in seconds; 0 when it cannot be parsed."""
    try:
        days, _, rest = etime.rpartition("-")
        n = 0
        for part in rest.split(":"):
            n = n * 60 + int(part)
        return n + (int(days) * 86400 if days else 0)
    except ValueError:
        return 0


def elapsed(etime: str) -> str:
    """ps etime ([[dd-]hh:]mm:ss) -> '3 h 05 min', '12 min', '2 d 4 h'."""
    try:
        days, _, rest = etime.rpartition("-")
        parts = [int(x) for x in rest.split(":")]
        h, m = (parts[0], parts[1]) if len(parts) == 3 else (0, parts[0])
        d = int(days) if days else 0
    except (ValueError, IndexError):
        return ""
    if d:
        return f"{d} d {h} h"
    return f"{h} h {m:02d} min" if h else f"{m} min"


def descendants(ps: dict, root: int) -> list[int]:
    """Pids of all children, grandchildren and so on of root, given a processes() table."""
    children: dict[int, list[int]] = {}
    for pid, row in ps.items():
        children.setdefault(row[0], []).append(pid)
    seen, todo, out = set(), [root], []
    while todo:
        for c in children.get(todo.pop(), []):
            if c not in seen:
                seen.add(c)
                todo.append(c)
                out.append(c)
    return out


def process_cwd(pid: int) -> str:
    """Working directory of a process: from /proc where it exists, else from lsof. '' when unknown."""
    proc = Path(f"/proc/{pid}/cwd")
    if proc.exists():
        try:
            return os.readlink(proc)
        except OSError:
            return ""
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"
    p = run([lsof, "-a", "-d", "cwd", "-p", str(pid), "-Fn"], timeout=5)
    return next((ln[1:] for ln in (p.stdout if p else "").splitlines() if ln.startswith("n")), "")


def tty_processes() -> list[tuple[int, int, str, str]]:
    """(pid, ppid, tty, command line) of every process. Several times slower than processes(): ps looks up each
    terminal's name."""
    ps = shutil.which("ps") or "/bin/ps"
    p = run([ps, "-axo", "pid=,ppid=,tty=,command="], timeout=10)
    out = []
    for ln in (p.stdout if p else "").splitlines():
        a = ln.split(None, 3)
        if len(a) == 4 and a[0].isdigit() and a[1].isdigit():
            out.append((int(a[0]), int(a[1]), a[2], a[3]))
    return out


def process_command(pid: int) -> str:
    """Command line of one process; '' when there is no such process."""
    ps = shutil.which("ps") or "/bin/ps"
    p = run([ps, "-p", str(pid), "-o", "command="], timeout=5)
    return p.stdout.strip() if p and p.returncode == 0 else ""


def build_applet(source: Path, app: Path) -> bool:
    """Compile a JavaScript for Automation file into a stay-open script application (macOS). True on success."""
    osacompile = shutil.which("osacompile") or "/usr/bin/osacompile"
    p = run([osacompile, "-l", "JavaScript", "-s", "-o", str(app), str(source)], timeout=60)
    return bool(p and p.returncode == 0)


def open_hidden(app: Path) -> None:
    """Start an application in the background (macOS): hidden, the application in front keeps the keyboard."""
    run([shutil.which("open") or "/usr/bin/open", "-g", "-j", str(app)], timeout=15)


def system_notify(title: str, body: str) -> None:
    """Desktop notification: osascript on macOS, elsewhere notify-send when it is installed."""
    if sys.platform == "darwin":
        script = f"display notification {json.dumps(body, ensure_ascii=False)} with title {json.dumps(title, ensure_ascii=False)}"
        run(["osascript", "-e", script], timeout=5)
    elif shutil.which("notify-send"):
        run(["notify-send", title, body], timeout=5)


def vcs_status(root: str) -> dict[str, str]:
    """{absolute path: status letter} of changed and untracked files under root (git; also jj colocated)."""
    git = shutil.which("git")
    if not git:
        return {}
    top = run([git, "-C", root, "rev-parse", "--show-toplevel"], timeout=5)
    if not top or top.returncode != 0:
        return {}
    base = top.stdout.strip()
    p = run([git, "-C", root, "status", "--porcelain", "-z", "--untracked-files=normal", "--", "."], timeout=10)
    if not p or p.returncode != 0:
        return {}
    out, parts, i = {}, p.stdout.split("\0"), 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1  # the old name follows
        letter = "?" if code == "??" else (code.strip() or "M")[0]
        out[os.path.join(base, path.rstrip("/"))] = letter
    return out


def link_path(url: str) -> str | None:
    """The local path a clicked file:// link points at; None for any other link. A #fragment is dropped, and so is a
    :line or :line:column suffix when the path with it does not exist."""
    import re
    from urllib.parse import unquote, urlsplit
    u = urlsplit(url)
    host = (u.netloc or "").lower()
    me = socket.gethostname().lower()
    if u.scheme != "file" or host not in ("", "localhost", me, me.split(".")[0]) or not u.path:
        return None
    path = unquote(u.path)
    m = re.fullmatch(r"(.+?)(?::\d+){1,2}", path)
    if m and not os.path.exists(path):
        path = m.group(1)
    return path


def open_detached(path: str) -> None:
    """Open a file or folder with the system's default application, without waiting. Raises OSError."""
    subprocess.Popen([system_opener(), path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def system_opener() -> str:
    """The program that opens a file with its default application: open on macOS, xdg-open elsewhere."""
    return "open" if sys.platform == "darwin" else "xdg-open"

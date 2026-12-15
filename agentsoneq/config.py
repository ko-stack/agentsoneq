"""User configuration: ~/.config/agentsoneq/config.toml (override with AGENTSONEQ_CONFIG)."""
from __future__ import annotations

import copy
import os
import re
import tomllib
from pathlib import Path

from .util import parse_eta

# Claude Code dialogs (permission prompt, AskUserQuestion, plan approval) at the bottom of the pane.
CLAUDE_DIALOG = [
    r"Esc to cancel",
    r"Enter to select",
    r"Do you want to",
    r"Would you like to proceed",
    r"^\s*[❯>]?\s*1\. (Yes|Approve)",
]
# The agent has returned to its prompt while a shell, monitor or subagent keeps running.
CLAUDE_BACKGROUND = [
    r"\b\d+ (shells?|monitors?|local agents?|background \w+)\b",
    r"still running",
]

DEFAULTS: dict = {
    "herdr_bin": "",
    "refresh_seconds": 4,
    "default_icon": "▫️",
    "groups": {},
    "projects": {},
    "detect": {
        "dialog_patterns": CLAUDE_DIALOG,
        "background_patterns": CLAUDE_BACKGROUND,
        # A command-wrapper process that lives as long as an agent's shell command does,
        # even at 0 % CPU (Claude Code's Bash tool).
        "background_process_markers": ["shell-snapshots/snapshot-"],
        # An agent that ends its turn by asking you something is not "done": it needs you. Checked on
        # the last lines of its final message. Add words of your own language if "?" is not enough,
        # e.g. "\\b(reply|choose|confirm)\\b".
        "question_patterns": [r"\?(?=\s|$|[)\"'»”*_`])"],
        # The same for a turn that ends by offering a choice or proposing a next step without a question mark
        # ("If you want, I can ..."). English by default; add the phrases of your agents' language. An empty
        # list turns it off, if too many finished agents land under NEEDS YOU.
        "offer_patterns": [
            r"\bif you(?:'d| would)? (?:want|like|prefer)\b", r"\b(?:would you like|do you want|shall I|should I)\b",
            r"\blet me know\b", r"\byour (?:call|decision|choice)\b", r"\bI (?:recommend|suggest|propose)\b",
            r"\b(?:say|tell me) (?:which|if|whether|when)\b",
        ],
        "question_lines": 8,
    },
    "processes": {
        "cpu_threshold": 5.0,
        # An agent's child process becomes a PROGRAMS card once it has run this long, so hooks,
        # linters and other short commands do not flash by as jobs.
        "min_job_seconds": 20,
        # Regex fragments. A process that matches, uses CPU and belongs to no pane or agent
        # shows up in the PROGRAMS column (e.g. a solver server started by an agent).
        "watch": [],
    },
    "files": {
        "hide": [".git", ".jj", ".hg", ".svn", "__pycache__", "node_modules", ".DS_Store",
                 ".venv", ".mypy_cache", ".pytest_cache", ".ruff_cache"],
        "show_hidden": False,
        "open_with": "split",  # split | tab | system
        "editor": "",          # empty: $VISUAL, then $EDITOR, then vi
    },
    # Sent by `agentsoneq bar` (the tab-bar command), so they work while the board is closed.
    "notify": {
        "enabled": True,
        "on": ["attention", "done"],  # attention: an agent needs you; done: working -> done
        "method": "herdr",            # herdr (in-app toast) | system (desktop notification) | both
        "sound": False,               # Herdr already plays its own sounds on agent state changes
        # macOS: a Dock icon of its own ("AgentsOneQ") whose badge is the number of agents under NEEDS YOU.
        # A click on it brings the terminal that shows Herdr to the front, or starts Herdr in a terminal window
        # when no terminal shows it.
        "badge": False,
        "badge_dir": "",              # the folder that click starts Herdr in; empty: your home folder
        # Apple's Terminal: the profile (colors, font) of the window that click opens; empty: the profile of the
        # windows Terminal opens when it starts (Settings, General, "On startup, open").
        "badge_profile": "",
    },
    # A question an agent puts on its card (`agentsoneq ask`) can name a default: what the agent does when
    # you do not answer. When the time is up, the heartbeat tells the agent to go ahead with it.
    "ask": {
        "default_after": "2h",     # the wait when the agent names none: 40m, 2h, 1h30m
        "act_on_default": True,    # false: the default is only shown on the card; the agent waits for you
        # true: an agent whose turn ends with a question or an offer that it did not put on its card is sent back
        # once: it writes the question out so that you can answer it, or ends its turn without one (agent hooks)
        "enforce": False,
    },
    "conflicts": {"enabled": True},   # flag active agents that share a working directory
    "agents": {
        "default_kind": "claude",
        "name_tabs": True,  # a tab Herdr named with a bare number is renamed to the skill its agent works under
        # "Change it" in the Agents & skills view starts a new agent with this first prompt.
        # {path} = the agent's file, {name} = its name, {request} = what you typed.
        "edit_prompt": "Update the agent definition in {path} ({name}). {request}",
        "edit_label": "a new agent",  # the button reads "Change it with <edit_label>"
    },
    # Agents sharing files. Needs the agent hooks: `agentsoneq hooks install`.
    "coordination": {
        "enabled": True,
        "share_tasks": True,       # tell an agent what the others in its project are working on
        # Edit of a file another agent changed since this one read it:
        #   merge  let it through when it does not touch what the other changed, refuse otherwise
        #   block  always refuse until the file is read again;  warn  only tell;  off  ignore
        "stale_writes": "merge",
        "merge_margin_lines": 3,   # edits closer than this to the other agent's lines count as touching them
        "claims": "inform",        # inform | block | off: edit inside a path another agent announced
        "recent_minutes": 30,      # how long another agent's change counts as fresh
        "active_minutes": 60,      # how long an agent counts as active after its last action
        "claim_minutes": 60,       # default lifetime of a reservation
    },
    "vcs": {"enabled": True},         # mark changed files in the tree (git status)
    # The board's own workspace (agentsoneq dock). marker fills the $aoq_dock sidebar token for
    # that workspace only, so a colored style on the token makes this one row stand out.
    # rule fills $aoq_rule (again only there): a row with that token draws a divider under the board.
    "dock": {"label": "BOARD", "marker": "◆", "rule": "─" * 22},
    # Colors are taken from Herdr's theme (theme.py); nothing here sets a color.
    "theme": {
        "herdr_config": "",      # Herdr's config.toml; empty: ~/.config/herdr/config.toml
        "appearance": "dark",    # dark | light: which of Herdr's two themes to follow when it has auto_switch = true
        # Keep the fg of the $aoq_* sidebar tokens in Herdr's config in step with its theme. Herdr takes
        # only fixed hex colors there, so following the theme means rewriting them when it changes.
        "sync_sidebar": False,
        # The active tab (and the focused pane's border) in the color of the focused project: `agentsoneq here`
        # sets [theme.custom] accent in Herdr's config when you change project, and Herdr reloads it.
        "tab_accent": False,
        # Ask the terminal for the theme's exact colors (it redefines palette entries of the board's own
        # pane). false: always the nearest of the terminal's 256 colors.
        "exact_colors": True,
    },
}


def config_path() -> Path:
    """The config file: $AGENTSONEQ_CONFIG, else agentsoneq/config.toml under $XDG_CONFIG_HOME or ~/.config."""
    env = os.environ.get("AGENTSONEQ_CONFIG")
    if env:
        return Path(env).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "agentsoneq" / "config.toml"


def merge(base: dict, over: dict) -> dict:
    """A copy of base overlaid with over, table by table. [groups] and [projects] are taken whole from over."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("groups", "projects"):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigError(Exception):
    """The config file cannot be read, or holds a value that is not allowed."""
    pass


def load(path: Path | None = None) -> dict:
    """The defaults overlaid with the user's config file, validated; the defaults alone when there is no file.
    Raises ConfigError naming the file and the offending key."""
    path = path or config_path()
    if not path.exists():
        return copy.deepcopy(DEFAULTS)
    try:
        user = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e
    cfg = merge(DEFAULTS, user)
    for section, key in (("detect", "dialog_patterns"), ("detect", "background_patterns"), ("detect", "question_patterns"),
                         ("detect", "offer_patterns"),
                         ("processes", "watch")):
        if not isinstance(cfg[section][key], list):
            raise ConfigError(f"{path}: [{section}] {key} must be a list of strings")
        for pat in cfg[section][key]:
            try:
                re.compile(pat)
            except (re.error, TypeError) as e:
                raise ConfigError(f"{path}: [{section}] {key}: bad pattern {pat!r}: {e}") from e
    for key, allowed in (("stale_writes", ("merge", "block", "warn", "off")), ("claims", ("inform", "warn", "block", "off"))):
        if cfg["coordination"][key] not in allowed:
            raise ConfigError(f"{path}: [coordination] {key} must be one of: {', '.join(allowed)}")
    for name, p in cfg["projects"].items():
        if isinstance(p, dict) and p.get("color") and p["color"] not in COLORS:
            raise ConfigError(f"{path}: [projects.{name}] color must be one of: {', '.join(COLORS)}")
    wait = str(cfg["ask"]["default_after"])
    if ":" in wait or parse_eta(wait, 0.0) is None:
        raise ConfigError(f"{path}: [ask] default_after must be a length of time such as 40m, 2h or 1h30m")
    if not isinstance(cfg["ask"]["enforce"], bool):
        raise ConfigError(f"{path}: [ask] enforce must be true or false")
    if not isinstance(cfg["notify"]["badge"], bool):
        raise ConfigError(f"{path}: [notify] badge must be true or false")
    if not isinstance(cfg["notify"]["badge_dir"], str):
        raise ConfigError(f"{path}: [notify] badge_dir must be a folder's path in quotes")
    if not isinstance(cfg["notify"]["badge_profile"], str):
        raise ConfigError(f"{path}: [notify] badge_profile must be the name of a Terminal profile in quotes")
    if cfg["theme"]["appearance"] not in ("dark", "light"):
        raise ConfigError(f"{path}: [theme] appearance must be dark or light")
    if cfg["files"]["open_with"] not in ("split", "tab", "system"):
        raise ConfigError(f"{path}: [files] open_with must be split, tab or system")
    return cfg


COLORS = ("blue", "green", "red", "yellow", "purple", "teal", "pink", "brown", "gray", "white", "orange")
SQUARES = {"🟦": "blue", "🟥": "red", "🟫": "brown", "🟩": "green", "🟨": "yellow", "🟪": "purple", "🟧": "orange",
           "⬛": "gray", "⬜": "white"}


def letter_icon(label: str) -> str:
    """A circled first letter (🅐 … 🅩, ❶ … ❾) for a project that has no icon of its own."""
    import unicodedata
    for ch in unicodedata.normalize("NFKD", label).lower():
        if "a" <= ch <= "z":
            return chr(0x1F150 + ord(ch) - ord("a"))
        if "1" <= ch <= "9":
            return chr(0x2776 + ord(ch) - ord("1"))
    return "●"


def project_settings(cfg: dict, label: str) -> dict:
    """icon, color, group and dir of one project (= Herdr workspace label)."""
    p = dict(cfg["projects"].get(label) or {})
    p["color"] = p.get("color") or SQUARES.get(p.get("icon", ""), "plain")
    p["icon"] = p.get("icon") or letter_icon(label)
    if not p.get("group"):
        for name, g in cfg["groups"].items():
            if label in (g.get("projects") or []):
                p["group"] = name
                break
    if p.get("dir"):
        p["dir"] = str(Path(p["dir"]).expanduser())
    return p


def group_order(cfg: dict) -> list[str]:
    """Group names in the order the config lists them."""
    return list(cfg["groups"])


def group_icon(cfg: dict, name: str) -> str:
    """Icon of a group; '' when it has none."""
    return (cfg["groups"].get(name) or {}).get("icon", "")

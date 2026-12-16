"""A window of its own for Herdr, with the AgentsOneQ icon: `agentsoneq app install`.

macOS: builds AgentsOneQ.app from macos/ in the checkout (Swift, needs Xcode or its command line tools).
Linux: a desktop entry that starts Herdr in a terminal window with a class of its own, so the dock or task bar
shows it as an application of its own, with the AgentsOneQ icon, apart from your other terminal windows.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import tools

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "assets" / "icon.png"
APP_ID = "io.github.agentsoneq"
# (program, options before the command, the window class it then gets); the first one installed is used.
TERMINALS = [
    ("ghostty", ["--class=" + APP_ID, "-e"], APP_ID),
    ("kitty", ["--class", "agentsoneq"], "agentsoneq"),
    ("wezterm", ["start", "--class", "agentsoneq", "--"], "agentsoneq"),
    ("alacritty", ["--class", "agentsoneq", "-e"], "agentsoneq"),
    ("foot", ["--app-id", "agentsoneq"], "agentsoneq"),
    ("xterm", ["-class", "agentsoneq", "-e"], "agentsoneq"),
]


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser()


def exec_arg(a: str) -> str:
    """One argument of a desktop entry's Exec line, quoted when it needs to be."""
    if a and not any(c in a for c in ' \t"\'\\$`<>|;&*?#()'):
        return a
    return '"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`") + '"'


def entry(terminal: str, options: list[str], wmclass: str, herdr: str, folder: str) -> str:
    """The text of the desktop entry."""
    command = " ".join(exec_arg(a) for a in [terminal, *options, herdr])
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=AgentsOneQ\n"
            "Comment=Your coding agents in Herdr, with the board of who needs you\n"
            f"Exec={command}\n"
            f"Path={folder}\n"
            "Icon=agentsoneq\n"
            f"StartupWMClass={wmclass}\n"
            "Terminal=false\n"
            "Categories=Development;\n")


def install(cfg: dict) -> int:
    """Install the window for this system. 0 on success."""
    if sys.platform == "darwin":
        script = ROOT / "macos" / "build.sh"
        if not shutil.which("swift"):
            print("AgentsOneQ.app is built with Swift: install Xcode or its command line tools (xcode-select --install).",
                  file=sys.stderr)
            return 1
        p = subprocess.run(["sh", str(script)])
        if p.returncode == 0:
            print("Open AgentsOneQ from ~/Applications (or Spotlight) and keep it in the Dock. The count of agents that "
                  "need you is on its icon from the next heartbeat on.")
        return p.returncode
    herdr = tools.find_bin("herdr", cfg["herdr_bin"], tools.HERDR_FALLBACKS, env="HERDR_BIN_PATH")
    if not herdr:
        print("herdr not found", file=sys.stderr)
        return 1
    found = next(((shutil.which(t), o, c) for t, o, c in TERMINALS if shutil.which(t)), None)
    if not found:
        print("No terminal found that can give its window a class of its own: install one of "
              + ", ".join(t for t, _, _ in TERMINALS), file=sys.stderr)
        return 1
    folder = str(Path(cfg["notify"]["badge_dir"] or "~").expanduser())
    icons = data_home() / "icons" / "hicolor" / "512x512" / "apps"
    icons.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ICON, icons / "agentsoneq.png")
    apps = data_home() / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    path = apps / "agentsoneq.desktop"
    path.write_text(entry(found[0], found[1], found[2], herdr, folder), encoding="utf-8")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(apps)], capture_output=True)
    print(f"{path}: AgentsOneQ is in your applications menu now, with Herdr in a {os.path.basename(found[0])} window.")
    return 0

"""`agentsoneq here`: the project of the focused tab, for Herdr's tab bar, and with [theme] tab_accent the active
tab in the project's color. Herdr runs it every second, so `python -m agentsoneq here` loads only this module, the
config, the Herdr client and the theme, not the command line (see __main__.py)."""
from __future__ import annotations

from . import config as cfgmod
from .tools import Herdr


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


def run(cfg) -> int:
    """Print the line; with [theme] tab_accent set Herdr's accent to the project's color and have it reload."""
    from . import theme
    herdr = Herdr(cfg["herdr_bin"])
    snap = herdr.snapshot()
    print(here_text(cfg, snap), flush=True)
    if snap and cfg["theme"]["tab_accent"] and theme.set_accent(cfg, theme.project_accent(cfg, focused_project(cfg, snap))):
        herdr.act("server", "reload-config")
    return 0

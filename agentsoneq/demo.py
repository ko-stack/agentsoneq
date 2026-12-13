"""A made-up team of agents, for `agentsoneq board --demo`: try the views without Herdr, and take
screenshots that show nobody's real work."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import config as cfgmod
from .collect import Card, State, Workspace

# Replaces [groups] and [projects] of the user's config while the demo runs.
CONFIG = {
    "groups": {"Backend": {"projects": ["api", "jobs"]}, "Frontend": {"projects": ["web", "mobile"]},
               "Platform": {"projects": ["infra", "docs"]}},
    "projects": {"api": {"color": "blue"}, "jobs": {"color": "green"}, "web": {"color": "purple"},
                 "mobile": {"color": "yellow"}, "infra": {"color": "teal"}, "docs": {"color": "gray"}},
}
# (column, project, agent name, skill, minutes since last activity, info line, last message, extras)
AGENTS = [
    ("attention", "web", "checkout-form", "design", 1, "",
     "The form validates on blur now. Should the postcode field also accept spaces?", {"question": True}),
    ("working", "api", "auth-refactor", "", 2, "Edit", "Moving token refresh into its own service.",
     {"same_files": [("session.py", "rate-limits")], "eta_min": 25}),
    ("working", "api", "rate-limits", "review", 0, "Bash", "Running the integration tests.", {"reserved": 2, "workers": 1}),
    ("working", "jobs", "retry-queue", "", 4, "Read", "Reading how failed jobs are stored today.", {"parent": "rate-limits"}),
    ("working", "infra", "ci-cache", "", 0, "Bash", "Timing the build with a warm cache.", {"queued": 1, "eta_min": -4}),
    ("idle", "api", "api-docs", "writer", 21, "",
     "Regenerated the reference; 3 endpoints still have no example.", {}),
    ("idle", "web", "dark-mode", "", 5, "", "Done: every color now comes from a theme token.", {"stale": ["settings.json"], "unseen": 1.0}),
    ("idle", "mobile", "push-notify", "", 48, "", "Waiting for your Apple developer key to continue.", {}),
    ("idle", "docs", "changelog", "", 190, "", "Drafted the 2.4 release notes for you to read.", {}),
]
PROGRAMS = [("api", "pytest tests/api -x", "CPU 94% · 6 min · run by rate-limits"),
            ("jobs", "docker compose up redis", "CPU 12% · 1 d 2 h · run by retry-queue")]


def config(cfg: dict) -> dict:
    return {**cfg, **CONFIG}


def state(cfg: dict) -> State:
    now = datetime.now(timezone.utc)
    st = State()
    for i, label in enumerate(CONFIG["projects"], 1):
        s = cfgmod.project_settings(cfg, label)
        group = next((g for g, v in CONFIG["groups"].items() if label in v["projects"]), "")
        st.workspaces.append(Workspace(f"w{i}", label, i, s["icon"], group, "", s["color"]))
    ids = {w.label: w.id for w in st.workspaces}
    for n, (column, project, name, skill, minutes, info, last, extra) in enumerate(AGENTS, 1):
        extra = dict(extra)
        eta = extra.pop("eta_min", None)  # minutes from now; negative: overdue
        if eta is not None:
            extra["eta"] = now.timestamp() + eta * 60 + 30
        st.cards.append(Card(column, project, name, info or last, skill, workspace=ids[project], pane=f"{ids[project]}:p{n}",
                             session=f"demo-{n}", agent="claude", last_msg=last,
                             modified=(now - timedelta(minutes=minutes)).isoformat(), **extra))
    for project, command, info in PROGRAMS:
        st.cards.append(Card("program", project, command, info, workspace=ids[project]))
    return st


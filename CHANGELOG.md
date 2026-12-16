# Changelog

## Unreleased

- `agentsoneq here`, which the tab bar runs every second, starts without the command line's imports:
  about 40 % less CPU.
- A symlinked Herdr config (dotfiles) stays a symlink when AgentsOneQ changes a line in it, and keeps
  its permissions.

## 1.1.0 (2026-12-16)

- **Clickable file links**: Ctrl-click on a link to a file or folder in a pane opens it (a Herdr link
  handler; Claude Code needs `FORCE_HYPERLINK=1`). See [Clickable file links](docs/REFERENCE.md#clickable-file-links).
- A full-screen view started without a terminal says so instead of a traceback.
- **A window of its own** (`agentsoneq app install`): AgentsOneQ.app on macOS (Swift), with the count on its
  Dock icon; a desktop entry on Linux.
- The Dock icon shows the board's four columns of cards (`assets/icon.png`), so it reads at Dock size.
- **`agentsoneq here`** for the tab bar: the project of the focused tab. With `[theme] tab_accent = true`
  the active tab takes the project's color.
- A click on the board right after the cards moved (a card came, went or changed place) only selects the
  card under the mouse instead of opening it: it may not be the one you aimed at.

## 1.0.0 (2026-12-13)

First public version.

- **Board**: NEEDS YOU, WORKING, DONE, PROGRAMS; filter by group or project; answer a dialog, send or
  queue a prompt, start an agent, open a project, read the conversation, all from the board.
- **NEEDS YOU is also the inbox**: an agent that asked a question, ended with an offer or finished while
  you were elsewhere is shown there until you look at its pane.
- **Project tree**: group, project, tab, agent, and each project's files with preview and git status.
- **Agents & skills**: the subagents and skills a project defines, explained in plain words, with
  buttons to open the file or have an agent change it.
- **Herdr sidebar and tab bar**: project icon and color, group, counters per state; for each agent who is
  working, on what, its status and its last message; a counter in the tab bar.
- **A workspace of its own** for the board (`agentsoneq dock`), first in the sidebar; it gets its board
  back after a restart of Herdr's server.
- **Colors follow Herdr's theme**, in the views and in the sidebar tokens.
- **Agents sharing files** (Claude Code hooks, `agentsoneq hooks install --user`): each agent is told what
  the others in its project are working on; an edit of a file another agent changed is fitted to the new
  version instead of overwriting it, and an agent that reads such a file gets the change as a diff.
- **`ask`**: an agent puts its question on its card, optionally with a default it goes ahead with when no
  answer comes in time. **`watch`**: an agent waits for a file, a process or a command without polling.
  **`eta`**: an agent says when it expects to be done; its card and sidebar status count down.
- **Background jobs**: a busy child process of an agent is shown under PROGRAMS with CPU, run time and
  who started it; an idle agent whose job still runs says for how long.
- **Prompt queue, notifications, statistics**; on macOS, optionally a Dock icon with the number of agents
  that need you.
- **Who started whom**: agents started by another agent say so on their card.
- **`--demo`**: the views with a made-up team, no Herdr needed.
- **Instructions for your agents** (`docs/agent-instructions.md`): a block to paste into their
  instructions for better feedback on the board.

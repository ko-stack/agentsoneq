# AgentsOneQ

[![tests](https://github.com/ko-stack/agentsoneq/actions/workflows/tests.yml/badge.svg)](https://github.com/ko-stack/agentsoneq/actions/workflows/tests.yml)

**Several coding agents, one working copy.** They know each other's tasks, their edits to the same
file are fitted together instead of overwriting each other, and one board shows you who needs you.
It runs in the terminal, as an add-on for [Herdr](https://herdr.dev): no web app, no server, no account.

Claude Code stays as it is: you start your sessions, type to them and use them the way you always have.
AgentsOneQ works beside them and makes running many at once easier. It reads what Herdr and the agents
already show, and its hooks are a few entries in Claude Code's settings, written with a backup.

![AgentsOneQ in Herdr with a dark theme: the sidebar with projects and agents, and the board with its four columns](docs/screenshot-one-dark.png)

<sub>Colors follow your Herdr theme (here one-dark). Made-up agents. The board is the program's own output (`agentsoneq board --demo`); Herdr's sidebar
and tab bar are drawn around it from the same data by `tools/screenshot.py`.</sub>

![An agent's pane in Herdr beside the AgentsOneQ project tree: the agent is told that another agent changed the same file and that both edits fit](docs/screenshot-work-one-dark.png)

<sub>An agent at work, with the project tree beside it. Its edit lands in a file another agent has just changed: AgentsOneQ checks that
the two changes fit and tells it what the other one did. The notice and the tree are the program's own output; the session around them is made up.</sub>

## Why

The usual way to keep agents out of each other's way is a git worktree per agent. That stops working
when the project has large data files, long-running simulations, one database or one running server:
things you cannot have five copies of. Then the agents share one folder, the commons, and need what
people sharing a space need: to know what the others are doing, and not to trample each other's work.

AgentsOneQ gives them that, and gives you the overview:

- **Shared tasks.** Each agent's prompt becomes its task; a new prompt arrives with what the other
  agents in the project are working on, so overlap is noticed before work starts.
- **Edits that fit together.** When an agent edits a file another one changed since it last read it,
  nothing is overwritten: the agent gets the other's change and task and builds on that version, and
  the other agent is told. Nothing is locked.
  [How it works and its limits](docs/REFERENCE.md#agents-sharing-files).
- **One board of who needs you.**

| NEEDS YOU | WORKING | DONE | PROGRAMS |
|---|---|---|---|
| a permission prompt or a question is waiting | busy, or waiting for its own build or simulation | finished its task, your turn | what is actually running because of your agents: tests, servers, long jobs, with CPU, run time and who started them |

## What else you can do with it

- **Answer without leaving the board.** Press `a` on a card: you see the agent's screen and your keys
  go to its dialog. `p` sends a prompt, `+` queues one for when the agent is free.
- **See what each agent has to work with**: its hooks, MCP servers, skills, subagents and
  permissions, and a mark when it still runs with settings that have since changed.
- **Know your agents**: per project, the subagents and skills it has, explained in plain words, with
  a button to open the file or have an agent change it.
- **See it in Herdr's own sidebar too**: each project with its color and counters, each agent with
  the skill it runs under, its status in words and its last message. A counter sits in the tab bar.
- **Browse projects and files**: group, project, tab, agent, and the project's files with preview,
  git status and one key to open them in your editor.
- **Let agents wait without burning time**: an agent leaves a watch (a file appears, a process ends,
  a command succeeds) and stops; it is prompted when that happens. A finished agent you have not
  looked at yet stands out, and an agent can put its question on its card.
- **See how long it will take**: an agent can say when it expects to be done (`agentsoneq eta`),
  and its card counts down: `~25 min left`, or `overdue 4 min`.
- **Find out where the time goes**: how long agents worked and how long they sat waiting for you.
- **Open files from what an agent writes**: Ctrl-click a file or folder link in a pane and it opens in
  its default app. [Setup](docs/REFERENCE.md#clickable-file-links).
- **Know which project you are in**: the tab bar names the project of the focused tab, and the active tab
  can take the project's color.
- **A window of its own** (`agentsoneq app install`): Herdr in an AgentsOneQ window, apart from your terminal,
  so you can close the terminal and the agents run on. On macOS an app whose Dock icon carries the number
  of agents that need you; on Linux a desktop entry.

It works with your agents as they are. For better feedback (questions on the card, estimates, waiting
without polling) the agents have to report it themselves: paste the short block from
[docs/agent-instructions.md](docs/agent-instructions.md) into their instructions.

AgentsOneQ is an independent add-on, not part of Herdr and not affiliated with its authors.
Everything runs on your machine. It reads what Herdr and your agents already write; it
calls no model and sends nothing anywhere.

## Try it in a minute

No Herdr needed for a first look:

```sh
git clone https://github.com/ko-stack/agentsoneq
cd agentsoneq
bin/agentsoneq board --demo      # a made-up team; click the menu, press ? for keys, q to leave
```

## Install

Needs Herdr 0.9.5+, Python 3.11+ (standard library only, nothing to install), git, macOS or Linux.

```sh
git clone https://github.com/ko-stack/agentsoneq ~/agentsoneq
herdr plugin link ~/agentsoneq                 # the board and the tree as Herdr panes and actions
export PATH="$HOME/agentsoneq/bin:$PATH"       # the agentsoneq command; add this line to your shell config
agentsoneq dock                                # the board gets its own workspace, first in the sidebar
```

The command has a short name too: `aoq` runs the same program (`aoq board`, `aoq claims`).

Then add the counter to Herdr's tab bar in `~/.config/herdr/config.toml`. The `bar` line is also what
keeps the sidebar labels, notifications and the prompt queue alive; the `here` line names the project of
the focused tab:

```toml
[ui]
tab_bar_right = [
  { type = "command", command = "/home/you/agentsoneq/bin/agentsoneq here", interval_seconds = 1, timeout_seconds = 3 },
  { type = "command", command = "/home/you/agentsoneq/bin/agentsoneq bar", interval_seconds = 10, timeout_seconds = 10 },
]
```

Then let your Claude Code agents report to the board themselves, and coordinate with each other. One command,
for every project:

```sh
agentsoneq hooks install --user      # or, for one project only: cd your-project && agentsoneq hooks install
```

It adds hook entries to Claude Code's settings (a backup is written next to the file); restart running agents
to pick them up. Without the hooks the board still works, reading each agent's screen, which is less reliable.
An agent you start from the board gets the hooks for that run even if you installed nothing.

Optional, the same command on macOS and Linux:

```sh
agentsoneq app install    # a window of its own; macOS: needs Xcode or its command line tools (xcode-select --install)
                          # Linux: uses Ghostty, kitty, WezTerm, Alacritty, foot or xterm, whichever is installed
```

For clickable file links, set `"FORCE_HYPERLINK": "1"` in the `env` block of `~/.claude/settings.json`
([why](docs/REFERENCE.md#clickable-file-links)).

That is a working setup. The [user guide](docs/GUIDE.md) continues from here: project colors and
groups, the sidebar rows, and how to use each view.

Status detection is tuned for **Claude Code**. Other agents Herdr knows (Codex, Gemini, opencode, …)
appear with Herdr's own state.

### Or as a Herdr plugin only

One line, no checkout:

```sh
herdr plugin install ko-stack/agentsoneq
herdr plugin pane open --plugin agentsoneq --entrypoint board    # or bind the action agentsoneq.board to a key
```

This gives you the board and the project tree as Herdr panes and actions
([binding them to keys](docs/REFERENCE.md#install)). Herdr keeps an installed plugin in a folder of its own
whose path changes with every update, so the `agentsoneq` command, the tab bar line and the agent hooks
need the checkout above.

## Documentation

| | |
|---|---|
| [User guide](docs/GUIDE.md) | setting up, a tour of the views, everyday use, troubleshooting |
| [Reference](docs/REFERENCE.md) | every command, config option, key and sidebar token |
| [Instructions for your agents](docs/agent-instructions.md) | a block to paste into your agents' instructions, for better feedback on the board |
| [Architecture](ARCHITECTURE.md) | how it works inside, and what Herdr allows a program to do |
| [AGENTS.md](AGENTS.md) | rules for a coding agent that changes this program |
| [Changelog](CHANGELOG.md) | |

## Make it yours

The program is small (Python, no dependencies) and comes with instructions for coding agents:
`AGENTS.md` and a skill in `.claude/skills/agentsoneq-dev`. Open the checkout in Herdr and ask your
own agent for what you miss: "add a column for agents that are in review", "recognize my agent's
permission dialog". It will know where things go and what not to break.

```sh
python3 -W error -m unittest discover -s tests    # Python 3.11 or newer
```

## License

Apache-2.0, see [LICENSE](LICENSE), the same license as Herdr. The table of theme colors comes from Herdr; see [NOTICE](NOTICE).

Written with [Claude Code](https://claude.com/claude-code), directed, tested and used daily by the author:
in daily use on multi-agent projects since late November 2026, public since 13 December 2026.

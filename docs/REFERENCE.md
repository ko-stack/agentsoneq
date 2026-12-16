# Reference

Every command, option, key and sidebar token. For a guided tour see the [user guide](GUIDE.md); for
how it works inside, [ARCHITECTURE.md](../ARCHITECTURE.md).

**Contents:** [Install](#install) · [A workspace of its own](#a-workspace-of-its-own) ·
[Tab bar counter and sidebar labels](#tab-bar-counter-and-sidebar-labels) ·
[Colors](#colors-follow-herdrs-theme) · [Configuration](#configuration) · [Keys](#keys) ·
[Agents & skills](#what-a-projects-agents-can-do) · [Inspecting an agent](#inspecting-an-agent) ·
[Queue, notifications, statistics](#queue-notifications-statistics) ·
[Agents sharing files](#agents-sharing-files) · [Background-job marks](#background-job-marks-for-agents) ·
[How the columns are decided](#how-the-columns-are-decided)

## Install

From a checkout, which gives you the plugin and the command:

```sh
git clone https://github.com/ko-stack/agentsoneq ~/agentsoneq
herdr plugin link ~/agentsoneq
export PATH="$HOME/agentsoneq/bin:$PATH"   # add this line to your shell config
```

The command is `agentsoneq`; `aoq` is its short name and runs the same program.

Or as a Herdr plugin only:

```sh
herdr plugin install ko-stack/agentsoneq
```

That gives you the panes and actions below. Herdr keeps an installed plugin in a folder of its own whose
path changes with every update, so the command, the tab bar counter and the agent hooks need the checkout.

The plugin gives you two panes (`board` as a popup, `tree` as a split) and two actions
(`agentsoneq.board`, `agentsoneq.tree`). Bind them in `~/.config/herdr/config.toml`:

```toml
[[keys.command]]
key = "prefix+m"
type = "plugin_action"
command = "agentsoneq.board"
description = "agent board"

[[keys.command]]
key = "prefix+t"
type = "plugin_action"
command = "agentsoneq.tree"
description = "project tree"
```

Without the plugin system, run the launcher directly; it finds a suitable Python by itself:

```toml
[[keys.command]]
key = "prefix+m"
type = "popup"
command = "/path/to/agentsoneq/bin/agentsoneq board"
width = "95%"
height = "90%"
```

`pipx install .` or `uv tool install .` also put a `agentsoneq` command on your PATH.

### A workspace of its own

```sh
agentsoneq dock            # or: agentsoneq dock --view tree
```

creates a workspace named `BOARD` (`[dock] label` in the config) that runs the board and moves
it to the top of Herdr's sidebar.
The board is then one click away and the tab bars of your project workspaces hold only agents.
After a restart of Herdr's server the workspace comes back with a bare shell in it, and the board is started
there again by itself (once: a board you close stays closed). Run the command again to change the view; it
finds the workspace by its label.

### Tab bar counter and sidebar labels

`agentsoneq bar` prints the counter. It is also the program's heartbeat: the same call reports the
sidebar tokens, sends notifications, accounts time for the statistics, checks the watches, delivers queued
prompts and tells an agent to go ahead when its question with a default got no answer in time, so
these work while the board is closed. (Queued prompts are also delivered while a board or tree is open.)
`agentsoneq here` names the project of the focused tab (`🅐 api`), so you can tell where you are when
you look at one tab. It only reads Herdr's state and can run every second. Herdr shows the tab bar text
in one color; for the project's color set `tab_accent = true` under `[theme]` in agentsoneq's config:
the active tab, and the border of the focused pane, then take the color the project has in the sidebar.
Herdr has one accent color for everything, so `agentsoneq here` rewrites `accent` in `[theme.custom]` of
Herdr's config when you change project and has Herdr reload it. The comment it adds keeps your own
accent, which comes back in the board's workspace and in projects without a color.
Add to `~/.config/herdr/config.toml`:

```toml
[ui]
tab_bar_right = [
  { type = "command", command = "/path/to/agentsoneq/bin/agentsoneq here", interval_seconds = 1, timeout_seconds = 3 },
  { type = "command", command = "/path/to/agentsoneq/bin/agentsoneq bar", interval_seconds = 10, timeout_seconds = 10 },
  { type = "datetime", format = "%H:%M" },
]
agent_panel_sort = "spaces"   # agents listed under their project

# Projects: icon and name in the project's color, then group and the three counters.
# List a $aoq_space_<color> token for every color you use (a row takes at most 16 tokens); the fg values are placeholders that
# agentsoneq replaces with your theme's colors (see "Colors follow Herdr's theme").
[ui.sidebar.spaces]
rows = [
  [{ token = "$aoq_space_blue", fg = "#1f74ed", bold = true }, { token = "$aoq_space_green", fg = "#198b35", bold = true },
   { token = "$aoq_space_purple", fg = "#9c53e6", bold = true }, { token = "$aoq_space_plain", bold = true },
   { token = "$aoq_dock", fg = "#ca5405", bold = true }, "$aoq_dock_name"],
  ["$aoq_group", { token = "$aoq_n_attention", fg = "#e72a3a", bold = true },
   { token = "$aoq_n_working", fg = "#198b35", bold = true }, { token = "$aoq_n_idle", fg = "#9f7004", bold = true }],
]

# Agents: project icon and who is working in the project's color, the task, status, last message.
[ui.sidebar.agents]
rows = [
  [{ token = "$aoq_agent_blue", fg = "#1f74ed", bold = true }, { token = "$aoq_agent_green", fg = "#198b35", bold = true },
   { token = "$aoq_agent_purple", fg = "#9c53e6", bold = true }, { token = "$aoq_agent_plain", bold = true }],
  ["$aoq_task"],
  [{ token = "$aoq_status", bold = true, rules = [
     { starts_with = "needs", fg = "#e72a3a" }, { starts_with = "decision", fg = "#e72a3a" }, { starts_with = "asked", fg = "#e72a3a" },
     { starts_with = "working", fg = "#198b35" }, { starts_with = "background", fg = "#198b35" }, { starts_with = "done", fg = "#9f7004" }, { starts_with = "new", fg = "#1f74ed" }] }],
  [{ token = "$aoq_msg", dim = true }],
]
```

A simpler setup without colors: `rows = [["$aoq_icon", "workspace"], ["$aoq_group", "$aoq_counts"]]` for
spaces and `[[{ token = "$aoq_agent", bold = true }], ["$aoq_status"], ["$aoq_msg"]]` for agents.

| Token | Row | Content |
|---|---|---|
| `$aoq_icon` | space, agent | project icon from the config |
| `$aoq_group` | space | group name and icon |
| `$aoq_gap` | space | an invisible character on the board's own workspace only; a row `["$aoq_gap"]` gives an empty line under it |
| `$aoq_rule` | space | a line (`[dock] rule`) on the board's own workspace only; a row `[{ token = "$aoq_rule", dim = true }]` draws a divider under it |
| `$aoq_dock` | space | a marker (`◆`) on the board's own workspace only; give it a color to make that row stand out: `{ token = "$aoq_dock", fg = "#ca5405", bold = true }` |
| `$aoq_n_attention`, `$aoq_n_working`, `$aoq_n_idle` | space | the same three numbers as separate tokens (empty when zero), so each can have its own `fg` and no pictograph is needed; on the board's own workspace they are the totals |
| `$aoq_counts` | space | `🔴1 🟢2 🟡3` for that project |
| `$aoq_agent` | agent | who is working, kept short so it fits the sidebar: the name the skill's agent goes by with its role (`Mary · analyst`, from a skill description that opens with `Mary, the …`), else the skill the agent runs under (`code-review`: the last one Claude Code's transcript attributes a message to), else the kind of agent (`claude`) |
| `$aoq_task` | agent | what that agent is on: the name you gave its pane or tab (`checkout-form`); empty when that only repeats the skill |
| `$aoq_agent_<color>` | agent | the project's icon and the same text (`🅒 code-review`), but only in the token of the project's color (`[projects.x] color`: blue, green, red, yellow, purple, teal, pink, brown, gray, white, orange; `plain` without one), so the name can take the project's color. List them all in one row, each with its own `fg`; the empty ones take no room |
| | | Herdr takes a fixed `fg` per token. Write any hex value there and let AgentsOneQ keep it in step with Herdr's theme (see [Colors](#colors-follow-herdrs-theme)). Give `white` and `plain` no `fg`: they then use the theme's own text color |
| `$aoq_mark_<color>` | space | the project's icon, in the token of the project's color in the same way. Without `icon` a project gets its first letter in a circle (🅒 for `core`), which takes a color well |
| `$aoq_space_<color>` | space | the project's icon and name (`🅒 core`), in the token of the project's color in the same way, so both take that color like an agent's row does. Use it instead of `$aoq_mark_<color>` and Herdr's own `workspace` (which takes one fixed color for every project); with `workspace` beside it the name shows twice. Herdr takes at most 16 tokens in a row, so the icon and the name share one token |
| `$aoq_dock_name` | space | the label of the board's own workspace (`[dock] label`), which has no `$aoq_space_<color>` |
| `$aoq_status` | agent | `needs you`, `decision pending`, `asked you a question`, `working · Bash`, `background job`, `done · 12 min ago`, `new · done, not seen yet`; plain text, so color it with rules: `{ token = "$aoq_status", bold = true, rules = [{ starts_with = "needs", fg = "#e72a3a" }, { starts_with = "working", fg = "#198b35" }] }` |
| `$aoq_msg` | agent | the agent's last message (from its own report, else from its transcript) |

Tokens expire after 45 s, so nothing stale is left if the counter stops.

### Colors follow Herdr's theme

AgentsOneQ has no colors of its own. It reads `[theme]` from Herdr's `config.toml` (the built-in
theme by `name`, then your `[theme.custom]` overrides) and uses that palette:

| AgentsOneQ | Herdr theme color |
|---|---|
| project colors `blue` `green` `red` `yellow` `teal` | the same names |
| `purple`, `orange`, `gray` | `mauve`, `peach`, `overlay1` |
| `white` | the theme's text color |
| `pink`, `brown` | not in a Herdr palette: blended from `red` + `mauve` and `peach` + `overlay0`, so they stay in the theme's tone |
| needs you / working / done | `red` / `green` / `yellow` |

- **Board and tree** pick the change up within a second of Herdr's config being saved. They ask the
  terminal for the theme's exact colors; a terminal that cannot redefine its palette shows the nearest
  of its 256 colors (`[theme] exact_colors = false` forces that). With Herdr's `terminal` theme they
  use the terminal's own colors.
- **Sidebar tokens** take only a fixed hex `fg` in Herdr, so following the theme means rewriting those
  values. `agentsoneq theme --apply` does it once; with `[theme] sync_sidebar = true` in
  AgentsOneQ's config the tab-bar command does it whenever the theme changes, and has Herdr reload
  its config. Only the `fg` of `$aoq_*` tokens and of the `$aoq_status` rules is touched, and
  only where one is already written; the first change leaves a copy in `config.toml.before-agentsoneq`.
- **Background.** A Herdr theme colors Herdr's own interface; panes, and by default the sidebar, keep
  the background of the terminal Herdr runs in. A dark theme in a light terminal therefore gives
  pale colors on white. The board and tree avoid that by painting the theme's panel background and
  text color themselves (with 256 colors; not with the `terminal` theme, which has no colors of its own).
- Two lines under Herdr's `[theme.custom]` are kept in step with the theme when you mark them with a
  `# agentsoneq` comment (the value you write does not matter, it is replaced):
  `sidebar_bg = "reset"  # agentsoneq` gives the sidebar the theme's panel background,
  `active_row_bg = "reset"  # agentsoneq` takes away the block behind the focused workspace and agent, and
  `overlay1 = "reset"  # agentsoneq` gives the tab bar's counter, which Herdr draws in the dim
  `overlay1`, the theme's brighter secondary text.
- With `auto_switch = true` Herdr picks its dark or light theme from the terminal it runs in, which
  cannot be seen from outside: say which one to follow with `[theme] appearance = "dark"` or `"light"`.

`agentsoneq theme` prints the theme in use and the colors taken from it.

Herdr draws its sidebar itself, so it cannot be turned into a nested tree from outside. For groups
and files, open the project tree as a split (`agentsoneq.tree`) and keep it beside your panes.

## Configuration

`agentsoneq config --init` writes a commented example to `~/.config/agentsoneq/config.toml`
(`AGENTSONEQ_CONFIG` overrides the path). Everything is optional. A project is a Herdr workspace,
by its label:

```toml
[groups.Backend]
projects = ["api", "worker"]

[projects.api]
color = "blue"            # blue green red yellow purple teal pink brown gray white orange; the icon is the first letter in a circle
dir = "~/code/api"        # file tree root; default: the folder most of its panes are in

[processes]
watch = ["blender", "ffmpeg", "docker"]   # heavy processes to show under PROGRAMS

[files]
open_with = "split"       # split | tab | system
```

`agentsoneq doctor` shows which config and Herdr it found, and where the agent hooks are missing.

## Keys

The first line is a menu you can click: Board · Projects & files · Agents & skills · Statistics · Help.

| Everywhere | |
|---|---|
| Tab | next view |
| Enter, click | jump to the agent |
| i | inspect: hooks, MCP servers, skills, subagents, plugins, permissions, instruction files |
| a | answer: the agent's live screen; 1–9, arrows, Enter, Space go to the agent, x sends Esc |
| p | send a prompt now |
| + / - | queue a prompt for when the agent is free / clear its queue |
| n | new agent in the selected project |
| O | open a project: pick one from the config or pick a folder (same as the menu button `+ Open project`) |
| m | toggle background-job mark |
| v | recent pane output |
| s, ? | statistics, help (also in the menu) |
| r | refresh |
| q / Esc | close (not in `--stay` mode) |

| Board | |
|---|---|
| ←→↑↓ | move between cards |
| f, click on top row | filter by group or project |

| Tree | |
|---|---|
| ↑↓ / j k, PgUp PgDn | move |
| → / ←, Space, click on ▸ | unfold / fold |
| / | search rows and file names, also in folded folders; `/` then Enter = next match |
| Enter | jump to agent or project, open file |
| e / t / o | open file in a split / a new tab / the system viewer |
| v | whole file |
| y | copy path |
| . | show hidden files |

## Clickable file links

Herdr opens a web link when you Ctrl-click it, but not a link to a file. With AgentsOneQ installed as a
Herdr plugin (`herdr plugin link` or `herdr plugin install`), Ctrl-click on a `file://` link opens the file
with the system's default app, and a folder in the file manager (`agentsoneq open-link`, `open` on macOS,
`xdg-open` elsewhere). A `:12` line suffix is dropped.

The agent has to write the link as a link, not as plain text:

- **Claude Code** writes a Markdown link such as `[README](/home/me/project/README.md)` as a terminal
  link, but only when it knows the terminal supports links, which it does not for Herdr. Set
  `"FORCE_HYPERLINK": "1"` in the `env` block of `~/.claude/settings.json`; new sessions pick it up.
  A bare path or a path in backticks stays plain text.
- Tell your agents to write paths as Markdown links with the absolute path (see
  [Instructions for your agents](agent-instructions.md)).

Links open only while Herdr's mouse capture is on (`ui.mouse_capture`, on by default). The click is
Ctrl-click on every system, macOS included; your terminal has to pass it to Herdr.

## What a project's agents can do

**Agents & skills** (in the menu) lists, per project, the subagents and skills defined for it (its own, those shared
from parent folders, and yours), grouped by where they come from. Selecting one shows it in plain
words: what it does, when to use it, which tools it may use, which model it runs on, and where its
file is. Two buttons follow:

- **Open its code** opens the file in your editor (`Enter`).
- **Change it with …** asks what should change and starts a new agent in that project with that task
  (`c`). The first prompt and the button's name are yours to set, for example to hand the work to a
  skill that maintains agents:

```toml
[agents]
edit_label = "Toolsmith"
edit_prompt = "/toolsmith Update the agent in {path} ({name}). {request}"
```

`agentsoneq tree --agents` opens this view directly.

## Inspecting an agent

```sh
agentsoneq inspect reviewer        # by agent name or pane id; --json for data
agentsoneq inspect ~/code/api      # or a folder: what an agent started there would get
agentsoneq inspect --focused       # the agent in the focused pane, for a key binding
```

On the board, press `i` on a card. Herdr's own right-click menus are fixed and cannot be extended, so for
an agent you are looking at, bind a key to a popup:

```toml
[[keys.command]]
key = "prefix+i"
type = "popup"
command = "sh -c 'agentsoneq inspect --focused 2>&1 | LESS= less'"
```

Claude Code shows this per session (`/hooks`, `/mcp`, `/skills`, `/permissions`) and its agent view
lists sessions with their state, but not what each one is configured with. This view puts it on one
screen for any agent, without entering it. It reads the configuration files, so it shows what is
configured; a session that started before a file changed still runs with the old content, and such
sessions are flagged. MCP server secrets (headers, environment, URL query) are never shown.

## Queue, notifications, statistics

```sh
agentsoneq queue reviewer "Now review the diff in src/"   # by agent name or pane id
agentsoneq queue --list
agentsoneq queue reviewer --clear
agentsoneq stats --days 7
```

A queued prompt goes out when the agent is in DONE with no dialog on screen, one prompt
per turn. If Herdr rejects it, it stays first in the queue. A queue is dropped when its pane closes.

Notifications fire on a change of column: into NEEDS YOU, and from WORKING to DONE.
An agent that waits for its own background job stays in WORKING, so it does not report "done" early.
Herdr has its own toasts and sounds for agent states; to avoid doubles ours are silent by default.

```toml
[notify]
enabled = true
on = ["attention", "done"]
method = "herdr"     # herdr | system | both
sound = false
badge = false        # macOS: the number of agents that need you on a Dock icon, see below
badge_dir = ""       # the folder a click on that icon starts Herdr in; empty: your home folder
badge_profile = ""   # Apple's Terminal: the profile of the window that click opens; empty: the one Terminal starts with

[conflicts]
enabled = true       # agents in separate git worktrees never trigger this

[agents]
default_kind = "claude"   # what n starts: claude, codex, gemini, opencode, …

[vcs]
enabled = true
```

Statistics are sampled on each tab-bar tick and kept for 30 days in
`~/.local/state/agentsoneq/stats.json`. Nothing leaves your machine.

### A window of its own

`agentsoneq app install` gives Herdr a window of its own with the AgentsOneQ icon, apart from your terminal:
you can close or open your terminal without touching it, and closing the window only detaches from Herdr (the
agents run on in Herdr's server).

- **macOS:** builds **AgentsOneQ.app** from `macos/` (Swift and [SwiftTerm](https://github.com/migueldeicaza/SwiftTerm);
  needs Xcode or its command line tools) into `~/Applications`, signed for your machine only. The window takes
  its font and colors from the Terminal profile in `badge_profile` (empty: Terminal's colors are not used).
  Its Dock icon carries the number of agents that need you, so the script icon described below is not started
  while the app is installed. Option is not Meta, as in Terminal, so it types @, [ and ] on keyboards that need it.
- **Linux:** a desktop entry, `~/.local/share/applications/agentsoneq.desktop`, with the icon, that starts
  `herdr` in the first of Ghostty, kitty, WezTerm, Alacritty, foot or xterm that is installed, in a window with a
  class of its own: your dock or task bar shows it as AgentsOneQ, not as one more terminal window.

### A number in the Dock (macOS)

With `badge = true` under `[notify]` the heartbeat starts a small application, **AgentsOneQ**, whose Dock icon
carries the number of agents under NEEDS YOU: the number the tab bar shows as `‼ 2 NEED YOU`. A click on the
icon brings the terminal that shows Herdr to the front. In Apple's Terminal it picks the window that holds
Herdr; macOS asks once whether AgentsOneQ may control Terminal for that, and without the permission the
click brings Terminal forward as it is.

When no terminal shows Herdr (it is not running, or its window was closed), the click starts it: a new
terminal window opens in `badge_dir` and runs `herdr`, which attaches to your session. That makes the icon,
kept in the Dock, the way to start Herdr. The window comes from the application that opens `.command` files
on your Mac (Terminal unless you changed it), and a shell stays in it when Herdr ends. Apple's Terminal opens
such a window with its default profile; the window is switched to the profile Terminal opens its windows with
when it starts, or to the one you name in `badge_profile`, so that Herdr looks as it does in a window you
opened yourself.

The number sits on an icon of its own because the terminal's icon cannot carry it: the Dock ignores a badge
that another program writes, and Apple's Terminal badges its icon with the number of windows that rang a bell,
whatever the number of bells.

- The application is built on first use (with macOS's `osacompile`) as `AgentsOneQ.app` in the state
  directory, and is started hidden: it does not take the keyboard from the application you are in. For a
  fixed place in the Dock, right-click the icon, Options, Keep in Dock.
- No stale number: it disappears when the heartbeat has been silent for 45 seconds, and after ten minutes of
  silence the application quits. Clicked in the Dock while Herdr is not running, it starts Herdr and stays. It also quits when you set `badge = false`. Quit by hand, it is started
  again by the next heartbeat.
- Like every application with a Dock icon it is listed in the application switcher (Cmd-Tab); chosen there,
  it takes you to the terminal as a click does.
- After an update of AgentsOneQ that changes the application it is rebuilt, and macOS may ask for the
  permission again.
- `agentsoneq doctor` says whether it runs and shows its last error.

## Agents sharing files

Several agents in one folder overwrite each other and repeat each other's work. Locking files or
refusing edits stops the damage but also stops the work. AgentsOneQ takes the other route: **nothing
is refused because another agent is active.** An agent that edits a file another one changed learns what
changed and for which task, builds on that version, and the other agent is told.

What happens when agent B edits a file that agent A changed after B last read it depends on who looks at
the edit first.

**Claude Code refuses the edit by itself** ("File has been modified since read") before the hooks see it.
It does so when the agent edits from a script (seen with Claude Code 2.1.337). Nothing is overwritten. B
reads the file again, and with that read B gets A's change as a diff, with A's task. B then edits on top
of A's version.

**The edit reaches the hooks first.** Then it is fitted to the file as it is now, and B is stopped only
when its edit cannot be applied, with everything it needs to combine both changes:

| Situation | Outcome |
|---|---|
| B's edit is away from A's lines | Applied on top of A's version. B is told what A changed (diff) and why (A's task). |
| B's edit is right next to A's lines | Applied, with a note to check that the two changes make sense together. |
| A changed the very text B wants to replace | Cannot be applied as written. B gets A's diff and A's task and is asked to make one edit that keeps both. Only if the two goals exclude each other does B stop and ask you. |
| B rewrites the whole file from its old view | B is told whether the two versions combine cleanly (three-way merge) and rewrites on top of A's. Claude Code refuses such a write by itself, so nothing is lost. |

In every case **A is told too**, at its next step: who changed the file after it. A hears it once, and
again only after it has looked at the file in between.

Around that:

- **Tasks.** A prompt you give an agent becomes its current task. A prompt of at most three words ("yes, do
  it") goes on with the task instead of replacing it. A new prompt comes with what the other agents active
  in the same project are doing: their task, what you said to them since, how their last message began,
  and the files they edited. The agent is asked to report overlap instead of doing the same work twice.
  `agentsoneq claims` prints the same for an agent that wants to look before it acts.
- **Announcements.** `agentsoneq claim src/ --task "refactor auth"` announces where an agent is
  working. Others who edit there are told once per file; they are not locked out.
  (`claims = "block"` turns announcements into locks if you want them.)
- **Shell edits.** Changes made by shell commands (`sed -i`, `>>`, formatters, scripts) are noticed:
  after each shell command, files the agents know about whose modification time moved count as changed
  by that agent.

To decide whether an edit fits, the version each agent last saw is kept as a snapshot (files up to
2 MB, for 24 hours, in `~/.local/state/agentsoneq/snapshots`).

Install the hooks into a project (or with `--settings ~/.claude/settings.json` for all projects):

```sh
cd your-project
agentsoneq hooks install --user   # once, for every project: merges into ~/.claude/settings.json
agentsoneq hooks install      # merges into .claude/settings.json, keeps existing hooks, writes a backup
agentsoneq hooks print        # or print the JSON and add it yourself
agentsoneq claims             # who is working on what: tasks, announced paths, edited files
agentsoneq release            # withdraw your announcements
```

On the board a card shows `⚠ same file: status.md ↔ reviewer` when two agents changed one file
recently and `🔒 2` for announced paths; the tree's detail pane shows each agent's task.

```toml
[coordination]
enabled = true
share_tasks = true
stale_writes = "merge"   # merge (fit the edit to the new version) | block | warn | off
merge_margin_lines = 3   # closer than this to the other agent's lines counts as "right next to"
claims = "inform"        # inform | block | off
recent_minutes = 30      # how long another agent's change counts as fresh
active_minutes = 60
claim_minutes = 60
```

Limits, stated plainly:

- Which of the two paths an edit takes is decided by Claude Code, not by AgentsOneQ, and has changed
  between its versions.
- The check is textual. Two edits in different places can still contradict each other in meaning
  (one renames a function, the other calls it by the old name). The agent sees the other's diff and
  task and is asked to check, but tests and review remain the real safety net.
- The hooks are for **Claude Code**. Other agents appear on the board but do not take part.
- A file nobody has read through an agent is not tracked, so a shell command that rewrites such a
  file goes unnoticed until someone opens it.
- A shell command's changes are attributed to the agent that ran it; a human saving the same file
  during that command would be misattributed.
- Only files are tracked. What an agent does to a server, a database or a running service leaves no trace
  here: the other agents can tell it only from its task and its last message.
- Prompts are stored locally (first 300 characters, in `~/.local/state/agentsoneq/coord.json`), and so is
  the beginning of each agent's last message, so they can be shown to the other agents. Set
  `share_tasks = false` to stop that.
- For long parallel work on the same files, separate jj workspaces or git worktrees are still the
  right tool; this layer is for agents that share one working copy.

## Background-job marks for agents

Put this in your agents' instructions (AGENTS.md / CLAUDE.md):

> When you start a long job that runs outside your session and you wait for its result, mark yourself:
> `agentsoneq mark "$HERDR_PANE_ID" "what runs, when the result is due" --pid <pid>`.
> The mark expires when all pids exit or when you start working again.
> Remove it early with `agentsoneq mark "$HERDR_PANE_ID" --unmark`.

> The board finds a question only at the end of an agent's last message. For anything more reliable the
> agents must be told to use the three commands below: see [agent-instructions.md](agent-instructions.md).

### A question on the card

An agent that needs a decision can say so itself instead of leaving it at the end of a long message:

```sh
agentsoneq ask "$HERDR_PANE_ID" "Mesh 0.2 mm takes 6 h, 0.4 mm takes 40 min. Which one?"
```

Its card moves to NEEDS YOU with the question on it, and the question is what the sidebar shows as its
last message. It is withdrawn when the agent works again after your answer (or with `ask "$HERDR_PANE_ID" -`).
With the agent hooks, a prompt you type settles the question also while the agent is still working.

An agent that can name a safe way to go on says so, and how long it will wait for you:

```sh
agentsoneq ask "$HERDR_PANE_ID" "Mesh 0.2 mm takes 6 h, 0.4 mm takes 40 min. Which one?" \
    --default "0.4 mm now, 0.2 mm overnight if the result looks coarse" --after 2h
```

The card then says `if no answer: … (~1 h 40 min left)`. Your answer, at any time, withdraws the question
and its default. With no answer when the time is up, the heartbeat tells the agent to go ahead with the
default it named, once the agent has stopped and has no dialog on its screen, and you get a notification.
`--after` takes what `eta` takes (`40m`, `2h`, `18:30`); without it the wait is `[ask] default_after`.
A question without `--default` waits for you as long as it takes.

```toml
[ask]
default_after = "2h"     # the wait when the agent names none
act_on_default = true    # false: the default is only shown on the card; the agent waits for you
```

**When an agent asks in passing.** An agent that ends its turn with a question in the last lines of a long
reply, or with "if you want, I can …", leaves you to find out what it wants. With

```toml
[ask]
enforce = true
```

such a turn does not end at once. The agent is sent back one time and told to choose: it needs your answer,
then it ends its reply with the question as a section of its own (what is to be decided, the options and
what each costs, its recommendation, the question as the last line) and puts the question on its card; or it
needs nothing, then it ends with one line that states the result. The check is the board's own reading of
the final message (`[detect]`), no model involved; a question the agent already put on its card in that
turn passes, and so does a run nobody reads (`claude -p`, an agent started by another agent's shell). It
costs one more short step of the agent on each such turn. Needs the agent hooks; off by default.

A default is the agent's own choice, so tell your agents when one is in order: for a step that is cheap to
undo, never for something costly, irreversible or outside the project
([agent-instructions.md](agent-instructions.md)). A question is shown for an agent in a Herdr
pane; a session outside Herdr has no card.

### Waiting without polling

An agent that waits for something outside itself should not sit in a loop checking for it. It leaves a
watch and ends its turn; the heartbeat checks the condition, with no model involved, and prompts the
agent when it holds:

```sh
agentsoneq watch "$HERDR_PANE_ID" --file results/run42.json --then "The run is done: read results/run42.json and summarize."
agentsoneq watch "$HERDR_PANE_ID" --pid 4242 --then "The solver exited. Check its log."
agentsoneq watch "$HERDR_PANE_ID" --gone build.lock
agentsoneq watch "$HERDR_PANE_ID" --cmd "gh pr checks 17 | grep -q pass" --every 120 --then "CI is green on PR 17."
agentsoneq watch --list
agentsoneq watch --cancel 3
```

While it waits, the agent is shown under WORKING as `waiting for: file …`, not as "your turn". A watch
is checked every 30 s by default (`--every`, at least 10), fires once, and is dropped after 24 hours
(`--hours`) or when its pane closes. `--cmd` runs a shell command in the folder the watch was created
in, with your rights, like anything else an agent runs; it has 4 seconds, and at most three such
commands are run per tick. Watches need the heartbeat (`agentsoneq bar` in the tab bar).

### Estimates

An agent can say when it expects to be done; its card and its sidebar status then count down
(`~25 min left`, later `overdue 4 min`):

```sh
agentsoneq eta "$HERDR_PANE_ID" 40m        # also 2h, 1h30m, 90 (minutes), or a clock time: 18:30
agentsoneq eta "$HERDR_PANE_ID" -          # remove it
agentsoneq mark "$HERDR_PANE_ID" "mesh + solve" --pid 4242 --eta 2h    # with a background-job mark
```

For your agents' instructions:

> When you start work that will take more than a few minutes, say how long you expect it to take:
> `agentsoneq eta "$HERDR_PANE_ID" <time>`. Update it when your estimate changes.

The estimate is the agent's own and is only as good as the agent's guess. It is most reliable for
jobs whose duration is known from earlier runs (a build, a test suite, a simulation with a fixed
number of steps) and least for open-ended work. It is dropped when the agent finishes.

The board also notices on its own when an idle agent has a busy child process, a running Claude Code
shell command, or a "still running" note on screen.

## How the columns are decided

| Column | When |
|---|---|
| NEEDS YOU | Herdr reports `blocked`, a permission/question dialog is on screen, or the agent ended its turn with a question to you (`[detect] question_patterns`) or with an offer, a choice or a proposal (`[detect] offer_patterns`: English phrases by default, add your agents' language; `[]` turns it off; an offer, unlike a question, counts only until you have looked at the agent's pane, then the card moves to DONE; what the agent quotes is skipped: block quotes, code blocks, and words in quotation marks that the sentence goes on after; so are Claude Code's own notes above the input box, such as `new task? /clear to save …`) |
| WORKING | Herdr reports working, or the agent is idle but has a busy child, a running shell command or a mark |
| DONE | everything else from an agent: it finished its turn and asked nothing |
| PROGRAMS | what is actually running: an agent's busy child processes (a simulation, a build; with CPU, run time and the agent that started it), a pane whose foreground process is not a shell or an agent, and watched processes that belong to no pane |

**New, not seen yet.** NEEDS YOU is also the inbox. An agent whose turn ends while you are elsewhere is shown
there, below the agents that are blocked, with `new, not seen yet` (sidebar: `new · done, not seen yet`) until
its pane has had the focus or you open it from the board. Then the card moves to DONE, or to WORKING when the
agent left a job running (`background job running (agent is waiting for it)`). The statistics and the queue go by
the agent's real state, not by where the card is shown.

**One conversation in two panes.** When the same session is resumed in two panes, both cards show the same
message, question and time, and each says `same conversation as <the other>`: what you see on one card may
have happened in the other pane.

**Who started whom.** When an agent starts another one through Herdr (`herdr agent start`, `tab
create`, `pane split` in a shell command), the new agent's card says `started by <name>` and the
starter's says how many it started. This needs the agent hooks.

Only agents in Herdr panes are shown; a session started outside Herdr has no card.

# Architecture

How AgentsOneQ works inside. For what it does and how to set it up, see the [README](README.md).

## In one paragraph

AgentsOneQ is a client of [Herdr](https://herdr.dev). It asks Herdr which workspaces, tabs and panes
exist and what the agents in them are doing, adds what it can see itself (the process table, the
agents' own files and what the agents report through their hooks), and turns that into one
`State`. Everything a user sees is drawn from that `State`: the board and tree (a curses program in a
Herdr pane), the labels in Herdr's sidebar and the counter in its tab bar. It never runs a model and
never talks to an agent's provider. Python 3.11+, standard library only.

```
   herdr (CLI + socket)   agent hooks (turns)   ps / lsof   agents' files (.claude, transcripts)
            \                   |                 |               /
             +------------------+--------+--------+--------------+
                                         v
                              collect.collect()  ->  State (workspaces, tabs, cards)
                                         |
          +------------------------------+-------------------------------+
          v                              v                               v
   app.py (curses)               sidebar.report()                  cli.cmd_bar()
   board / tree / pages          $aoq_* tokens in               one line for Herdr's tab bar,
   in a Herdr pane               Herdr's own sidebar               then tick.tick(): notifications,
                                                                   time accounting, prompt queue

   agent hooks (Claude Code)  ->  agentsoneq hook  ->  coord.py + merge.py  ->  state files
```

## How it runs

| | Started by | Lives | Does |
|---|---|---|---|
| **The heartbeat** | Herdr's tab bar, every few seconds: `agentsoneq bar` | a fraction of a second | prints the counter, reports sidebar tokens, sends notifications, accounts time, checks watches, delivers queued prompts, tells an agent to go ahead with the default of a question nobody answered, keeps sidebar colors in step with the theme, writes the number for the Dock badge (macOS) |
| **The project line** | Herdr's tab bar, every second: `agentsoneq here` | a few hundredths of a second | prints the focused tab's project; with `[theme] tab_accent` sets Herdr's accent to the project's color and has Herdr reload its config |
| **The views** | you: `agentsoneq board` / `tree` (a pane, a popup, or the docked workspace) | as long as the pane | draws the board, tree, agents & skills, statistics, help |

So the sidebar, notifications and the queue work while no board is open. Nothing runs as a daemon, with
two exceptions the user turns on. The Dock badge (`[notify] badge`, macOS) is a script application that stays open
to hold a Dock icon; it only reads the file the heartbeat writes, and quits when the heartbeat stops. The window of
its own (`agentsoneq app install`, `macos/`) is a Swift application that runs Herdr's client in a terminal view and
reads the count for its Dock icon from `app.json`; while it is installed the script application is not started.
On Linux the window is a desktop entry (`desktop.py`) that starts Herdr in a terminal with a window class of its own.
A third entry point, `agentsoneq hook`, is started by the agent itself on its hook events (see
[Coordination](#coordination-between-agents)).

## Modules

| Module | Responsibility |
|---|---|
| `cli.py` | the commands; each `cmd_*` is one subcommand |
| `config.py` | defaults, the user's `config.toml`, validation, project settings (icon, color, group, dir) |
| `tools.py` | the only place that starts other programs: `Herdr` (CLI and socket), `ps`, `lsof`, `git`, and for the Dock badge `osacompile` and `open` |
| `collect.py` | one pass over everything -> `State`; decides each card's column (`classify`) |
| `app.py` | the curses program: menu bar, view switching, the worker thread, shared actions (answer, prompt, queue, new agent, inspect), colors |
| `board.py`, `tree.py` | the two main views; they only draw `app.state` and turn keys and clicks into `app` actions |
| `sidebar.py` | `State` -> `$aoq_*` tokens for Herdr's sidebar rows |
| `theme.py` | Herdr's theme -> colors for the views and for the sidebar tokens |
| `tick.py` | what the heartbeat does besides drawing: notifications, statistics, the prompt queue |
| `marks.py` | background-job marks, and the locked JSON state files everything else uses |
| `here.py` | `agentsoneq here`: the focused project for the tab bar and the tab accent; loaded without `cli.py` |
| `desktop.py`, `macos/` | `agentsoneq app install`: the window of its own (a Linux desktop entry; AgentsOneQ.app, Swift) |
| `badge.py`, `badge.js` | the Dock badge (macOS): the heartbeat's part, and the script application that holds the Dock icon |
| `agentinfo.py` | what an agent is configured with (hooks, MCP servers, skills, subagents, permissions), read from the files Claude Code reads; the roster for "Agents & skills" |
| `hooks.py`, `coord.py`, `merge.py` | coordination between agents that share files |
| `demo.py` | a made-up `State` for `--demo` and the README screenshots |
| `util.py` | small text helpers |

Rule of thumb: `collect.py` and `tools.py` know about the outside world, the views know about
curses, and `State` is the only thing passed between them.

## The data: `State`

`collect.collect(cfg, herdr)` returns a `State` with

- `workspaces`: a Herdr workspace is a **project**. Its label is the key into `[projects.<label>]`.
- `tabs`
- `cards`: one per thing worth showing: an agent in a pane,
  a non-agent program in a pane, an agent's long-running child process, a watched process.

A card's `column` is `attention`, `working`, `idle` or `program`. The rules are in
[How the columns are decided](docs/REFERENCE.md#how-the-columns-are-decided); in code they are `classify()`
plus the screen checks in `collect()` (a dialog on screen, a question at the end of the last message,
a busy child process, a mark).

`collect(..., light=True)` skips what the counter does not need, so the heartbeat stays fast. An agent's last message
comes from its own report (the Stop hook) or, before its first report, from the end of its transcript
(`agentinfo.last_message`).

## The views

`app.App` owns the terminal. A worker thread calls `collect()` every `refresh_seconds`; the curses
loop only swaps in the finished `State`, so a slow Herdr never freezes the keys. Each view has
`draw(scr)` and `key(scr, c, mouse)` and draws into a sub-window below the menu bar (row 0 belongs to
the menu, which stays visible in every view and dialog).

Every repaint is a full one (`clearok`): terminals and curses disagree on the width of some
characters, and partial updates then leave stale cells. To keep that cheap, a repaint happens only
when `signature(state)` changes.

All text goes through `put()`, which strips pictographs (`util.plain`): the views are plain text and
colored letters. Project icons are circled letters, which take a color.

## Herdr's sidebar and tab bar

Herdr draws these itself. A program can only fill **tokens** that the user placed in the rows of
Herdr's config, and print one line for the tab bar. That shapes the design:

- **A color belongs to a token, not to a value.** To show a project's name in the project's color,
  `sidebar.report()` fills the token of that color (`$aoq_agent_blue`) and clears the others; the
  user's row lists them all, each with its `fg`.
- **`fg` is a fixed hex value**, with no reference to the theme. `theme.sync()` therefore rewrites
  the `fg` of `$aoq_*` tokens in Herdr's config when the theme changes (opt-in:
  `[theme] sync_sidebar`), and nothing else in that file.
- **At most 16 tokens per report**; more and Herdr rejects the whole report. `report()` splits.
- **Reports from one source are merged**, so a token is cleared by reporting `None`, not by leaving it out.
- **Tokens expire** (`TTL_MS`, 45 s). If the heartbeat stops, the labels disappear instead of going stale.
- **The tab-bar line has no styles**: Herdr strips them and draws it in its `overlay1` color. Hence
  words (`‼ 1 NEED YOU`), not color.
- **The active tab's color is one global setting**, `[theme.custom] accent`. To give the tab the project's
  color, `here` rewrites that one line (marked with a comment that keeps the user's own value) and has Herdr
  reload its config; the board's own workspace gets the user's accent back.
- **Links open through a link handler.** Herdr opens web links itself; `herdr-plugin.toml` registers a handler
  for `file://` links that runs `agentsoneq open-link`.
- **Menus cannot be extended.** Herdr's right-click menus and sidebar have no plugin entries, which is
  why everything interactive lives in the board's own menu bar.

## Colors

No color is written in the views. `theme.py` resolves Herdr's palette (built-in theme by name, then
`[theme.custom]`), maps AgentsOneQ's names onto it (`roles()`: `purple` is the theme's `mauve`,
`pink` and `brown` are blends, the states are `red`/`green`/`yellow`) and hands curses the nearest
palette number. `App.apply_theme()` also redefines that palette entry to the exact color where the
terminal allows it, and paints the theme's background, because a Herdr theme does not change the
background of panes. The built-in palettes are a copy of Herdr's (`src/app/state.rs`); a new Herdr
theme has to be added to `theme._BUILTIN`.

## State on disk

Everything is in `$XDG_STATE_HOME/agentsoneq/` (default `~/.local/state/agentsoneq/`), as JSON
written atomically under one file lock (`marks.locked`), because the heartbeat, a board and several
agent hooks write at the same time.

| File | Content |
|---|---|
| `marks.json` | background-job marks |
| `queue.json` | prompts waiting for an agent to be free |
| `tick.json`, `stats.json` | last seen state per agent (for notifications) and time per state |
| `coord.json` | agents' tasks, announced paths, who read and changed which file |
| `snapshots/` | a file as an agent last saw it, for three-way comparison |
| `skills.json` | how far each transcript was read, and the skill found there |
| `app.json` | for AgentsOneQ.app: the count, the time of the heartbeat, Herdr's path, the Terminal profile to copy |
| `dock`, `python` | the docked workspace's id; the Python interpreter the launcher found |
| `badge.json`, `badge-helper.json`, `agentsoneq.app` | the Dock badge: what its application reads (the count, the time of the heartbeat, the terminal to bring forward), the pid it wrote down, and the application itself, built on first use |

Deleting the directory loses statistics and queued prompts, nothing else.

## Coordination between agents

Optional, and Claude Code only for now. `agentsoneq hooks install` adds hook entries to a
`settings.json`; Claude Code then starts `agentsoneq hook` with the event on stdin:

| Event | What happens |
|---|---|
| `UserPromptSubmit` | the prompt becomes the agent's task (one of a few words goes on with the task it has); what the other agents are doing is returned as context: their task and how their last message began; a prompt typed by a person settles the question the agent had put on its card |
| `PostToolUse` Read / Edit / Write | record who has seen and who changed the file; keep a snapshot. On a read: tell the agent what another agent changed since it last saw the file (`hooks.catch_up`). On a change: tell the agents that changed the file before (`coord.tell_others`) |
| `PostToolUse` Bash | files the agents know about whose modification time moved count as changed by this agent |
| `PreToolUse` Edit / Write | if another agent changed the file since this one read it, `merge.analyze_edit` decides: goes through, goes through with a note, or the agent gets the other's diff and is asked to combine both. Claude Code may refuse such an edit itself before this hook runs (it does for edits made from a script); the agent then gets the other's diff when it reads the file again |
| `Stop` | the turn is over: its final message goes to the board (`turns.json`). With `[ask] enforce`, a turn that ends with a question or an offer that is not on the agent's card is sent back once (`hooks.ask_first`) |
| `SessionEnd` | forget the agent |

Two rules hold everywhere in `hooks.py`: **a hook must never break the agent** (any failure exits 0
and says nothing), and **nothing is refused merely because another agent is active**; an edit is
stopped only when it cannot be applied to the file as it is now.

## What is specific to Claude Code

Herdr itself knows several agents. These parts read Claude Code's own formats and would need a
counterpart for another agent:

- dialog and background-job detection on the pane's screen (`[detect]` patterns in the config),
- `agentinfo.py` (`.claude/settings*.json`, `.mcp.json`, `.claude/skills`, `.claude/agents`, transcripts),
- the hooks.

## Testing

`python3 -W error -m unittest discover -s tests` covers the logic that has no terminal in it:
classification, config, coordination and merging, marks, the theme. The curses views have no automated
tests; check them with `agentsoneq board --demo` (needs no Herdr) and regenerate the README pictures
with `python3 tools/screenshot.py`, which runs the demo board in tmux and reads the screen back.

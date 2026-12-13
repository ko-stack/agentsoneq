# User guide

A tour for someone who has just installed AgentsOneQ. Every option and key is in the
[reference](REFERENCE.md); this page is about how to use it.

**Contents:** [Set up](#1-set-up) · [The board](#2-the-board) · [Acting on an agent](#3-acting-on-an-agent) ·
[Projects & files](#4-projects--files) · [Agents & skills](#5-agents--skills) ·
[Herdr's sidebar](#6-herdrs-sidebar) · [Several agents in one folder](#7-several-agents-in-one-folder) ·
[Long jobs](#8-long-jobs) · [Troubleshooting](#troubleshooting)

## 1. Set up

**Look first.** `agentsoneq board --demo` opens the program with a made-up team and needs no Herdr.

**Install**: clone the repository, link it as a Herdr plugin (`herdr plugin link <folder>`) and put its
`bin/` on your PATH; the README has the four lines. `agentsoneq doctor` tells you whether Herdr, the config and the agent
hooks were found.

**Give the board a home.** `agentsoneq dock` creates a workspace named `BOARD` that runs the board
and moves it to the top of Herdr's sidebar. From then on the board is one click away. Run the command
again after restarting Herdr.

**Turn on the heartbeat.** Add `agentsoneq bar` to Herdr's tab bar
([snippet](REFERENCE.md#tab-bar-counter-and-sidebar-labels)). Herdr runs it every few seconds; it prints
the counter (`‼ 1 NEED YOU · 4 working · 4 done`) and does the background work: sidebar labels,
notifications, statistics, queued prompts. Without it the board still works, but only while it is open.

**Name your projects.** A project is a Herdr workspace; its label is its name. Run
`agentsoneq config --init` and give the ones you care about a color and, if you have many, a group:

```toml
[groups.Backend]
projects = ["api", "jobs"]

[projects.api]
color = "blue"

[projects.jobs]
color = "green"
```

A project's icon is its first letter in a circle, in its color. The exact shade comes from your Herdr
theme, so the board changes with it.

## 2. The board

Four columns, read from left to right in order of urgency:

- **NEEDS YOU**: everything that has something for you. First the agents that cannot continue: a permission
  prompt is on the screen, or the turn ended with a question, a choice or a proposal. Below them the agents
  that finished a turn while you were elsewhere (`new, not seen yet`); looking at the agent's pane moves the
  card on to DONE, or to WORKING if it left a job running. This is the one column to watch and keep empty.
- **WORKING**: busy. An agent that is waiting for its own build, test run or simulation stays here, so
  "done" means done.
- **DONE**: the agent finished its task and it is your turn. The card says since when.
- **PROGRAMS**: what is actually running on the machine because of your agents: test runs, servers,
  long jobs, with CPU, run time and the agent that started each. A server an agent started and forgot
  shows up here.

A card has three lines: project and agent (with the skill it works under), facts, and the agent's
last message or current tool.

```
 A api · rate-limits · review
    locks 2 · last active 0 min ago
    Running the integration tests.
```

Marks you may see in the facts line:

| Mark | Meaning |
|---|---|
| `! same file: session.py ↔ rate-limits` | this agent and another both changed that file recently |
| `! shared folder` | another active agent works in the same directory |
| `locks 2` | paths this agent has announced it is working in |
| `» 1 queued` | prompts of yours waiting for this agent to be free |
| `new, not seen yet` | its turn ended while you were elsewhere; the card stays under NEEDS YOU until you look at its pane |
| `~25 min left` / `overdue 4 min` | the agent's own estimate of when it will be done |
| `started by rate-limits` | another agent started this one |
| `↻ restart to load new settings` | hooks, environment or MCP servers in a settings file changed after the agent started; it still runs with the old ones |

The row under the menu filters the board: click a group or a project, or press `f`.
The first line is the menu: **Board · Projects & files · Agents & skills · Statistics · Help**. Click
an entry or press `Tab`. It stays visible everywhere.

### Opening a project

Click **+ Open project** in the menu (or press `O`). Pick a project from your config, or **Another folder…** and walk
to the folder. AgentsOneQ creates the Herdr workspace with the project's name, puts it in its place in the sidebar
and, if you give a name, starts an agent there. A project that is open already is brought to the front instead.

## 3. Acting on an agent

Select a card with the arrow keys or a click.

| You want to | Press | What happens |
|---|---|---|
| go to the agent | `Enter` or click | Herdr jumps to its pane |
| answer its question or permission prompt | `a` | you see its live screen; digits, arrows, Enter and Space go to the agent, `x` sends Esc |
| tell it something now | `p` | type a prompt, Enter sends it |
| tell it something when it is free | `+` | the prompt is queued and sent when the agent reaches DONE; `-` clears the queue |
| read what it did | `v` | the recent output of its pane |
| see what it is configured with | `i` | hooks, MCP servers, skills, subagents, permissions, instruction files |
| start another agent in that project | `n` | asks for a name and an optional first task |

A typical morning: open the board, press `a` on each card under NEEDS YOU and answer; then look at
DONE, read the last line of each card, and either `p` the next task or leave it.

## 4. Projects & files

The second view is a tree: group, project, tab, agent, and under each project its files.

- `→` / `←` or a click on the arrow unfolds and folds; `/` searches rows and file names.
- On a file, `Enter` or `e` opens it in your editor in a split, `t` in a new tab, `o` with the system
  viewer; `y` copies its path. The right half previews the selected file.
- Changed files carry git status letters, and a dot marks folders that contain changes.

Keep it open beside your panes: `agentsoneq tree --stay`.

## 5. Agents & skills

The third view answers "what can the agents in this project do?". Per project it lists the subagents
and skills defined for it, grouped by where they come from (the project, a parent folder, your home).
Select one to read it in plain words: what it does, when to use it, which tools it may use, which
model it runs on, where its file is. Two buttons follow:

- **Open its code** opens the file.
- **Change it with …** asks what should change and starts a new agent in that project with that task.
  The first prompt is yours to set ([`[agents] edit_prompt`](REFERENCE.md#what-a-projects-agents-can-do)).

## 6. Herdr's sidebar

Herdr draws its sidebar itself; AgentsOneQ fills in labels you place in its rows. With the
[rows from the reference](REFERENCE.md#tab-bar-counter-and-sidebar-labels) you get

- per project: its colored icon, its group, and three numbers (needs you, working, done);
- per agent: its name and skill in the project's color, its status in words (`asked you a question`,
  `working · Bash`, `done · 12 min ago`), and its last message.

**Colors.** AgentsOneQ has none of its own: it takes them from your Herdr theme. Switch the theme and
the board follows within a second. The sidebar labels need one more step, because Herdr accepts only
fixed colors there: set `[theme] sync_sidebar = true` in AgentsOneQ's config and it rewrites those
colors in Herdr's config whenever the theme changes
([details](REFERENCE.md#colors-follow-herdrs-theme)).

One thing to know: a Herdr theme does not change the background of panes. That comes from your
terminal. A dark Herdr theme in a white terminal window gives pale text on white in the sidebar;
either pick a theme that matches your terminal, or mark the `sidebar_bg` line as described in the
reference. The board paints its own background, so it is always readable.

**A number in the Dock (macOS).** To see from any application how many agents need you, set
`badge = true` under `[notify]`. The number sits on a Dock icon of AgentsOneQ's own, next to your
terminal's; a click on it takes you to Herdr, and starts Herdr in a terminal window when it is not running
([details](REFERENCE.md#a-number-in-the-dock-macos)).

## 7. Several agents in one folder

Two agents in one working copy overwrite each other and repeat each other's work. The hooks prevent that
(Claude Code only for now). Install them once for every project, or in one project only:

```sh
agentsoneq hooks install --user
cd your-project && agentsoneq hooks install
```

The same hooks let an agent tell the board when its turn is over and what its final message was, so the board
does not have to read that from the agent's screen. `agentsoneq doctor` says where they are missing, and a
card says `no hooks: read from its screen`.

From then on

- every prompt an agent receives comes with what the other agents in the project are working on (their
  task and how their last message began), and the agent is asked to tell you when its task overlaps;
- when an agent edits a file another one changed since it last read it, nothing is overwritten. The
  agent gets the other's change and task and builds on that version, and the other agent is told. With
  some Claude Code versions the edit is fitted to the new version at once; with others Claude Code
  has the agent read the file again first, and it gets the other's change with that read;
- the board shows `! same file` on both cards.

Nothing is locked and nothing is refused just because another agent is active.
[How it decides, and its limits](REFERENCE.md#agents-sharing-files).

## 8. Long jobs

An agent that starts a two-hour simulation and waits for it looks idle to Herdr. The board notices
most of these by itself (a busy child process, a running shell command). For jobs that run outside the
agent's own process, add the paragraph from
[Background-job marks](REFERENCE.md#background-job-marks-for-agents) to your agents' instructions;
they then mark themselves and stay in WORKING until the job ends.

Better still, the agent does not wait at all: it leaves a **watch** (`agentsoneq watch
"$HERDR_PANE_ID" --file results.json --then "read the results"`) and ends its turn. The heartbeat
checks for the file, with no model involved, and prompts the agent when it is there
([details](REFERENCE.md#waiting-without-polling)).

All three things below need a line in your agents' instructions; without it the board only sees what
is on the screen. The block to paste is in [agent-instructions.md](agent-instructions.md).

When an agent needs a decision, it can put the **question on its card** with `agentsoneq ask`,
so you read it on the board instead of at the end of a long message. With `--default "…" --after 2h`
it also says what it will do if you do not answer; when the time is up it is told to go ahead
([details](REFERENCE.md#a-question-on-the-card)).

An agent can also say **when it expects to be done** (`agentsoneq eta "$HERDR_PANE_ID" 2h`); its
card then counts down (`~25 min left`, `overdue 4 min`). It is the agent's own estimate: good for a
simulation or test run it has timed before, rough for open-ended work
([details](REFERENCE.md#estimates)).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The sidebar labels are empty or disappear after a while | The heartbeat is not running. Check that `agentsoneq bar` is in `tab_bar_right` with the full path; labels expire 45 s after the last tick. |
| The tab bar shows `herdr?` | The command cannot reach Herdr. Run `agentsoneq doctor`. |
| An agent with a permission prompt is not in NEEDS YOU | Its dialog is not recognized. Add a line of its text to `[detect] dialog_patterns`; the defaults match Claude Code. |
| A card says `no hooks: read from its screen` | The agent runs where the hooks are not installed: `agentsoneq hooks install --user`, then restart it. |
| An agent that asked a question sits in DONE | The check looks for a question mark, and for phrases that offer a choice ("if you want", "let me know"), in the last lines of its message. Add words to `[detect] question_patterns` or `offer_patterns`; the phrases are English unless you add your own language. |
| Too many finished agents sit in NEEDS YOU | Agents often end with a polite offer. Trim `[detect] offer_patterns`, or set it to `[]`. |
| Colors look washed out or unreadable | The Herdr theme and the terminal's background do not match; see [Herdr's sidebar](#6-herdrs-sidebar). |
| The board's colors are slightly off | The terminal does not let programs set exact colors and shows the nearest of its 256. Harmless; `[theme] exact_colors = false` makes it consistent. |
| Sidebar colors did not change with the theme | `sync_sidebar` is off, or Herdr has not reloaded its config: `agentsoneq theme --apply`, then Herdr's reload-config key. |
| Clicking does nothing | The terminal or Herdr is not passing mouse events to the pane; every action also has a key (press `?`). |
| After restarting Herdr the board's workspace is gone or not first | Run `agentsoneq dock` again. |

Still stuck: `agentsoneq overview` prints what the program sees as plain text (`--json` for the raw
data), which is the first thing to attach to a bug report.

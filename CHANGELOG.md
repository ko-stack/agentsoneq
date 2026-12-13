# Changelog

## 1.0.0 (2026-12-13)

- Renamed from herdr-commons to **AgentsOneQ**: all your agents in one queue. The command is `agentsoneq`, or
  `aoq` for short; the config is `~/.config/agentsoneq/config.toml`, the state folder `agentsoneq`, the
  sidebar tokens `$aoq_*`, the environment variables `AGENTSONEQ_*` and the marker on lines of Herdr's config
  that follow the theme `# agentsoneq`.
- The board's own workspace (`agentsoneq dock`) gets its board back after a restart of Herdr's server. Herdr
  restores the workspace with a bare shell in it, and the board had to be started again by hand.
- macOS: a click on the Dock icon starts Herdr when no terminal shows it: a new terminal window opens in
  `[notify] badge_dir` (default: your home folder) and runs `herdr`. In Apple's Terminal the window gets the
  profile Terminal starts with, or the one in `[notify] badge_profile`. The click used to do nothing while Herdr
  was not running, and brought forward a terminal without Herdr when Herdr's window had been closed.
- Fixed: the time on a card (`done 3 h ago`, `last active …`) is when the agent last wrote something itself.
  It was the transcript file's modification time, and Claude Code writes its own notes into the transcript of
  an idle session, so a conversation that ended a week ago said `done 39 min ago`.
- `[ask] enforce = true`: an agent whose turn ends with a question or an offer that it did not put on its
  card is sent back once. It either ends its reply with the question written out for you (what is to be
  decided, the options, its recommendation) and puts it on its card, or ends with one line that states the
  result. Off by default; needs the agent hooks.
- Fixed: Claude Code's hint above the input box (`new task? /clear to save …`) was read as the agent's
  question when the agent had not reported a turn yet, and put its card under NEEDS YOU.
- Two panes with the same session resumed in them say so on their cards (`same conversation as …`): they
  show the same message and question.
- Fixed: the board ended with `KeyError: 2` when the selected card was in a column with more cards than fit
  the window, and the cards below the selected one under DONE said "last active" instead of "done". A view
  that fails to draw no longer ends the board: the error is shown on the message line and its traceback is
  kept in `board.error` in the state directory.
- A question the agent only quotes no longer puts its card under NEEDS YOU: block quotes and code blocks in
  its final message are skipped, and so are words in quotation marks that the sentence goes on after.
- What an agent is told about the others says more: a prompt of at most three words ("yes, do it") no longer
  replaces an agent's task but is shown after it, and the beginning of each agent's last message is shown
  too. `agentsoneq claims` prints both. An agent used to see only another's last prompt, which could be
  a bare "try it" while that agent was changing a server.
- macOS: `[notify] badge = true` puts the number of agents under NEEDS YOU on a Dock icon of AgentsOneQ's
  own; a click on it brings the terminal that shows Herdr to the front. The terminal's own icon cannot carry
  the number: the Dock ignores a badge that another program writes. Off by default.
- c9watch is no longer used. An agent's state comes from Herdr, its screen and its processes; its last message
  from its own report (the agent hooks) or, before the first one, from its transcript; the time of its last
  activity from its transcript. Gone with it: the cost line and the cost on cards (`[cost]`), the message
  count, sessions outside Herdr as cards, the name of the tool a working agent is using, and the conversation
  view, which now shows the pane's recent output. The heartbeat takes 0.5 s instead of 3 s, and the commands
  agents run (`ask`, `eta`, `watch`, `queue`) answer at once. Remove `c9watch_bin` from your config if you set it.
- A question on the card can carry a default: `agentsoneq ask … --default "…" --after 2h`. With no answer
  when the time is up, the heartbeat tells the agent to go ahead with it (`[ask]` in the config). With the
  agent hooks, a prompt you type settles a question also while the agent is still working.
- Agents sharing files: an agent that reads a file another agent changed since it last saw it gets that
  change as a diff, with the other's task. Claude Code refuses an edit of a changed file by itself when the
  agent edits from a script, before the hooks see the edit; such an agent used to read the file again
  without learning what had changed. The agent that changed the file first is told once per run of edits,
  also when the change was made by a shell command.
- A finished background task or another agent's report no longer replaces an agent's task in what the other
  agents are told about it.
- An idle agent whose background job is still running says for how long, from ten minutes on
  (`background job running for 23 h 36 min`), so a job that hangs stands out from one that is simply long.
- The sidebar's agent row says who is working and, on a row of its own, on what: `$aoq_agent` is now the
  skill's agent by name (`Mary · analyst`), else the skill, else the kind of agent; the new `$aoq_task` is the
  name of the pane or tab. The long `name · skill` no longer has to fit one row.
- The two sidebar menus match: a project's icon and its name share the project's color in both. Spaces get
  `$aoq_space_<color>` (and `$aoq_dock_name` for the board's own workspace) to use instead of Herdr's
  `workspace`; `$aoq_agent_<color>` now starts with the project's icon.
- `agentsoneq hooks install --user` installs the hooks once for every project; `doctor` says where they are
  missing, a card says `no hooks: read from its screen`, and an agent started from the board in a folder without
  them gets them for that run.
- Claude Code agents report the end of their turn themselves (hook events `Stop` and `Notification`; run
  `agentsoneq hooks install` again to add them). The board then reads the agent's final message from that
  report instead of from its screen; without the hooks it reads the screen as before.
- The state directory is closed to other users of the machine (it holds prompts, messages and file copies).
- NEEDS YOU is also the inbox: an agent whose turn ended while you were elsewhere is shown there until you look at
  its pane, also when it left a job running in the background (it used to stay under WORKING unnoticed). Then
  the card moves to DONE or WORKING.
- A turn that ends with an offer, a choice or a proposal and no question mark ("If you want, I can …") also
  goes to NEEDS YOU (`[detect] offer_patterns`; no model involved, phrases only), until you have looked at
  its pane; then it is a finished agent under DONE with `offers: …` on its card.
- The third column is called DONE (was WAITING FOR INPUT): it holds the agents that finished their task. The
  sidebar status reads `done · 12 min ago`, and `new · done, not seen yet` for a result you have not looked at.
- `docs/agent-instructions.md`: a block to paste into your agents' instructions for better feedback on the board.
- A question at the end of a turn puts the card under NEEDS YOU also when the agent left a job running in the
  background; Claude Code's recap line below the message is no longer read as part of it.
- A tab Herdr only numbered gets the name of the skill its agent works under (`[agents] name_tabs`).
- Menu button `+ Open project` (key `O`): pick a configured project or any folder; it is opened as a Herdr workspace
  with the right name and place in the sidebar, optionally with a first agent.
- The restart mark now appears only when hooks, environment or MCP servers changed in a settings file, not on
  every write: Claude Code rewrites its user settings itself (model, effort, permissions) and applies those live.

First public version. (Developed under the working names herdr-kanban and herdr-commons.)

- **Board**: NEEDS YOU, WORKING, WAITING FOR INPUT, PROGRAMS; filter by group or project; answer a
  dialog, send or queue a prompt, start an agent, read the conversation, all from the board.
- **Project tree**: group, project, tab, agent, and each project's files with preview and git status.
- **Agents & skills**: the subagents and skills a project defines, explained in plain words, with
  buttons to open the file or have an agent change it.
- **Herdr sidebar and tab bar**: project icon and color, group, counters per state, the agent's name
  with the skill it runs under, its status and last message; a counter in the tab bar.
- **A workspace of its own** for the board (`agentsoneq dock`), first in the sidebar.
- **Colors follow Herdr's theme**, in the views and in the sidebar tokens.
- **Agents sharing files**: tasks are shared, an edit of a file another agent changed is fitted to the
  new version instead of being refused (Claude Code hooks).
- **Background-job marks**, a prompt queue, notifications, statistics.
- **Done, not seen yet**: an agent that finished while you were elsewhere stands out until you look at it.
- **`ask`**: an agent puts its question on its card. **`watch`**: an agent waits for a file, a process or a
  command without polling; the heartbeat prompts it when it happens.
- **Who started whom**: agents started by another agent say so on their card.
- **Estimates**: an agent can say when it expects to be done; its card and sidebar status count down.
- **`--demo`**: the views with a made-up team, no Herdr needed.

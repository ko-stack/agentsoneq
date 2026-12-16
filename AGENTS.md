# AgentsOneQ: instructions for coding agents

Several coding agents in one working copy, for [Herdr](https://herdr.dev): a board of who needs you,
shared tasks, edits that do not collide, and a project tree.
Read [ARCHITECTURE.md](ARCHITECTURE.md) before changing how data flows; this file is the short list
of what to run and what not to break.

## Run and check

```sh
python3 -W error -m unittest discover -s tests   # must pass; warnings are errors
bin/agentsoneq board --demo                    # the views with made-up agents, no Herdr needed
bin/agentsoneq overview                        # plain-text view of the real state (--json for raw data)
bin/agentsoneq doctor                          # are herdr, the config and the agent hooks found
python3 tools/screenshot.py                      # regenerate docs/screenshot-*.png after a visual change (needs tmux)
```

Python 3.11+, standard library only. Do not add dependencies. On macOS `python3` may be Apple's 3.9:
run the tests with a newer one by name (`python3.14 -W error -m unittest …`).

## The checkout is live

Herdr's tab bar and every agent's hooks run the code in this folder on each event, so a saved file is in use
at once. Change `hooks.py`, `coord.py`, `merge.py`, `tick.py`, `collect.py`, `cli.py`, `here.py` or `theme.py` in a
copy of the folder, run the tests there and check their exit code (not the tail of a pipe), then copy the files over.

Version control is jj, colocated with git: `jj status`, `jj describe -m "…"`, `jj new`.

## Where things go

- A new command: a `cmd_*` function and a parser entry in `cli.py`.
- Anything that starts another program (herdr, ps, git, the system's opener): `tools.py`, nowhere else
  (`tools.run`, `tools.open_detached`).
- A new fact about an agent: a field on `Card` in `collect.py`, filled in `collect()`; the views only draw it.
- A new config key: `DEFAULTS` in `config.py` (with its comment), validation in `load()`,
  `agentsoneq/config.example.toml`, and `docs/REFERENCE.md`.
- A new sidebar token: `sidebar.report()`, the token table in `docs/REFERENCE.md`, and `theme.TOKEN_ROLE` if it takes a color.
- State on disk: through `marks.read_json` / `marks.update_json` only (they lock).
- Herdr plugin actions, panes and link handlers (Ctrl-click on a link): `herdr-plugin.toml`.
- The window of its own: `macos/` (Swift, [SwiftTerm](https://github.com/migueldeicaza/SwiftTerm), built by
  `macos/build.sh`) on macOS, `desktop.py` (a desktop entry) on Linux; both installed by `agentsoneq app install`.
- The icon: `assets/icon.png` (the app, the desktop entry) and `icon()` in `badge.js` (the script application)
  draw the same picture: change both.

## Rules that are easy to break

1. **No color literals in the views.** Colors come from Herdr's theme through `theme.py`; the views
   use the numbered pairs (`STATE_PAIRS`, `project_pair()`).
2. **No pictographs or emoji in the interface.** Text and colored circled letters only; `put()`
   strips the rest. The only exceptions are the user's own icons from their config.
3. **The menu bar stays visible.** Row 0 is the menu in every view and every dialog.
4. **A Herdr metadata report carries at most 16 tokens**, and a token is cleared with `None`, not by
   omitting it (`sidebar.report`).
5. **A hook must never break the agent**: `hooks.py` exits 0 silently on any failure.
6. **Never show secrets**: `agentinfo.py` shows an MCP server's command or its URL without the query string, never env values or headers.
7. **Only touch your own lines in Herdr's config** (`theme.sync`: the `fg` of `$aoq_*` tokens and
   lines marked `# agentsoneq`; `theme.set_accent`: the marked `accent` line), validate the result as TOML,
   keep the backup, and write through `theme.replace_config` (a symlinked config stays a symlink).
8. **The heartbeat must stay fast**: `agentsoneq bar` runs every few seconds with a timeout; use `collect(light=True)` there.
   `agentsoneq here` runs every second: one Herdr snapshot, no `collect()`, and it starts through the short path in
   `__main__.py` that skips the command line's imports; keep `here.py`'s imports small.
9. **User-facing text, comments and docs are in English.** Keep `docs/REFERENCE.md`, `docs/GUIDE.md`, `config.example.toml`, the
   help text in `app.py` (`HELP`) and `CHANGELOG.md` in step with a change.

## Checking a visual change

The curses views have no automated tests. After changing one: run `board --demo`, try the keys and
the mouse, resize the pane, switch Herdr's theme (dark, light, `terminal`), then regenerate the
screenshots and look at them.

A skill with step-by-step recipes for the common changes is in
`.claude/skills/agentsoneq-dev/SKILL.md`.

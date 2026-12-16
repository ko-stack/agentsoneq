---
name: agentsoneq-dev
description: Changes AgentsOneQ itself, the Herdr add-on with the agent board and the coordination between agents that share a working copy. Use when the user wants to add or change something in this program, such as a board column, a card detail, a sidebar token, a config option, a key, a view, support for another agent, or a Herdr theme.
---

# Changing AgentsOneQ

Read `AGENTS.md` (rules, commands) and `ARCHITECTURE.md` (how the parts fit) in the repository root
first. Then find the recipe below that is closest to the request. Finish every change with
[Before you are done](#before-you-are-done).

Ask the user before you start when the request changes what a column means, removes something, or
touches Herdr's own config file: those are their decisions.

## Recipes

### Show a new detail on a card
1. Add a field to `Card` in `collect.py` and fill it in `collect()`.
2. Draw it in `board.py` (`Board.draw`, the `meta` list) and, if useful, in `tree.py` (`add_card`, `detail`).
3. If a change of it should repaint at once, add it to `signature()` in `app.py`.
4. Add a made-up example to `demo.py` so it shows in `--demo` and in the screenshots.

### Change when a card lands in a column
The rules are `classify()` and the screen checks in `collect()` in `collect.py`; the patterns are in
`[detect]` (`config.py`). Add a test in `tests/test_core.py` (class `Classify`) for the new case and
update "How the columns are decided" in `docs/REFERENCE.md`. A fifth column needs `COLUMNS` in both
`collect.py` and `board.py`, a color role in `app.STATE_PAIRS`, the counters in `State.counts`, and
the sidebar tokens.

### Add a sidebar token
1. Fill it in `sidebar.report()`: pane tokens go to agent rows, workspace tokens to space rows.
2. Count the tokens of that report: more than 16 and Herdr rejects it (the chunking at the end handles it, keep it).
3. If it should take a theme color, add it to `theme.TOKEN_ROLE`.
4. Document it in the token table of `docs/REFERENCE.md`.

### Add a config option
`DEFAULTS` in `config.py` (with a comment that says what it does), validation in `load()` if it has
allowed values, a commented line in `agentsoneq/config.example.toml`, a mention in `docs/REFERENCE.md`.

### Add a key or a button
A key that acts on an agent card belongs in `App.card_key` (`app.py`), so it works in the board and
the tree. A view's own keys are in its `key()`. Clickable things record their screen rectangle while
drawing (see `Board.buttons`, `Tree.actions`) and are matched in `key()` on a mouse event. Add the key
to `HELP` in `app.py` and to "Keys" in `docs/REFERENCE.md`; put the most useful ones in the view's footer line.

### Add a view to the menu
Add it to `MENU` and to `self.views` in `app.py`. A text-only view is a `Page`. A view needs
`draw(scr)` and `key(scr, c, mouse) -> bool` and must not draw on the menu row (it gets a sub-window).

### Change the window of its own or the icon
The macOS app is `macos/Sources/main.swift`; it reads `app.json`, which `badge.update()` writes on every heartbeat,
so a new value for the app goes into `badge.native_state()` (and a test in `OwnWindow`/`Badge`). Build and install it
with `sh macos/build.sh` and open it from `~/Applications`; quit it with Cmd-Q, the agents run on. The Linux side is
`desktop.py` (`TERMINALS`: a terminal that can give its window a class). The icon is drawn twice, `assets/icon.png`
and `icon()` in `badge.js`: keep them the same picture.

### Support a Herdr theme that is missing
Copy the palette from Herdr's `src/app/state.rs` into `theme._BUILTIN` (same token order as
`theme.TOKENS`), add aliases if Herdr has them, and run `python3 tools/screenshot.py <name>` to look at it.

### Support another agent than Claude Code
Herdr already reports the agent's state. What is Claude Code specific: the `[detect]` patterns
(dialogs, background jobs), `agentinfo.py` (which files hold hooks, MCP servers, skills) and `hooks.py`.
Start with the detection patterns, which are config; keep the other agent's file formats in their own
functions next to the Claude Code ones instead of adding conditions inside them.

## Before you are done

1. `python3 -W error -m unittest discover -s tests` passes (Python 3.11 or newer); you added a test for new logic.
2. `bin/agentsoneq board --demo`: you looked at the change, in a dark and a light Herdr theme if it has color.
3. No color literal and no pictograph went into a view.
4. `docs/REFERENCE.md`, `docs/GUIDE.md` (if a user would do something differently), `config.example.toml`, `HELP` and `CHANGELOG.md` say what the program now does.
5. If the look changed: `python3 tools/screenshot.py` and look at the pictures. If you changed `macos/`: `sh macos/build.sh`
   builds without errors, and you opened the app.
6. Tell the user what you ran and what you could not check (for example the real mouse in Herdr).

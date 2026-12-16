"""Colors come from Herdr's theme, so the board and the sidebar tokens change with it.

Herdr keeps its theme in its own config.toml: `[theme] name` picks a built-in palette and
`[theme.custom]` overrides single colors. Herdr has no API for the resolved palette and a sidebar
token takes only a fixed `fg = "#rrggbb"`, so this module
  1. resolves the palette the same way Herdr does (built-in table below + overrides),
  2. maps agentsoneq's project colors and states onto it (`roles`), adding the few colors a
     Herdr palette does not have (pink, brown) as blends of its own colors,
  3. gives the curses views their color numbers (`curses_color`), and
  4. rewrites the `fg` of the `$aoq_*` tokens in Herdr's config when the theme changes (`sync`).

The built-in palettes are copied from Herdr's src/app/state.rs (0.9.x, Apache-2.0; see NOTICE). A theme this table does not
know falls back to Herdr's default, catppuccin.
"""
from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

TOKENS = ("panel_bg", "accent", "overlay0", "overlay1", "text", "subtext0", "mauve", "green", "yellow", "red", "blue", "teal", "peach")
# name: one value per entry of TOKENS. "#rrggbb", or a terminal color name in the "terminal" theme.
_BUILTIN = {
    "catppuccin": ("#181825", "#89b4fa", "#6c7086", "#7f849c", "#cdd6f4", "#a6adc8", "#cba6f7", "#a6e3a1", "#f9e2af", "#f38ba8", "#89b4fa", "#94e2d5", "#fab387"),
    "catppuccin-latte": ("#eff1f5", "#1e66f5", "#9ca0b0", "#8c8fa1", "#4c4f69", "#6c6f85", "#8839ef", "#40a02b", "#df8e1d", "#d20f39", "#1e66f5", "#179299", "#fe640b"),
    "terminal": ("reset", "blue", "gray", "white", "reset", "gray", "gray", "green", "yellow", "lightred", "blue", "cyan", "yellow"),
    "tokyo-night": ("#1a1b26", "#7aa2f7", "#565f89", "#697196", "#c0caf5", "#a9b1d6", "#bb9af7", "#9ece6a", "#e0af68", "#f7768e", "#7aa2f7", "#7dcfff", "#ff9e64"),
    "tokyo-night-day": ("#e1e2e7", "#2e7de9", "#8990b3", "#68709a", "#3760bf", "#6172b0", "#7847bd", "#587539", "#8c6c3e", "#f52a65", "#2e7de9", "#118c74", "#b15c00"),
    "dracula": ("#282a36", "#bd93f9", "#6272a4", "#828cb4", "#f8f8f2", "#d2d2dc", "#ff79c6", "#50fa7b", "#f1fa8c", "#ff5555", "#8be9fd", "#8be9fd", "#ffb86c"),
    "nord": ("#2e3440", "#88c0d0", "#4c566a", "#646e82", "#eceff4", "#d8dee9", "#b48ead", "#a3be8c", "#ebcb8b", "#bf616a", "#81a1c1", "#8fbcbb", "#d08770"),
    "gruvbox": ("#282828", "#d79921", "#928374", "#a89984", "#ebdbb2", "#d5c4a1", "#d3869b", "#b8bb26", "#fabd2f", "#fb4934", "#83a598", "#8ec07c", "#fe8019"),
    "gruvbox-light": ("#fbf1c7", "#076678", "#928374", "#7c6f64", "#3c3836", "#504945", "#8f3f71", "#79740e", "#b57614", "#9d0006", "#076678", "#427b58", "#af3a03"),
    "one-dark": ("#282c34", "#61afef", "#5c6370", "#737a87", "#abb2bf", "#969ca8", "#c678dd", "#98c379", "#e5c07b", "#e06c75", "#61afef", "#56b6c2", "#d19a66"),
    "one-light": ("#fafafa", "#4078f2", "#a0a1a7", "#686b77", "#383a42", "#686b77", "#a626a4", "#50a14f", "#c18401", "#e45649", "#4078f2", "#0184bc", "#986801"),
    "solarized": ("#002b36", "#268bd2", "#586e75", "#657b83", "#93a1a1", "#839496", "#d33682", "#859900", "#b58900", "#dc322f", "#268bd2", "#2aa198", "#cb4b16"),
    "solarized-light": ("#fdf6e3", "#268bd2", "#93a1a1", "#586e75", "#657b83", "#839496", "#d33682", "#859900", "#b58900", "#dc322f", "#268bd2", "#2aa198", "#cb4b16"),
    "kanagawa": ("#1f1f28", "#7e9cd8", "#727169", "#87867d", "#dcd7ba", "#c8c3aa", "#957fb8", "#76946a", "#c0a36e", "#c34043", "#7e9cd8", "#7fb4ca", "#ffa066"),
    "kanagawa-lotus": ("#f2ecbc", "#4d699b", "#a09cac", "#8a8980", "#545464", "#43436c", "#624c83", "#6f894e", "#77713f", "#c84053", "#4d699b", "#4e8ca2", "#cc6d00"),
    "rose-pine": ("#191724", "#c4a7e7", "#6e6a86", "#908caa", "#e0def4", "#c8c5dc", "#c4a7e7", "#31748f", "#f6c177", "#eb6f92", "#31748f", "#9ccfd8", "#ea9a97"),
    "rose-pine-dawn": ("#faf4ed", "#907aa9", "#9893a5", "#797593", "#464261", "#797593", "#907aa9", "#286983", "#ea9d34", "#b4637a", "#286983", "#56949f", "#d7827e"),
    "vesper": ("#1a1a1a", "#ffc799", "#5c5c5c", "#7e7e7e", "#ffffff", "#a0a0a0", "#ffd1a8", "#99ffe4", "#ffc799", "#ff8080", "#b0b0b0", "#66ddcc", "#ffc799"),
}
PALETTES = {name: dict(zip(TOKENS, values)) for name, values in _BUILTIN.items()}
DEFAULT = "catppuccin"
ALIASES = {"catppuccin-mocha": "catppuccin", "latte": "catppuccin-latte", "light": "catppuccin-latte",
           "tokyonight": "tokyo-night", "tokyo-day": "tokyo-night-day", "tokyonight-day": "tokyo-night-day",
           "gruvbox-dark": "gruvbox", "onedark": "one-dark", "onelight": "one-light", "solarized-dark": "solarized",
           "lotus": "kanagawa-lotus", "rosepine": "rose-pine", "rosepine-dawn": "rose-pine-dawn", "dawn": "rose-pine-dawn"}

# Terminal color names Herdr accepts, as the 16-color numbers curses uses.
ANSI = {"black": 0, "red": 1, "green": 2, "yellow": 3, "blue": 4, "magenta": 5, "purple": 5, "cyan": 6, "gray": 7, "grey": 7,
        "darkgray": 8, "darkgrey": 8, "lightred": 9, "lightgreen": 10, "lightyellow": 11, "lightblue": 12,
        "lightmagenta": 13, "lightcyan": 14, "white": 15}
ANSI_RGB = ((0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0), (0, 0, 238), (205, 0, 205), (0, 205, 205), (229, 229, 229))

# Sidebar tokens need a hex value. Used when the theme has none to give (the "terminal" theme names
# terminal colors): mid-tones that read on light and dark backgrounds alike.
NEUTRAL = {"blue": "#1f74ed", "green": "#198b35", "red": "#e72a3a", "yellow": "#9f7004", "purple": "#9c53e6",
           "teal": "#0b8682", "pink": "#dd209e", "brown": "#ab6839", "gray": "#73778d", "orange": "#ca5405",
           "muted": "#73778d", "accent": "#1f74ed"}

# Lines in Herdr's [theme.custom] that agentsoneq manages when the user marks them with a
# "# agentsoneq" comment. key: the role whose color the line gets. See sync().
#   overlay1    the tab bar's text (the counter), dim in most themes -> the theme's secondary text
#   sidebar_bg  Herdr leaves the sidebar on the terminal's own background -> the theme's panel background,
#               so the theme's colors are read on the background they were made for
#   active_row_bg  the block behind the focused workspace and agent -> no block: the same background as the rest
MANAGED = {"overlay1": "bar", "sidebar_bg": "bg", "active_row_bg": "bg"}
MARK = "# agentsoneq"
MANAGED_LINE = re.compile(r'^([ \t]*(' + "|".join(MANAGED) + r')[ \t]*=[ \t]*")([^"]*)("[ \t]*' + MARK + r".*)$", re.M)
# { token = "$aoq_n_working", fg = "#198b35" ...   and   { starts_with = "working", fg = "#198b35" }
TOKEN_FG = re.compile(r'("\$aoq_(\w+)"\s*,\s*fg\s*=\s*")#[0-9a-fA-F]{3,6}(")')
RULE_FG = re.compile(r'((?:starts_with|equals|contains)\s*=\s*"(\w+)[^"]*"\s*,\s*fg\s*=\s*")#[0-9a-fA-F]{3,6}(")')
# What each $aoq_status text and each fixed token means; the role's color is what it gets.
STATUS_ROLE = {"needs": "red", "decision": "red", "asked": "red", "working": "green", "background": "green", "done": "yellow",
               "new": "blue", "waiting": "yellow"}  # waiting: the word used for "done" before 0.1.0
TOKEN_ROLE = {"n_attention": "red", "n_working": "green", "n_idle": "yellow", "dock": "orange", "rule": "muted"}


def herdr_config_path(cfg: dict | None = None) -> Path:
    """Herdr's config.toml: [theme] herdr_config in our config, else the usual place."""
    own = ((cfg or {}).get("theme") or {}).get("herdr_config")
    if own:
        return Path(own).expanduser()
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "herdr" / "config.toml"


def normalize(value) -> str | None:
    """A color as Herdr's config writes it -> "#rrggbb", a terminal color name, or None (terminal default)."""
    s = str(value).strip().lower()
    if s in ("reset", "default", "none", "transparent", ""):
        return None
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return "#" + "".join(ch * 2 for ch in s[1:])
    m = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", s)
    if m:
        return "#%02x%02x%02x" % tuple(min(int(n), 255) for n in m.groups())
    return s if s in ANSI else "cyan"  # Herdr itself falls back to cyan for a name it does not know


def is_hex(value) -> bool:
    return isinstance(value, str) and value.startswith("#")


def rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def mix(a: str, b: str, share: float = 0.5) -> str:
    """Blend of two hex colors; share is how much of b."""
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * share) for x, y in zip(rgb(a), rgb(b)))


def palette(text: str, appearance: str = "dark") -> tuple[str, dict]:
    """(theme name, colors by Herdr token) for the contents of Herdr's config.toml.

    appearance matters only with `auto_switch = true`, where Herdr picks dark_name or light_name by
    the look of the terminal it runs in; that cannot be seen from here.
    """
    try:
        theme = tomllib.loads(text).get("theme") or {}
    except tomllib.TOMLDecodeError:
        theme = {}
    light = appearance == "light"
    if theme.get("auto_switch"):
        name = theme.get("light_name") or "catppuccin-latte" if light else theme.get("dark_name") or DEFAULT
    else:
        name = theme.get("name") or DEFAULT
    name = str(name).lower().replace(" ", "-").replace("_", "-")
    name = ALIASES.get(name, name)
    if name not in PALETTES:
        name = DEFAULT
    colors = {k: normalize(v) for k, v in PALETTES[name].items()}
    custom = theme.get("custom") or {}
    layers = [custom] + ([custom.get("light" if light else "dark") or {}] if theme.get("auto_switch") else [])
    ours = {m.group(2) for m in MANAGED_LINE.finditer(text)}  # our own tweaks, not the user's theme
    for layer in layers:
        for k, v in layer.items():
            if k in colors and isinstance(v, str) and not (k in ours and layer is custom):
                colors[k] = normalize(v)
    return name, colors


def roles(colors: dict) -> dict:
    """agentsoneq's color names -> the theme's color. A value is "#rrggbb", a terminal color name or None."""
    out = {"blue": colors["blue"], "green": colors["green"], "red": colors["red"], "yellow": colors["yellow"],
           "purple": colors["mauve"], "teal": colors["teal"], "orange": colors["peach"], "gray": colors["overlay1"],
           "white": None, "plain": None,  # the theme's own text color
           "muted": colors["overlay0"], "accent": colors["accent"], "bar": colors["subtext0"],
           "bg": colors["panel_bg"], "text": colors["text"]}  # None: the terminal's own
    # Herdr palettes have no pink and no brown: blend them from the theme, so they sit in its tone.
    hexes = all(is_hex(colors[k]) for k in ("red", "mauve", "peach", "overlay0"))
    out["pink"] = mix(colors["red"], colors["mauve"]) if hexes else "lightmagenta"
    out["brown"] = mix(colors["peach"], colors["overlay0"], 0.45) if hexes else "yellow"
    return out


def load(cfg: dict | None = None) -> tuple[str, dict]:
    """(theme name, roles) of the Herdr theme in use; Herdr's default when its config cannot be read."""
    try:
        text = herdr_config_path(cfg).read_text(encoding="utf-8")
    except OSError:
        text = ""
    name, colors = palette(text, ((cfg or {}).get("theme") or {}).get("appearance", "dark"))
    return name, roles(colors)


def stamp(cfg: dict | None = None) -> float:
    """Changes when Herdr's config changes; the views check it to notice a new theme."""
    try:
        return herdr_config_path(cfg).stat().st_mtime
    except OSError:
        return 0.0


def xterm256(hex_color: str) -> int:
    """Nearest color of the 256-color palette (the 6x6x6 cube and the gray ramp)."""
    r, g, b = rgb(hex_color)
    steps = (0, 95, 135, 175, 215, 255)
    near = lambda v: min(range(6), key=lambda i: abs(steps[i] - v))  # noqa: E731
    ri, gi, bi = near(r), near(g), near(b)
    cube = (16 + 36 * ri + 6 * gi + bi, (steps[ri], steps[gi], steps[bi]))
    level = min(range(24), key=lambda i: abs(8 + 10 * i - (r + g + b) / 3))
    gray = (232 + level, (8 + 10 * level,) * 3)
    dist = lambda c: sum((x - y) ** 2 for x, y in zip(c[1], (r, g, b)))  # noqa: E731
    return min(cube, gray, key=dist)[0]


def curses_color(value, ncolors: int) -> int:
    """Color number for curses.init_pair; -1 is the terminal's own text color."""
    if value is None:
        return -1
    if is_hex(value):
        if ncolors >= 256:
            return xterm256(value)
        target = rgb(value)
        return min(range(1, 8), key=lambda i: sum((x - y) ** 2 for x, y in zip(ANSI_RGB[i], target)))
    n = ANSI.get(value, -1)
    return n if n < ncolors else n - 8


def sidebar_hex(role: str, value) -> str | None:
    """What a sidebar token's fg gets for a role: the theme's color, or a neutral one when it has no hex."""
    return value if is_hex(value) else NEUTRAL.get(role)


def restyle(text: str, by_role: dict) -> str:
    """Herdr's config text with the fg of every $aoq_* token (and status rule) set from the theme.

    Only values that are already there are replaced: which tokens are shown, and where, stays the user's.
    """
    def recolor(m: re.Match, role: str | None) -> str:
        new = sidebar_hex(role, by_role.get(role)) if role else None
        return m.group(1) + new + m.group(3) if new else m.group(0)

    def token(m: re.Match) -> str:
        name = m.group(2)  # n_working, dock, mark_blue, space_blue, agent_blue ...
        return recolor(m, TOKEN_ROLE.get(name) or (name.split("_", 1)[1] if name.startswith(("mark_", "space_", "agent_")) else None))

    def rule(m: re.Match) -> str:
        return recolor(m, STATUS_ROLE.get(m.group(2).lower()))

    lines = []
    for line in text.split("\n"):
        if "$aoq_" in line:
            line = TOKEN_FG.sub(token, line)
            if "$aoq_status" in line:
                line = RULE_FG.sub(rule, line)
        lines.append(line)
    text = "\n".join(lines)
    # the marked [theme.custom] lines follow the theme too; "reset" is Herdr's word for the terminal's own color
    return MANAGED_LINE.sub(lambda m: m.group(1) + (by_role.get(MANAGED[m.group(2)]) or "reset") + m.group(4), text)


# [theme.custom] accent is the active tab's background and the focused pane's border. With [theme] tab_accent it
# takes the color of the focused project; the comment keeps the user's own accent for everything else.
ACCENT_MARK = "# agentsoneq: follows the focused project, else "
ACCENT_LINE = re.compile(r'^([ \t]*accent[ \t]*=[ \t]*")([^"]*)("[ \t]*' + re.escape(ACCENT_MARK) + r'(\S+).*)$', re.M)
PLAIN_ACCENT = re.compile(r'^([ \t]*accent[ \t]*=[ \t]*")([^"]*)(".*)$', re.M)
CUSTOM_HEAD = re.compile(r'^\[theme\.custom\][ \t]*$', re.M)


def replace_config(path: Path, text: str, suffix: str) -> None:
    """Write Herdr's config atomically. A symlinked config (dotfiles) stays a symlink: the file it points at is
    replaced. The file keeps its permissions."""
    path = path.resolve()
    tmp = path.with_name(path.name + suffix)
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, path.stat().st_mode & 0o7777)
    except OSError:
        pass
    os.replace(tmp, path)


def accent_text(text: str, color: str | None) -> str:
    """Herdr's config text with [theme.custom] accent set to color; None: back to the user's own accent."""
    m = ACCENT_LINE.search(text)
    if m:
        return text[:m.start(2)] + (color or m.group(4)) + text[m.end(2):]
    if color is None:
        return text  # never touched: nothing to put back
    head = CUSTOM_HEAD.search(text)
    if not head:
        base = palette(text)[1]["accent"]
        return text.rstrip("\n") + f'\n\n[theme.custom]\naccent = "{color}"  {ACCENT_MARK}{base}\n'
    nxt = re.search(r'^\[', text[head.end():], re.M)
    end = head.end() + nxt.start() if nxt else len(text)
    body = text[head.end():end]
    pm = PLAIN_ACCENT.search(body)
    if pm:
        body = body[:pm.start()] + f'{pm.group(1)}{color}"  {ACCENT_MARK}{pm.group(2)}' + body[pm.end():]
    else:
        body = f'\naccent = "{color}"  {ACCENT_MARK}{palette(text)[1]["accent"]}' + body
    return text[:head.end()] + body + text[end:]


def project_accent(cfg: dict | None, label: str | None) -> str | None:
    """The color the active tab gets for a project: the one its name has in the sidebar; None for none."""
    from . import config as cfgmod
    if not label:
        return None
    color = cfgmod.project_settings(cfg or {}, label).get("color", "")
    return sidebar_hex(color, load(cfg)[1].get(color)) if color else None


def set_accent(cfg: dict | None, color: str | None) -> bool:
    """Write the accent into Herdr's config. True when the file changed (Herdr then has to reload it)."""
    path = herdr_config_path(cfg)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    new = accent_text(text, color)
    if new == text:
        return False
    try:
        tomllib.loads(new)  # never leave Herdr with a config it cannot read
    except tomllib.TOMLDecodeError:
        return False
    replace_config(path, new, ".agentsoneq-accent.tmp")
    return True


def sync(cfg: dict | None = None) -> bool:
    """Bring the $aoq_* colors in Herdr's config in line with its theme. True when the file was changed."""
    path = herdr_config_path(cfg)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    _, colors = palette(text, ((cfg or {}).get("theme") or {}).get("appearance", "dark"))
    new = restyle(text, roles(colors))
    if new == text:
        return False
    try:
        tomllib.loads(new)  # never leave Herdr with a config it cannot read
    except tomllib.TOMLDecodeError:
        return False
    backup = path.with_name(path.name + ".before-agentsoneq")
    if not backup.exists():
        backup.write_text(text, encoding="utf-8")
    replace_config(path, new, ".agentsoneq.tmp")
    return True

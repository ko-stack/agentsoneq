"""Small text helpers shared by the views, the sidebar and the command line."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone


def age(iso: str | None) -> str:
    """ISO timestamp -> '3 min', '2 h 10 min', '1 d 4 h' (time since then)."""
    try:
        t = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", iso).replace("Z", "+00:00"))
        m = max(int((datetime.now(timezone.utc) - t).total_seconds() // 60), 0)
    except (AttributeError, TypeError, ValueError):
        return ""
    if m < 60:
        return f"{m} min"
    if m < 1440:
        return f"{m // 60} h {m % 60:02d} min"
    return f"{m // 1440} d {m % 1440 // 60} h"


def parse_eta(text: str, now: float) -> float | None:
    """When an estimate such as "40m", "2h", "1h30m", "90" (minutes) or "18:30" (clock time) is due, as epoch
    seconds. None when it cannot be read."""
    s = text.strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        t = time.localtime(now)
        due = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, int(m.group(1)), int(m.group(2)), 0, 0, 0, -1))
        return due if due > now else due + 86400  # a time already past means tomorrow
    m = re.fullmatch(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)(?:m|min)?)?", s)
    if not s or not m or not any(m.groups()):
        return None
    d, h, mi = (int(x or 0) for x in m.groups())
    return now + d * 86400 + h * 3600 + mi * 60


def span(seconds: float) -> str:
    """A length of time in words: '25 min', '2 h 10 min', '1 d 4 h'."""
    m = int(abs(seconds) // 60)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d} min" if m < 1440 else f"{m // 1440} d {m % 1440 // 60} h"


def time_left(due: float, now: float) -> str:
    """'~25 min left', '~2 h 10 min left', or 'overdue 5 min' for an estimate that has passed."""
    return f"~{span(due - now)} left" if due >= now else f"overdue {span(due - now)}"


def one_line(s: str | None) -> str:
    """Text with every run of whitespace (newlines too) collapsed to one space; '' for None."""
    return " ".join((s or "").split())


# The board and the tree are plain text: status pictographs become characters, any other is dropped.
# (Circled letters such as 🅒, the project icons, are below the stripped ranges and stay.)
_SIGNS = str.maketrans({"🔴": "!", "🟢": "▶", "🟡": "◦", "⚠": "!", "🔒": "locks", "⏭": "»", "📁": "▸", "⚙": "*",
                        "⏱": "", "⏳": "", "❓": ""})
_PICTURES = re.compile("[\U0001F300-\U0001FAFF\u2600-\u26FF\u23E9-\u23FF\u2B00-\u2BFF\uFE0F\u200D]")


def plain(text: str) -> str:
    """Text without pictographs: the status signs become plain characters, any other is dropped."""
    return _PICTURES.sub("", text.translate(_SIGNS))


def counts_text(counts: dict[str, int], zeros: bool = False) -> str:
    """Counts per agent column as one string of icon and number pairs; zero counts are left out unless zeros is set."""
    icons = {"attention": "🔴", "working": "🟢", "idle": "🟡"}
    return " ".join(f"{icons[k]}{n}" for k, n in counts.items() if n or zeros)

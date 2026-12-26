"""JSON and aligned table formatting for tokburn."""

import json
import sys
from datetime import datetime, tzinfo


def emit(data: object) -> None:
    """Print one JSON object on a single line."""
    print(json.dumps(data, ensure_ascii=False))


def fmt_int(n: int, *, human: bool = False) -> str:
    """Format an integer as comma-separated exact digits or compact SI units."""
    if not human:
        return f"{n:,}"
    return fmt_compact(n)


def fmt_compact(n: float) -> str:
    """Compact volume representation (e.g. 3.16B, 102.1M, 20.9k, 938)."""
    abs_n = abs(n)
    if abs_n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if abs_n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs_n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return f"{round(n)}"


def fmt_pct(ratio: float | None) -> str:
    if ratio is None:
        return "-"
    return f"{100.0 * ratio:.1f}%"


def fmt_delta(current: int, previous: int | None) -> str:
    """Format period-over-period percentage delta (e.g. +18.4%, -12.0%, or -)."""
    if previous is None or previous <= 0:
        return "-"
    pct = 100.0 * (current - previous) / previous
    return f"{pct:+.1f}%"


def fmt_ts(dt: datetime | None, tz: tzinfo) -> str:
    if dt is None:
        return "-"
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def fmt_date(dt: datetime | None, tz: tzinfo) -> str:
    if dt is None:
        return "-"
    return dt.astimezone(tz).strftime("%Y-%m-%d")


def _rule_char() -> str:
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    return "─" if "utf" in encoding else "-"


def render_table(headers, rows, right_align, *, separators=None):
    """Render an aligned plain-text table with optional horizontal separators before row indices."""
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))

    def fmt_row(cells: list[str]) -> str:
        parts = [
            f"{cell:>{widths[i]}}" if i in right_align else f"{cell:<{widths[i]}}"
            for i, cell in enumerate(cells)
        ]
        return "  ".join(parts).rstrip()

    rule = _rule_char() * (sum(widths) + 2 * (len(widths) - 1))
    lines = [fmt_row(headers), rule]
    seps = separators or set()
    for idx, row in enumerate(rows):
        if idx in seps:
            lines.append(rule)
        lines.append(fmt_row(row))
    return "\n".join(lines)

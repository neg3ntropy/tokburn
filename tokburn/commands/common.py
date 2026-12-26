"""Shared loading, filtering, and warning output for tokburn commands."""

import os
import sys
from pathlib import Path

from ..adapters import collect_all
from ..aggregate import build_window, filter_records

FILTER_OPTS = frozenset(
    {
        "--today",
        "--this-week",
        "--last-week",
        "--last",
        "--month",
        "--this-month",
        "--last-month",
        "--since",
        "--until",
        "--all",
        "--utc",
        "--harness",
        "--model",
        "--workspace",
        "--cloud",
        "--local",
        "--human",
        "--json",
        "--warnings",
    }
)


def resolve_home() -> Path:
    override = os.environ.get("TOKBURN_HOME", "").strip()
    return Path(override) if override else Path.home()


def load_filtered(opts, *, default="this-week"):
    """Collect all harness records, apply filters, and emit warnings when requested.

    `default` is the window used when no time flag is given (see build_window).
    """
    window = build_window(
        today=opts.today,
        this_week=opts.this_week,
        last_week=opts.last_week,
        last=opts.last,
        month=opts.month,
        this_month=opts.this_month,
        last_month=opts.last_month,
        since=opts.since,
        until=opts.until,
        all_time=opts.all_time,
        utc=opts.utc,
        default=default,
    )
    home = resolve_home()
    data = collect_all(home)
    records = filter_records(
        data.records,
        window=window,
        harnesses=opts.harnesses,
        model=opts.model,
        workspace=opts.workspace,
        sessions_meta=data.sessions,
        home=home,
        cloud_only=opts.cloud,
        local_only=opts.local,
    )
    warnings = [w for st in data.statuses for w in st.warnings]
    if opts.warnings and warnings and not opts.json:
        for warn in warnings:
            print(f"warning: {warn}", file=sys.stderr)
    return data, records, window, warnings

"""sessions: top user-facing sessions ranked by token usage (subagents rolled up)."""

from ..aggregate import summarize_sessions
from ..output import emit, fmt_compact, fmt_date, fmt_int, fmt_pct, render_table
from ..store import short_title
from .common import FILTER_OPTS, load_filtered

OPTS = FILTER_OPTS | {"--top", "--sort"}


def _session_label(row: dict) -> str:
    proj = row["project"]
    title = row["title"]
    if proj and title:
        return short_title(f"{proj} · {title}", limit=44)
    if title:
        return short_title(title, limit=44)
    if proj:
        return short_title(f"{proj} · {row['session_id'][:8]}", limit=44)
    return row["session_id"][:12]


def run(opts) -> int:
    data, records, window, warnings = load_filtered(opts)
    rows, grand, total_sessions = summarize_sessions(
        records,
        data.sessions,
        sort_by=opts.sort,
        top=opts.top,
    )

    if opts.json:
        emit(
            {
                "window": window.label,
                "sort": opts.sort,
                "top": opts.top,
                "total_sessions": total_sessions,
                "grand_total": grand.to_dict(),
                "sessions": [
                    {
                        "rank": i,
                        "harness": r["harness"],
                        "session_id": r["session_id"],
                        "project": r["project"],
                        "title": r["title"],
                        "cwd": r["cwd"],
                        "model": r["model"],
                        "subagent_count": r["subagent_count"],
                        **r["totals"].to_dict(),
                    }
                    for i, r in enumerate(rows, 1)
                ],
                "warnings": warnings,
            }
        )
        return 0

    if not rows:
        print(f"No sessions found (window: {window.label}).")
        return 0

    human = opts.human
    headers = [
        "#",
        "Date",
        "Harness",
        "Session",
        "Model",
        "Calls",
        "Ctx/call",
        "Fresh In",
        "Cache Read",
        "Cache Write",
        "Output",
        "Cache%",
        "Total",
    ]
    table_rows: list[list[str]] = []
    for rank, r in enumerate(rows, 1):
        tot = r["totals"]
        calls_s = fmt_compact(tot.calls)
        if r["subagent_count"] > 0:
            calls_s = f"{calls_s} (+{r['subagent_count']}s)"
        table_rows.append(
            [
                str(rank),
                fmt_date(tot.last_ts or tot.first_ts, window.tz),
                r["harness"],
                _session_label(r),
                r["model"],
                calls_s,
                fmt_compact(tot.ctx_per_call),
                fmt_int(tot.input_fresh, human=human),
                fmt_int(tot.cache_read, human=human),
                fmt_int(tot.cache_write, human=human),
                fmt_int(tot.output, human=human),
                fmt_pct(tot.cache_hit_rate),
                fmt_int(tot.total, human=human),
            ]
        )

    print(render_table(headers, table_rows, right_align={0, 5, 6, 7, 8, 9, 10, 11, 12}))
    print(
        f"Showing top {len(rows)} of {total_sessions:,} sessions "
        f"(sort: {opts.sort}, window: {window.label})."
    )
    return 0

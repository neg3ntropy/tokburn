"""workspaces: billing-bucket and volume breakdown grouped by normalized workspace."""

from ..aggregate import summarize_by_workspace
from ..output import emit, fmt_compact, fmt_int, fmt_pct, render_table
from .common import FILTER_OPTS, load_filtered, resolve_home

OPTS = FILTER_OPTS | {"--top", "--sort"}


def _harnesses_str(names: list[str], *, limit: int = 3) -> str:
    if len(names) <= limit:
        return ", ".join(names)
    return ", ".join(names[:limit]) + f", +{len(names) - limit} more"


def run(opts) -> int:
    data, records, window, warnings = load_filtered(opts)
    rows, other, grand, total_ws = summarize_by_workspace(
        records,
        data.sessions,
        sort_by=opts.sort,
        top=opts.top_explicit,
        home=resolve_home(),
    )

    if opts.json:
        emit(
            {
                "window": window.label,
                "sort": opts.sort,
                "total_workspaces": total_ws,
                "grand_total": grand.to_dict(),
                "workspaces": [
                    {
                        "workspace": r["workspace"],
                        "harnesses": r["harnesses"],
                        **r["totals"].to_dict(),
                    }
                    for r in rows
                ],
                "other": (
                    {
                        "count": other["count"],
                        "harnesses": other["harnesses"],
                        **other["totals"].to_dict(),
                    }
                    if other
                    else None
                ),
                "warnings": warnings,
            }
        )
        return 0

    if not rows:
        print(f"No workspace usage found (window: {window.label}).")
        return 0

    human = opts.human
    headers = [
        "Workspace",
        "Harnesses",
        "Sessions",
        "Calls",
        "Fresh In",
        "Cache Read",
        "Cache Write",
        "Output",
        "Think",
        "Total",
        "Cache%",
        "Share%",
    ]
    table_rows: list[list[str]] = []
    display_rows = [*rows, other] if other else rows
    for r in display_rows:
        tot = r["totals"]
        share = (tot.total / grand.total) if grand.total > 0 else None
        table_rows.append(
            [
                r["workspace"],
                _harnesses_str(r["harnesses"]),
                f"{len(tot.sessions):,}",
                fmt_compact(tot.calls),
                fmt_int(tot.input_fresh, human=human),
                fmt_int(tot.cache_read, human=human),
                fmt_int(tot.cache_write, human=human),
                fmt_int(tot.output, human=human),
                fmt_int(tot.reasoning, human=human),
                fmt_int(tot.total, human=human),
                fmt_pct(tot.cache_hit_rate),
                fmt_pct(share),
            ]
        )

    table_rows.append(
        [
            "GRAND TOTAL",
            "",
            f"{len(grand.sessions):,}",
            fmt_compact(grand.calls),
            fmt_int(grand.input_fresh, human=human),
            fmt_int(grand.cache_read, human=human),
            fmt_int(grand.cache_write, human=human),
            fmt_int(grand.output, human=human),
            fmt_int(grand.reasoning, human=human),
            fmt_int(grand.total, human=human),
            fmt_pct(grand.cache_hit_rate),
            "100.0%" if grand.total > 0 else "-",
        ]
    )

    print(
        render_table(
            headers,
            table_rows,
            right_align={2, 3, 4, 5, 6, 7, 8, 9, 10, 11},
            separators={len(table_rows) - 1},
        )
    )
    return 0

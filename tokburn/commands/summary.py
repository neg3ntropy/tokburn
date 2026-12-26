"""summary: billing-bucket and volume overview per harness."""

from ..aggregate import summarize_by_harness
from ..output import emit, fmt_compact, fmt_int, fmt_pct, fmt_ts, render_table
from .common import FILTER_OPTS, load_filtered

OPTS = FILTER_OPTS | {"--sort"}


def _top_models_str(models: dict[str, int], *, limit: int = 3) -> str:
    if not models:
        return "-"
    ranked = sorted(models.items(), key=lambda kv: (-kv[1], kv[0]))
    parts = [f"{m} ({fmt_compact(v)})" for m, v in ranked[:limit]]
    if len(ranked) > limit:
        parts.append(f"+{len(ranked) - limit} more")
    return ", ".join(parts)


def run(opts) -> int:
    data, records, window, warnings = load_filtered(opts)
    rows, grand = summarize_by_harness(records, sort_by=opts.sort)
    files_by_harness = {st.harness: st.files for st in data.statuses}

    if opts.json:
        emit(
            {
                "window": window.label,
                "grand_total": grand.to_dict(),
                "harnesses": [
                    {
                        "harness": name,
                        "files": files_by_harness.get(name, 0),
                        "top_models": [
                            {"model": m, "total": v}
                            for m, v in sorted(
                                tot.models.items(), key=lambda kv: (-kv[1], kv[0])
                            )
                        ],
                        **tot.to_dict(),
                    }
                    for name, tot in rows
                ],
                "warnings": warnings,
            }
        )
        return 0

    if not rows:
        print(f"No token usage found (window: {window.label}).")
        return 0

    human = opts.human
    headers = [
        "Harness",
        "Sessions",
        "Calls",
        "Fresh In",
        "Cache Read",
        "Cache Write",
        "Output",
        "Think",
        "Total",
        "Cache%",
        "Ctx/call",
        "Share%",
        "Span",
        "Tok/day",
    ]
    table_rows: list[list[str]] = []
    partial = False
    for name, tot in rows:
        share = (tot.total / grand.total) if grand.total > 0 else None
        span = f"{tot.span_days}d" if tot.span_days > 0 else "-"
        if 0 < tot.span_days < grand.span_days:
            span += "*"
            partial = True
        rate = fmt_compact(tot.tokens_per_day) if tot.span_days > 0 else "-"
        table_rows.append(
            [
                name,
                f"{len(tot.sessions):,}",
                fmt_compact(tot.calls),
                fmt_int(tot.input_fresh, human=human),
                fmt_int(tot.cache_read, human=human),
                fmt_int(tot.cache_write, human=human),
                fmt_int(tot.output, human=human),
                fmt_int(tot.reasoning, human=human),
                fmt_int(tot.total, human=human),
                fmt_pct(tot.cache_hit_rate),
                fmt_compact(tot.ctx_per_call),
                fmt_pct(share),
                span,
                rate,
            ]
        )

    grand_span = f"{grand.span_days}d" if grand.span_days > 0 else "-"
    grand_rate = fmt_compact(grand.tokens_per_day) if grand.span_days > 0 else "-"
    table_rows.append(
        [
            "GRAND TOTAL",
            f"{len(grand.sessions):,}",
            fmt_compact(grand.calls),
            fmt_int(grand.input_fresh, human=human),
            fmt_int(grand.cache_read, human=human),
            fmt_int(grand.cache_write, human=human),
            fmt_int(grand.output, human=human),
            fmt_int(grand.reasoning, human=human),
            fmt_int(grand.total, human=human),
            fmt_pct(grand.cache_hit_rate),
            fmt_compact(grand.ctx_per_call),
            "100.0%" if grand.total > 0 else "-",
            grand_span,
            grand_rate,
        ]
    )

    print(
        render_table(
            headers,
            table_rows,
            right_align={1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13},
            separators={len(table_rows) - 1},
        )
    )
    if partial:
        print(
            f"* span shorter than the full {grand.span_days}d period (retention or inactivity)"
        )
    print()

    meta_headers = ["Harness", "Top models", "Window start", "Window end", "Files"]
    meta_rows = [
        [
            name,
            _top_models_str(tot.models),
            fmt_ts(tot.first_ts, window.tz),
            fmt_ts(tot.last_ts, window.tz),
            f"{files_by_harness.get(name, 0):,}",
        ]
        for name, tot in rows
    ]
    print(render_table(meta_headers, meta_rows, right_align={4}))
    return 0

"""models: billing-bucket and volume breakdown by model (cloud vs local)."""

from ..aggregate import summarize_by_model
from ..output import emit, fmt_compact, fmt_int, fmt_pct, render_table
from .common import FILTER_OPTS, load_filtered

OPTS = FILTER_OPTS | {"--sort"}


def _cw_tiers(tot) -> str:
    if tot.cache_write_5m == 0 and tot.cache_write_1h == 0:
        return "-"
    parts = []
    if tot.cache_write_5m:
        parts.append(f"5m:{fmt_compact(tot.cache_write_5m)}")
    if tot.cache_write_1h:
        parts.append(f"1h:{fmt_compact(tot.cache_write_1h)}")
    return " ".join(parts)


def run(opts) -> int:
    _data, records, window, warnings = load_filtered(opts)
    rows, grand = summarize_by_model(records, sort_by=opts.sort)

    if opts.json:
        emit(
            {
                "window": window.label,
                "grand_total": grand.to_dict(),
                "models": [
                    {
                        "model": r["model"],
                        "scope": r["scope"],
                        "harnesses": r["harnesses"],
                        **r["totals"].to_dict(),
                    }
                    for r in rows
                ],
                "warnings": warnings,
            }
        )
        return 0

    if not rows:
        print(f"No token usage found (window: {window.label}).")
        return 0

    human = opts.human
    has_tiers = any(
        r["totals"].cache_write_5m > 0 or r["totals"].cache_write_1h > 0 for r in rows
    )
    headers = [
        "Model",
        "Scope",
        "Harnesses",
        "Calls",
        "Fresh In",
        "Cache Read",
        "Cache Write",
    ]
    if has_tiers:
        headers.append("CW TTL")
    headers.extend(["Output", "Think", "Think%", "Total", "Cache%", "Share%"])

    table_rows: list[list[str]] = []
    for r in rows:
        tot = r["totals"]
        share = (tot.total / grand.total) if grand.total > 0 else None
        row = [
            r["model"],
            r["scope"],
            ", ".join(r["harnesses"]),
            fmt_compact(tot.calls),
            fmt_int(tot.input_fresh, human=human),
            fmt_int(tot.cache_read, human=human),
            fmt_int(tot.cache_write, human=human),
        ]
        if has_tiers:
            row.append(_cw_tiers(tot))
        row.extend(
            [
                fmt_int(tot.output, human=human),
                fmt_int(tot.reasoning, human=human),
                fmt_pct(tot.thinking_rate),
                fmt_int(tot.total, human=human),
                fmt_pct(tot.cache_hit_rate),
                fmt_pct(share),
            ]
        )
        table_rows.append(row)

    grand_row = [
        "GRAND TOTAL",
        "",
        "",
        fmt_compact(grand.calls),
        fmt_int(grand.input_fresh, human=human),
        fmt_int(grand.cache_read, human=human),
        fmt_int(grand.cache_write, human=human),
    ]
    if has_tiers:
        grand_row.append(_cw_tiers(grand))
    grand_row.extend(
        [
            fmt_int(grand.output, human=human),
            fmt_int(grand.reasoning, human=human),
            fmt_pct(grand.thinking_rate),
            fmt_int(grand.total, human=human),
            fmt_pct(grand.cache_hit_rate),
            "100.0%" if grand.total > 0 else "-",
        ]
    )
    table_rows.append(grand_row)

    right_cols = {3, 4, 5, 6}
    offset = 1 if has_tiers else 0
    right_cols |= {7 + offset, 8 + offset, 9 + offset, 10 + offset, 11 + offset, 12 + offset}
    print(
        render_table(
            headers,
            table_rows,
            right_align=right_cols,
            separators={len(table_rows) - 1},
        )
    )
    return 0

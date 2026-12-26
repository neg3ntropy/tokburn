"""Time-bucketed usage views (monthly, weekly, daily), grouped time-first."""

from ..aggregate import summarize_by_period
from ..output import emit, fmt_compact, fmt_delta, fmt_int, fmt_pct, render_table
from .common import FILTER_OPTS, load_filtered


def _run_period(opts, granularity: str, *, default: str = "") -> int:
    _data, records, window, warnings = load_filtered(opts, default=default)
    periods, grand = summarize_by_period(records, granularity, window.tz)

    if opts.json:
        period_items = []
        prev_tot = None
        for key, harnesses, ptot in periods:
            delta_pct = (
                round(100.0 * (ptot.total - prev_tot) / prev_tot, 1)
                if prev_tot is not None and prev_tot > 0
                else None
            )
            period_items.append(
                {
                    "period": key,
                    "delta_pct": delta_pct,
                    "total": ptot.to_dict(),
                    "harnesses": [
                        {"harness": name, **htot.to_dict()} for name, htot in harnesses
                    ],
                }
            )
            prev_tot = ptot.total
        emit(
            {
                "granularity": granularity,
                "window": window.label,
                "grand_total": grand.to_dict(),
                "periods": period_items,
                "warnings": warnings,
            }
        )
        return 0

    if not periods:
        print(f"No token usage found (window: {window.label}).")
        return 0

    human = opts.human
    headers = [
        "Period",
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
        "Δ%",
    ]
    table_rows: list[list[str]] = []
    separators: set[int] = set()
    prev_tot: int | None = None

    for p_idx, (key, harnesses, ptot) in enumerate(periods):
        if p_idx > 0:
            separators.add(len(table_rows))
        delta_s = fmt_delta(ptot.total, prev_tot)
        multi = len(harnesses) > 1
        for h_idx, (name, htot) in enumerate(harnesses):
            table_rows.append(
                [
                    key if h_idx == 0 else "",
                    name,
                    f"{len(htot.sessions):,}",
                    fmt_compact(htot.calls),
                    fmt_int(htot.input_fresh, human=human),
                    fmt_int(htot.cache_read, human=human),
                    fmt_int(htot.cache_write, human=human),
                    fmt_int(htot.output, human=human),
                    fmt_int(htot.reasoning, human=human),
                    fmt_int(htot.total, human=human),
                    fmt_pct(htot.cache_hit_rate),
                    "" if multi else delta_s,
                ]
            )
        if multi:
            table_rows.append(
                [
                    "",
                    "Subtotal",
                    f"{len(ptot.sessions):,}",
                    fmt_compact(ptot.calls),
                    fmt_int(ptot.input_fresh, human=human),
                    fmt_int(ptot.cache_read, human=human),
                    fmt_int(ptot.cache_write, human=human),
                    fmt_int(ptot.output, human=human),
                    fmt_int(ptot.reasoning, human=human),
                    fmt_int(ptot.total, human=human),
                    fmt_pct(ptot.cache_hit_rate),
                    delta_s,
                ]
            )
        prev_tot = ptot.total

    separators.add(len(table_rows))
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
            "",
        ]
    )

    print(
        render_table(
            headers,
            table_rows,
            right_align={2, 3, 4, 5, 6, 7, 8, 9, 10, 11},
            separators=separators,
        )
    )
    return 0


class Monthly:
    """monthly: time-first monthly billing breakdown across all harnesses."""

    OPTS = FILTER_OPTS

    @staticmethod
    def run(opts) -> int:
        return _run_period(opts, "month")


class Weekly:
    """weekly: time-first ISO-week billing breakdown across all harnesses."""

    OPTS = FILTER_OPTS

    @staticmethod
    def run(opts) -> int:
        return _run_period(opts, "week")


class Daily:
    """daily: time-first daily billing breakdown (defaults to last 14d)."""

    OPTS = FILTER_OPTS

    @staticmethod
    def run(opts) -> int:
        return _run_period(opts, "day", default="14d")

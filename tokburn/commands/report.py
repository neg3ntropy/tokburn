"""report: executive digest (velocity, harnesses, workspaces, models, sessions, callouts)."""

from ..aggregate import (
    detect_efficiency_callouts,
    filter_records,
    previous_window,
    summarize_by_harness,
    summarize_by_model,
    summarize_by_workspace,
    summarize_sessions,
)
from ..model import TokenTotals
from ..output import emit, fmt_compact, fmt_date, fmt_delta, fmt_int, fmt_pct, render_table
from .common import FILTER_OPTS, load_filtered, resolve_home
from .sessions import _session_label

OPTS = FILTER_OPTS


def _pct_or_none(num: int, den: int) -> float | None:
    return (num / den) if den > 0 else None


def run(opts) -> int:
    data, records, window, warnings = load_filtered(opts, default="7d")
    home = resolve_home()

    harness_rows, grand = summarize_by_harness(records)
    ws_rows, ws_other, _wg, total_ws = summarize_by_workspace(
        records, data.sessions, top=5, home=home
    )
    model_rows, _mg = summarize_by_model(records)
    sess_rows, _sg, total_sess = summarize_sessions(records, data.sessions, top=5)
    callouts = detect_efficiency_callouts(records, data.sessions)

    # Prior period comparison for bounded windows
    prior_win = previous_window(window)
    prior_total: int | None = None
    if prior_win is not None:
        prior_recs = filter_records(
            data.records,
            window=prior_win,
            harnesses=opts.harnesses,
            model=opts.model,
            workspace=opts.workspace,
            sessions_meta=data.sessions,
            home=home,
            cloud_only=opts.cloud,
            local_only=opts.local,
        )
        prior_total = sum(r.total for r in prior_recs)

    cloud_tot = sum(r.total for r in records if not r.local)
    local_tot = sum(r.total for r in records if r.local)
    top5_sum = sum(r["totals"].total for r in sess_rows)
    top5_share = _pct_or_none(top5_sum, grand.total)

    if opts.json:
        delta_pct = (
            round(100.0 * (grand.total - prior_total) / prior_total, 1)
            if prior_total is not None and prior_total > 0
            else None
        )
        emit(
            {
                "window": window.label,
                "grand_total": grand.to_dict(),
                "prior_total": prior_total,
                "delta_pct": delta_pct,
                "cloud_total": cloud_tot,
                "local_total": local_tot,
                "harnesses": [{"harness": n, **t.to_dict()} for n, t in harness_rows],
                "workspaces": [
                    {"workspace": r["workspace"], **r["totals"].to_dict()} for r in ws_rows
                ],
                "total_workspaces": total_ws,
                "models": [
                    {
                        "model": r["model"],
                        "scope": r["scope"],
                        **r["totals"].to_dict(),
                    }
                    for r in model_rows[:5]
                ],
                "sessions": [
                    {
                        "rank": i,
                        "harness": r["harness"],
                        "session_id": r["session_id"],
                        "project": r["project"],
                        "title": r["title"],
                        "model": r["model"],
                        "subagent_count": r["subagent_count"],
                        **r["totals"].to_dict(),
                    }
                    for i, r in enumerate(sess_rows, 1)
                ],
                "total_sessions": total_sess,
                "top5_session_share": round(top5_share, 4) if top5_share is not None else None,
                "callouts": callouts,
                "warnings": warnings,
            }
        )
        return 0

    if not records:
        print(f"No token usage found (window: {window.label}).")
        return 0

    human = opts.human
    delta_s = fmt_delta(grand.total, prior_total)
    delta_part = f" ({delta_s} vs prior)" if delta_s != "-" else ""
    cloud_pct = fmt_pct(_pct_or_none(cloud_tot, grand.total))
    local_pct = fmt_pct(_pct_or_none(local_tot, grand.total))

    print(f"tokburn report · {window.label}")
    print(
        f"  Total: {fmt_int(grand.total, human=human)}{delta_part}  |  "
        f"{fmt_compact(grand.tokens_per_day)}/day ({grand.span_days}d)  |  "
        f"{len(grand.sessions):,} sessions, {fmt_compact(grand.calls)} calls"
    )
    print(
        f"  Billing: Fresh {fmt_int(grand.input_fresh, human=human)}  ·  "
        f"CacheR {fmt_int(grand.cache_read, human=human)} ({fmt_pct(grand.cache_hit_rate)})  ·  "
        f"CacheW {fmt_int(grand.cache_write, human=human)}  ·  "
        f"Out {fmt_int(grand.output, human=human)} "
        f"(Think {fmt_pct(grand.thinking_rate)})"
    )
    print(
        f"  Mix: Cloud {fmt_int(cloud_tot, human=human)} ({cloud_pct})  ·  "
        f"Local {fmt_int(local_tot, human=human)} ({local_pct})  ·  "
        f"Avg {fmt_compact(grand.ctx_per_call)} ctx/call"
    )

    # 1. By Harness
    print("\nBy Harness:")
    h_headers = [
        "Harness",
        "Sessions",
        "Calls",
        "Fresh In",
        "Cache Read",
        "Cache Write",
        "Output",
        "Total",
        "Cache%",
        "Ctx/call",
        "Share%",
    ]
    h_rows = [
        [
            name,
            f"{len(tot.sessions):,}",
            fmt_compact(tot.calls),
            fmt_int(tot.input_fresh, human=human),
            fmt_int(tot.cache_read, human=human),
            fmt_int(tot.cache_write, human=human),
            fmt_int(tot.output, human=human),
            fmt_int(tot.total, human=human),
            fmt_pct(tot.cache_hit_rate),
            fmt_compact(tot.ctx_per_call),
            fmt_pct(_pct_or_none(tot.total, grand.total)),
        ]
        for name, tot in harness_rows
    ]
    print(render_table(h_headers, h_rows, right_align={1, 2, 3, 4, 5, 6, 7, 8, 9, 10}))

    # 2. Top Workspaces
    print("\nTop Workspaces:")
    w_headers = [
        "Workspace",
        "Sessions",
        "Calls",
        "Fresh In",
        "Output",
        "Total",
        "Cache%",
        "Share%",
    ]
    w_disp = [*ws_rows, ws_other] if ws_other else ws_rows
    w_rows = [
        [
            r["workspace"],
            f"{len(r['totals'].sessions):,}",
            fmt_compact(r["totals"].calls),
            fmt_int(r["totals"].input_fresh, human=human),
            fmt_int(r["totals"].output, human=human),
            fmt_int(r["totals"].total, human=human),
            fmt_pct(r["totals"].cache_hit_rate),
            fmt_pct(_pct_or_none(r["totals"].total, grand.total)),
        ]
        for r in w_disp
    ]
    print(render_table(w_headers, w_rows, right_align={1, 2, 3, 4, 5, 6, 7}))

    # 3. Top Models
    print("\nTop Models:")
    m_headers = [
        "Model",
        "Scope",
        "Calls",
        "Fresh In",
        "Output",
        "Think%",
        "Total",
        "Cache%",
        "Share%",
    ]
    m_rows = []
    for r in model_rows[:5]:
        t = r["totals"]
        m_rows.append(
            [
                r["model"],
                r["scope"],
                fmt_compact(t.calls),
                fmt_int(t.input_fresh, human=human),
                fmt_int(t.output, human=human),
                fmt_pct(t.thinking_rate),
                fmt_int(t.total, human=human),
                fmt_pct(t.cache_hit_rate),
                fmt_pct(_pct_or_none(t.total, grand.total)),
            ]
        )
    if len(model_rows) > 5:
        rest = TokenTotals()
        for r in model_rows[5:]:
            rest.merge(r["totals"])
        m_rows.append(
            [
                f"Other ({len(model_rows) - 5} models)",
                "",
                fmt_compact(rest.calls),
                fmt_int(rest.input_fresh, human=human),
                fmt_int(rest.output, human=human),
                fmt_pct(rest.thinking_rate),
                fmt_int(rest.total, human=human),
                fmt_pct(rest.cache_hit_rate),
                fmt_pct(_pct_or_none(rest.total, grand.total)),
            ]
        )
    print(render_table(m_headers, m_rows, right_align={2, 3, 4, 5, 6, 7, 8}))

    # 4. Top Sessions
    print(f"\nTop Sessions (top {len(sess_rows)} of {total_sess:,} = {fmt_pct(top5_share)}):")
    s_headers = [
        "#",
        "Date",
        "Harness",
        "Session",
        "Model",
        "Calls",
        "Ctx/call",
        "Output",
        "Total",
    ]
    s_rows = []
    for rank, r in enumerate(sess_rows, 1):
        t = r["totals"]
        calls_s = fmt_compact(t.calls)
        if r["subagent_count"] > 0:
            calls_s = f"{calls_s} (+{r['subagent_count']}s)"
        s_rows.append(
            [
                str(rank),
                fmt_date(t.last_ts or t.first_ts, window.tz),
                r["harness"],
                _session_label(r),
                r["model"],
                calls_s,
                fmt_compact(t.ctx_per_call),
                fmt_int(t.output, human=human),
                fmt_int(t.total, human=human),
            ]
        )
    print(render_table(s_headers, s_rows, right_align={0, 5, 6, 7, 8}))

    # 5. Efficiency Callouts
    if callouts:
        print("\nEfficiency Callouts:")
        for note in callouts:
            print(f"  • {note}")
    return 0

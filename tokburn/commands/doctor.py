"""doctor: report discovered harnesses, retention spans, warnings, and telemetry gaps."""

from datetime import UTC

from ..adapters import collect_all
from ..aggregate import local_tz, summarize_by_harness
from ..output import emit, fmt_date, render_table
from .common import resolve_home

OPTS = frozenset({"--json", "--utc"})


def run(opts) -> int:
    tz = UTC if opts.utc else local_tz()
    data = collect_all(resolve_home())
    rows, _grand = summarize_by_harness(data.records)
    totals_by_harness = dict(rows)
    rec_counts: dict[str, int] = {}
    for rec in data.records:
        rec_counts[rec.harness] = rec_counts.get(rec.harness, 0) + 1

    entries = []
    for st in data.statuses:
        tot = totals_by_harness.get(st.harness)
        if st.kind == "no-telemetry":
            state = "no-telemetry"
        elif not st.present:
            state = "missing"
        elif tot is None or tot.total == 0:
            state = "empty"
        else:
            state = "ok"

        span = f"{tot.span_days}d" if tot and tot.span_days > 0 else "-"
        window_str = (
            f"{fmt_date(tot.first_ts, tz)}..{fmt_date(tot.last_ts, tz)} ({span})"
            if tot and tot.first_ts and tot.last_ts
            else "-"
        )
        entries.append(
            {
                "harness": st.harness,
                "status": state,
                "sessions": len(tot.sessions) if tot else 0,
                "records": rec_counts.get(st.harness, 0),
                "files": st.files,
                "retention": window_str,
                "warnings": st.warnings,
                "note": st.note,
                "root": st.root,
            }
        )

    if opts.json:
        emit({"harnesses": entries})
        return 0

    headers = [
        "Harness",
        "Status",
        "Sessions",
        "Records",
        "Files",
        "Retention",
        "Warn",
        "Root",
    ]
    table_rows = [
        [
            e["harness"],
            e["status"],
            f"{e['sessions']:,}",
            f"{e['records']:,}",
            f"{e['files']:,}",
            e["retention"],
            str(len(e["warnings"])),
            e["root"],
        ]
        for e in entries
    ]
    print(render_table(headers, table_rows, right_align={2, 3, 4, 6}))

    notes = [f"  {e['harness']}: {e['note']}" for e in entries if e["note"]]
    if notes:
        print("\nNotes:")
        print("\n".join(notes))

    warns = [f"  {e['harness']}: {w}" for e in entries for w in e["warnings"]]
    if warns:
        print("\nWarnings:")
        print("\n".join(warns))
    return 0

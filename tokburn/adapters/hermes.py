"""Hermes Agent adapter (~/.hermes/state.db and ~/.hermes/profiles/*/state.db)."""

import sqlite3
from pathlib import Path

from ..model import (
    AdapterResult,
    HarnessStatus,
    SessionMeta,
    UsageRecord,
    is_local_model,
)
from ..store import (
    open_sqlite_ro,
    parse_timestamp,
    resolve_root,
    short_project,
    short_title,
)


def _collect_db(harness: str, db_path: Path) -> AdapterResult:
    result = AdapterResult()
    warnings: list[str] = []
    try:
        con = open_sqlite_ro(db_path)
        try:
            sess_rows = con.execute(
                "SELECT id, title, cwd, parent_session_id, "
                "COALESCE(ended_at, last_activity_at, started_at) "
                "FROM sessions"
            ).fetchall()
            usage_rows = con.execute(
                "SELECT session_id, model, billing_provider, billing_mode, task, "
                "api_call_count, input_tokens, output_tokens, cache_read_tokens, "
                "cache_write_tokens, reasoning_tokens, estimated_cost_usd, "
                "actual_cost_usd, first_seen, last_seen "
                "FROM session_model_usage"
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{db_path}: {exc}")
        result.statuses.append(
            HarnessStatus(
                harness=harness, root=str(db_path), present=True, files=1, warnings=warnings
            )
        )
        return result

    parent_map: dict[str, str] = {}
    metas: dict[str, SessionMeta] = {}
    fallback_ts: dict[str, object] = {}

    for sid, title, cwd, parent, end_ts in sess_rows:
        if not sid:
            continue
        sid_s = str(sid)
        if parent:
            parent_map[sid_s] = str(parent)
        metas[sid_s] = SessionMeta(
            harness=harness,
            session_id=sid_s,
            title=short_title(str(title or "")),
            project=short_project(str(cwd or "")),
            cwd=str(cwd or ""),
        )
        fallback_ts[sid_s] = end_ts

    child_sets: dict[str, set[str]] = {}
    for (
        sid,
        model,
        provider,
        billing_mode,
        task,
        api_calls,
        inp,
        out,
        cr,
        cw,
        reas,
        est_cost,
        act_cost,
        first_seen,
        last_seen,
    ) in usage_rows:
        inp_i = int(inp or 0)
        cr_i = int(cr or 0)
        cw_i = int(cw or 0)
        out_i = int(out or 0)
        reas_i = int(reas or 0)
        if inp_i + cr_i + cw_i + out_i == 0:
            continue

        sid_s = str(sid or "unknown")
        root_sid = resolve_root(sid_s, parent_map)
        is_sub = root_sid != sid_s
        if is_sub:
            child_sets.setdefault(root_sid, set()).add(sid_s)

        model_s = str(model or "unknown")
        prov_s = str(provider or "")
        local = is_local_model(model_s, prov_s)
        cost = act_cost if act_cost is not None else est_cost
        cost_f = float(cost) if isinstance(cost, (int, float)) and cost > 0 else None
        first_dt = parse_timestamp(first_seen)
        last_dt = parse_timestamp(last_seen)
        if first_dt is not None and last_dt is not None and first_dt.date() != last_dt.date():
            warnings.append(
                f"{db_path}: cumulative session_model_usage for {sid_s} ({model_s}) spans "
                f"{first_dt.date()}..{last_dt.date()}; attributed to last_seen ({last_dt.date()})"
            )
        ts = last_dt or first_dt or parse_timestamp(fallback_ts.get(sid_s))
        result.records.append(
            UsageRecord(
                harness=harness,
                session_id=root_sid,
                model=model_s,
                timestamp=ts,
                input_fresh=inp_i,
                cache_read=cr_i,
                cache_write=cw_i,
                output=out_i,
                reasoning=min(reas_i, out_i),
                calls=max(1, int(api_calls or 1)),
                subagent=is_sub,
                local=local,
                provider=prov_s,
                billing_mode="local" if local else str(billing_mode or ""),
                native_cost_usd=cost_f,
                dedup_key=f"{sid_s}|{model_s}|{task or ''}",
            )
        )

    for root_sid, children in child_sets.items():
        if root_sid in metas:
            metas[root_sid].subagent_count = len(children)

    for sid_s, meta in metas.items():
        if resolve_root(sid_s, parent_map) == sid_s:
            result.sessions[(harness, sid_s)] = meta

    result.statuses.append(
        HarnessStatus(
            harness=harness,
            root=str(db_path),
            present=True,
            files=1,
            warnings=warnings,
            note="cumulative per-session counters attributed to last_seen (no per-call timestamps)",
        )
    )
    return result


def collect(home: Path) -> AdapterResult:
    """Collect Hermes Agent usage from the default DB and every named profile DB."""
    root = home / ".hermes"
    targets: list[tuple[str, Path]] = []
    main_db = root / "state.db"
    if main_db.is_file():
        targets.append(("Hermes (default)", main_db))
    profiles_dir = root / "profiles"
    if profiles_dir.is_dir():
        for prof in sorted(profiles_dir.iterdir()):
            pdb = prof / "state.db"
            if prof.is_dir() and pdb.is_file():
                targets.append((f"Hermes ({prof.name})", pdb))

    if not targets:
        return AdapterResult(
            statuses=[HarnessStatus(harness="Hermes Agent", root=str(root), present=False)]
        )

    combined = AdapterResult()
    for harness, db_path in targets:
        part = _collect_db(harness, db_path)
        combined.records.extend(part.records)
        combined.sessions.update(part.sessions)
        combined.statuses.extend(part.statuses)
    return combined

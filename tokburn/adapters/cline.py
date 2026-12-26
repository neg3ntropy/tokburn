"""Cline adapter (~/.cline/data/db/hub-events-hub-production.db + sessions.db)."""

import json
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

HARNESS = "Cline"


def _load_sessions(db_path, warnings):
    parent_map: dict[str, str] = {}
    model_map: dict[str, tuple[str, str]] = {}
    metas: dict[str, SessionMeta] = {}
    if not db_path.is_file():
        return parent_map, model_map, metas
    try:
        con = open_sqlite_ro(db_path)
        try:
            rows = con.execute(
                "SELECT session_id, provider, model, cwd, prompt, parent_session_id, "
                "is_subagent FROM sessions"
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{db_path}: {exc}")
        return parent_map, model_map, metas

    for sid, provider, model, cwd, prompt, parent, is_sub in rows:
        if not sid:
            continue
        sid_s = str(sid)
        if parent and is_sub:
            parent_map[sid_s] = str(parent)
        model_map[sid_s] = (str(provider or ""), str(model or "unknown"))
        metas[sid_s] = SessionMeta(
            harness=HARNESS,
            session_id=sid_s,
            title=short_title(str(prompt or "")),
            project=short_project(str(cwd or "")),
            cwd=str(cwd or ""),
        )
    return parent_map, model_map, metas


def collect(home: Path) -> AdapterResult:
    """Collect Cline usage from hub-events-hub-production.db joined with sessions.db."""
    result = AdapterResult()
    db_dir = home / ".cline" / "data" / "db"
    events_db = db_dir / "hub-events-hub-production.db"
    sessions_db = db_dir / "sessions.db"
    if not events_db.is_file():
        result.statuses.append(HarnessStatus(harness=HARNESS, root=str(db_dir), present=False))
        return result

    warnings: list[str] = []
    parent_map, model_map, metas = _load_sessions(sessions_db, warnings)

    try:
        con = open_sqlite_ro(events_db)
        try:
            rows = con.execute(
                "SELECT sequence, session_id, envelope_json, created_at "
                "FROM hub_events WHERE event = 'usage.updated' ORDER BY sequence"
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{events_db}: {exc}")
        result.statuses.append(
            HarnessStatus(
                harness=HARNESS, root=str(events_db), present=True, files=1, warnings=warnings
            )
        )
        return result

    seen_events: set[str] = set()
    child_sets: dict[str, set[str]] = {}

    for seq, sid, env_raw, created_at in rows:
        try:
            env = json.loads(env_raw) if isinstance(env_raw, str) else {}
        except json.JSONDecodeError:
            warnings.append(f"{events_db}: malformed envelope at sequence {seq}")
            continue
        if not isinstance(env, dict):
            continue
        ekey = str(env.get("eventId") or seq)
        if ekey in seen_events:
            continue
        seen_events.add(ekey)

        payload = env.get("payload")
        delta = payload.get("delta") if isinstance(payload, dict) else None
        if not isinstance(delta, dict):
            continue
        inp = int(delta.get("inputTokens") or 0)
        cr = int(delta.get("cacheReadTokens") or 0)
        cw = int(delta.get("cacheWriteTokens") or 0)
        out = int(delta.get("outputTokens") or 0)
        if inp + cr + cw + out == 0:
            continue

        sid_s = str(
            sid or (payload.get("sessionId") if isinstance(payload, dict) else "") or ""
        )
        root_sid = resolve_root(sid_s, parent_map)
        is_sub = root_sid != sid_s
        if is_sub:
            child_sets.setdefault(root_sid, set()).add(sid_s)

        prov, model = model_map.get(sid_s, ("", "unknown"))
        cost_raw = delta.get("totalCost")
        cost = float(cost_raw) if isinstance(cost_raw, (int, float)) and cost_raw > 0 else None
        ts = parse_timestamp(env.get("timestamp")) or parse_timestamp(created_at)
        result.records.append(
            UsageRecord(
                harness=HARNESS,
                session_id=root_sid,
                model=model,
                timestamp=ts,
                input_fresh=inp,
                cache_read=cr,
                cache_write=cw,
                output=out,
                calls=1,
                subagent=is_sub,
                local=is_local_model(model, prov),
                provider=prov,
                native_cost_usd=cost,
                dedup_key=ekey,
            )
        )

    for root_sid, children in child_sets.items():
        if root_sid in metas:
            metas[root_sid].subagent_count = len(children)

    for sid_s, meta in metas.items():
        if resolve_root(sid_s, parent_map) == sid_s:
            result.sessions[(HARNESS, sid_s)] = meta

    files = 2 if sessions_db.is_file() else 1
    result.statuses.append(
        HarnessStatus(
            harness=HARNESS, root=str(db_dir), present=True, files=files, warnings=warnings
        )
    )
    return result

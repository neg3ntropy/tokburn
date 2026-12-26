"""GitHub Copilot adapter (~/.copilot/session-store.db)."""

import sqlite3
from pathlib import Path

from ..model import (
    AdapterResult,
    HarnessStatus,
    SessionMeta,
    UsageRecord,
    is_local_model,
)
from ..store import open_sqlite_ro, parse_timestamp, short_project, short_title

HARNESS = "GitHub Copilot"


def collect(home: Path) -> AdapterResult:
    """Collect GitHub Copilot usage from session-store.db.

    Verified semantics: input_tokens already includes cache_read_tokens and
    cache_write_tokens; reasoning_tokens is a subset of output_tokens.
    """
    result = AdapterResult()
    db_path = home / ".copilot" / "session-store.db"
    if not db_path.is_file():
        result.statuses.append(
            HarnessStatus(harness=HARNESS, root=str(db_path), present=False)
        )
        return result

    warnings: list[str] = []
    try:
        con = open_sqlite_ro(db_path)
        try:
            sess_rows = con.execute(
                "SELECT id, cwd, repository, summary FROM sessions"
            ).fetchall()
            event_rows = con.execute(
                "SELECT id, session_id, agent_id, parent_tool_call_id, model, "
                "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, "
                "reasoning_tokens, created_at, event_id "
                "FROM assistant_usage_events"
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{db_path}: {exc}")
        result.statuses.append(
            HarnessStatus(
                harness=HARNESS, root=str(db_path), present=True, files=1, warnings=warnings
            )
        )
        return result

    metas: dict[str, SessionMeta] = {}
    for sid, cwd, repo, summary in sess_rows:
        if not sid:
            continue
        project = short_project(cwd or "") or (repo.split("/")[-1] if repo else "")
        metas[str(sid)] = SessionMeta(
            harness=HARNESS,
            session_id=str(sid),
            title=short_title(str(summary or "")),
            project=project,
            cwd=str(cwd or ""),
        )

    seen_events: set[str] = set()
    subagents: dict[str, set[str]] = {}

    for (
        row_id,
        sid,
        agent_id,
        parent_tc,
        model,
        inp_total,
        output,
        cr,
        cw,
        reas,
        created_at,
        event_id,
    ) in event_rows:
        ekey = str(event_id or row_id)
        if ekey in seen_events:
            continue
        seen_events.add(ekey)

        inp_i = int(inp_total or 0)
        out_i = int(output or 0)
        cr_i = int(cr or 0)
        cw_i = int(cw or 0)
        reas_i = int(reas or 0)
        if inp_i + out_i == 0:
            continue

        sid_s = str(sid or "unknown")
        is_sub = bool(agent_id or parent_tc)
        if agent_id:
            subagents.setdefault(sid_s, set()).add(str(agent_id))

        model_s = str(model or "unknown")
        local = is_local_model(model_s)
        result.records.append(
            UsageRecord(
                harness=HARNESS,
                session_id=sid_s,
                model=model_s,
                timestamp=parse_timestamp(created_at),
                input_fresh=max(0, inp_i - cr_i - cw_i),
                cache_read=cr_i,
                cache_write=cw_i,
                output=out_i,
                reasoning=min(reas_i, out_i),
                calls=1,
                subagent=is_sub,
                local=local,
                provider="ollama" if local else "copilot",
                dedup_key=ekey,
            )
        )

    for sid_s, aids in subagents.items():
        if sid_s in metas:
            metas[sid_s].subagent_count = len(aids)

    for sid_s, meta in metas.items():
        result.sessions[(HARNESS, sid_s)] = meta

    result.statuses.append(
        HarnessStatus(
            harness=HARNESS, root=str(db_path), present=True, files=1, warnings=warnings
        )
    )
    return result

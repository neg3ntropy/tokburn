"""Grok CLI adapter (~/.grok/sessions/*/*/usage.json) with turn-level fork deduplication."""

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
from ..store import open_sqlite_ro, parse_timestamp, resolve_root, short_project, short_title


def _load_search_titles(sessions_dir: Path, warnings: list[str]) -> dict[str, tuple[str, str]]:
    db = sessions_dir / "session_search.sqlite"
    if not db.is_file():
        return {}
    out: dict[str, tuple[str, str]] = {}
    try:
        con = open_sqlite_ro(db)
        try:
            for sid, title, cwd in con.execute(
                "SELECT session_id, title, cwd FROM session_docs"
            ):
                if sid:
                    out[str(sid)] = (str(title or ""), str(cwd or ""))
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{db}: {exc}")
    return out


def _read_summary(sdir: Path) -> dict:
    sf = sdir / "summary.json"
    if not sf.is_file():
        return {}
    try:
        data = json.loads(sf.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _emit_model_buckets(*, harness, account, root_sid, is_sub, ts, block, dkey):
    out: list[UsageRecord] = []
    model_usage = block.get("modelUsage")
    if isinstance(model_usage, dict) and model_usage:
        items = list(model_usage.items())
    else:
        items = [(str(block.get("primaryModelId") or "unknown"), block)]

    for model, mu in items:
        if not isinstance(mu, dict):
            continue
        inp_total = int(mu.get("inputTokens") or 0)
        cr = int(mu.get("cachedReadTokens") or 0)
        cw = int(mu.get("cacheCreationTokens") or 0)
        output = int(mu.get("outputTokens") or 0)
        reas = int(mu.get("reasoningTokens") or 0)
        if inp_total + output == 0:
            continue
        fresh = max(0, inp_total - cr - cw)
        ticks = mu.get("costUsdTicks")
        cost = (float(ticks) / 1e10) if isinstance(ticks, (int, float)) and ticks > 0 else None
        calls = max(1, int(mu.get("modelCalls") or 1))
        out.append(
            UsageRecord(
                harness=harness,
                session_id=root_sid,
                model=str(model or "unknown"),
                timestamp=ts,
                input_fresh=fresh,
                cache_read=cr,
                cache_write=cw,
                output=output,
                reasoning=min(reas, output),
                calls=calls,
                subagent=is_sub,
                local=is_local_model(str(model or "unknown"), "xai"),
                provider="xai",
                account=account,
                native_cost_usd=cost,
                dedup_key=f"{dkey}|{model}",
            )
        )
    return out


def collect_root(harness: str, root: Path, account: str = "") -> AdapterResult:
    """Collect deduplicated Grok CLI usage from one config directory."""
    result = AdapterResult()
    sessions_dir = root / "sessions"
    if not sessions_dir.is_dir():
        result.statuses.append(HarnessStatus(harness=harness, root=str(root), present=False))
        return result

    warnings: list[str] = []
    search_titles = _load_search_titles(sessions_dir, warnings)
    usage_files = sorted(
        sessions_dir.glob("*/*/usage.json"),
        key=lambda p: (p.parent.name, str(p)),
    )

    parent_map: dict[str, str] = {}
    metas: dict[str, SessionMeta] = {}
    raw_entries: list[tuple[str, dict, dict]] = []

    for uf in usage_files:
        try:
            data = json.loads(uf.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            warnings.append(f"{uf}: {exc}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("session"), dict):
            continue
        sid = str(data.get("sessionId") or uf.parent.name)
        summary = _read_summary(uf.parent)
        # Non-fork child sessions roll up to parent; user forks keep their own session ID.
        parent = summary.get("parent_session_id")
        fork_prompt = summary.get("fork_parent_prompt_id")
        if isinstance(parent, str) and parent and not fork_prompt:
            parent_map[sid] = parent

        s_title, s_cwd = search_titles.get(sid, ("", ""))
        info = summary.get("info") if isinstance(summary.get("info"), dict) else {}
        cwd = str(info.get("cwd") or s_cwd or "")
        title = short_title(str(summary.get("session_summary") or s_title or ""))
        metas[sid] = SessionMeta(
            harness=harness,
            session_id=sid,
            title=title,
            project=short_project(cwd),
            cwd=cwd,
        )
        raw_entries.append((sid, data, summary))

    seen_turns: set[tuple] = set()
    child_sets: dict[str, set[str]] = {}

    for sid, data, _summary in raw_entries:
        root_sid = resolve_root(sid, parent_map)
        is_sub = root_sid != sid
        if is_sub:
            child_sets.setdefault(root_sid, set()).add(sid)

        turns = data.get("turns")
        if isinstance(turns, list) and turns:
            for turn in turns:
                if not isinstance(turn, dict):
                    continue
                fp = (
                    turn.get("turnNumber"),
                    turn.get("endedAt"),
                    turn.get("inputTokens"),
                    turn.get("outputTokens"),
                    turn.get("cachedReadTokens"),
                    turn.get("costUsdTicks"),
                )
                if fp in seen_turns:
                    continue
                seen_turns.add(fp)
                ts = parse_timestamp(turn.get("endedAt") or data.get("updatedAt"))
                dkey = f"turn|{turn.get('turnNumber')}|{turn.get('endedAt')}"
                result.records.extend(
                    _emit_model_buckets(
                        harness=harness,
                        account=account,
                        root_sid=root_sid,
                        is_sub=is_sub,
                        ts=ts,
                        block=turn,
                        dkey=dkey,
                    )
                )
        else:
            ts = parse_timestamp(data.get("updatedAt"))
            result.records.extend(
                _emit_model_buckets(
                    harness=harness,
                    account=account,
                    root_sid=root_sid,
                    is_sub=is_sub,
                    ts=ts,
                    block=data["session"],
                    dkey=f"session|{sid}",
                )
            )

    for root_sid, children in child_sets.items():
        if root_sid in metas:
            metas[root_sid].subagent_count = len(children)

    for sid, meta in metas.items():
        if resolve_root(sid, parent_map) == sid:
            result.sessions[(harness, sid)] = meta

    result.statuses.append(
        HarnessStatus(
            harness=harness,
            root=str(root),
            present=True,
            files=len(usage_files),
            warnings=warnings,
        )
    )
    return result


def collect(home: Path, accounts: list[tuple[str, Path]] | None = None) -> AdapterResult:
    """Collect Grok CLI usage across the primary and any extra Omarchy accounts."""
    targets = accounts or [("", home / ".grok")]
    multi = len(targets) > 1
    combined = AdapterResult()
    for acct, root in targets:
        label = f"Grok CLI ({acct})" if multi and acct else "Grok CLI"
        part = collect_root(label, root, account=acct)
        combined.records.extend(part.records)
        combined.sessions.update(part.sessions)
        combined.statuses.extend(part.statuses)
    return combined

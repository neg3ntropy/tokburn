"""Codex adapter (~/.codex/sessions/**/*.jsonl + state_5.sqlite)."""

import sqlite3
from collections import Counter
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
    read_jsonl,
    resolve_root,
    short_project,
    short_title,
)


def _load_state_meta(root, harness, warnings):
    parent_map: dict[str, str] = {}
    metas: dict[str, SessionMeta] = {}
    db = root / "state_5.sqlite"
    if not db.is_file():
        return parent_map, metas
    try:
        con = open_sqlite_ro(db)
        try:
            tables = {
                r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "threads" in tables:
                cols = {c[1] for c in con.execute("PRAGMA table_info(threads)")}
                col = "attached_thread_parent_id"
                parent_col = col if col in cols else "NULL"
                for tid, title, cwd, parent in con.execute(
                    f"SELECT id, title, cwd, {parent_col} FROM threads"
                ):
                    if not tid:
                        continue
                    tid_s = str(tid)
                    if parent:
                        parent_map[tid_s] = str(parent)
                    metas[tid_s] = SessionMeta(
                        harness=harness,
                        session_id=tid_s,
                        title=short_title(str(title or "")),
                        project=short_project(str(cwd or "")),
                        cwd=str(cwd or ""),
                    )
            if "thread_spawn_edges" in tables:
                for parent, child in con.execute(
                    "SELECT parent_thread_id, child_thread_id FROM thread_spawn_edges"
                ):
                    if parent and child:
                        parent_map[str(child)] = str(parent)
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{db}: {exc}")
    return parent_map, metas


def _usage_sig(usage: dict) -> tuple[int, int, int, int, int]:
    return (
        int(usage.get("input_tokens") or 0),
        int(usage.get("cached_input_tokens") or 0),
        int(usage.get("cache_write_input_tokens") or 0),
        int(usage.get("output_tokens") or 0),
        int(usage.get("reasoning_output_tokens") or 0),
    )


def _build_record(*, harness, account, root_sid, is_sub, model, ts, usig, dkey):
    inp_total, cr, cw, out, reas = usig
    return UsageRecord(
        harness=harness,
        session_id=root_sid,
        model=model or "unknown",
        timestamp=ts,
        input_fresh=max(0, inp_total - cr - cw),
        cache_read=cr,
        cache_write=cw,
        output=out,
        reasoning=min(reas, out),
        calls=1,
        subagent=is_sub,
        local=is_local_model(model or "unknown", "openai"),
        provider="openai",
        account=account,
        dedup_key=dkey,
    )


def collect_root(harness: str, root: Path, account: str = "") -> AdapterResult:
    """Collect Codex usage from rollout JSONL files, with state_5.sqlite metadata."""
    result = AdapterResult()
    scan_dirs = [d for d in (root / "sessions", root / "archived_sessions") if d.is_dir()]
    if not scan_dirs:
        result.statuses.append(HarnessStatus(harness=harness, root=str(root), present=False))
        return result

    warnings: list[str] = []
    parent_map, metas = _load_state_meta(root, harness, warnings)
    files = sorted(p for d in scan_dirs for p in d.rglob("*.jsonl"))

    seen_resp: set[str] = set()
    child_sets: dict[str, set[str]] = {}

    for path in files:
        sid = path.stem
        cur_model = "unknown"
        tur_records: list[tuple[str, object, tuple[int, int, int, int, int], str]] = []
        tur_counts: Counter[tuple[int, int, int, int, int]] = Counter()
        fallback_records: list[
            tuple[str, object, tuple[int, int, int, int, int], tuple[int, int, int, int, int]]
        ] = []
        prev_tot_sig: tuple[int, int, int, int, int] | None = None

        for idx, entry in enumerate(
            read_jsonl(
                path,
                warnings,
                needles=("session_meta", "turn_context", "token_usage_record", "token_count"),
            )
        ):
            etype = entry.get("type")
            payload = entry.get("payload")
            if not isinstance(payload, dict):
                continue

            if etype == "session_meta":
                if payload.get("id"):
                    sid = str(payload["id"])
                cwd = str(payload.get("cwd") or "")
                if sid not in metas and cwd:
                    metas[sid] = SessionMeta(
                        harness=harness,
                        session_id=sid,
                        project=short_project(cwd),
                        cwd=cwd,
                    )
            elif etype == "turn_context":
                if payload.get("model"):
                    cur_model = str(payload["model"])
            elif etype == "token_usage_record":
                usage = payload.get("usage")
                if isinstance(usage, dict):
                    usig = _usage_sig(usage)
                    if usig[0] + usig[3] == 0:
                        continue
                    rid = str(payload.get("response_id") or f"{path}:{idx}")
                    model = str(payload.get("model") or cur_model)
                    ts = parse_timestamp(entry.get("timestamp"))
                    tur_records.append((model, ts, usig, rid))
                    tur_counts[usig] += 1
            elif etype == "event_msg" and payload.get("type") == "token_count":
                info = payload.get("info")
                if not isinstance(info, dict):
                    continue
                tot = info.get("total_token_usage")
                lst = info.get("last_token_usage")
                if not isinstance(tot, dict) or not isinstance(lst, dict):
                    continue
                tot_sig = _usage_sig(tot)
                if tot_sig == prev_tot_sig:
                    continue
                prev_tot_sig = tot_sig
                lst_sig = _usage_sig(lst)
                if lst_sig[0] + lst_sig[3] == 0:
                    continue
                ts = parse_timestamp(entry.get("timestamp"))
                fallback_records.append((cur_model, ts, lst_sig, tot_sig))

        root_sid = resolve_root(sid, parent_map)
        is_sub = root_sid != sid
        if is_sub:
            child_sets.setdefault(root_sid, set()).add(sid)

        chosen = list(tur_records)
        for model, ts, lst_sig, tot_sig in fallback_records:
            if tur_counts[lst_sig] > 0:
                tur_counts[lst_sig] -= 1
                continue
            ts_part = ts.isoformat() if ts is not None else root_sid
            dkey = f"tc|{ts_part}|{tot_sig}|{lst_sig}"
            chosen.append((model, ts, lst_sig, dkey))

        for model, ts, usig, dkey in chosen:
            if dkey in seen_resp:
                continue
            seen_resp.add(dkey)
            result.records.append(
                _build_record(
                    harness=harness,
                    account=account,
                    root_sid=root_sid,
                    is_sub=is_sub,
                    model=model,
                    ts=ts,
                    usig=usig,
                    dkey=dkey,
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
            files=len(files),
            warnings=warnings,
        )
    )
    return result


def collect(home: Path, accounts: list[tuple[str, Path]] | None = None) -> AdapterResult:
    """Collect Codex usage across the primary and any extra Omarchy accounts."""
    targets = accounts or [("", home / ".codex")]
    multi = len(targets) > 1
    combined = AdapterResult()
    for acct, root in targets:
        label = f"Codex ({acct})" if multi and acct else "Codex"
        part = collect_root(label, root, account=acct)
        combined.records.extend(part.records)
        combined.sessions.update(part.sessions)
        combined.statuses.extend(part.statuses)
    return combined

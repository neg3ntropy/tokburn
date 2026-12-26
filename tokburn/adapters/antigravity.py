"""Antigravity adapter (~/.gemini/antigravity-cli and ~/.gemini/antigravity).

Reads transcript.jsonl for model names, timestamps, and disjoint input/cache_read/output
buckets, and enriches from conversations/<id>.db protobuf step metadata to recover exact
thinking tokens, response_id deduplication, and DB-only conversations.
"""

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
    decode_proto_fields,
    open_sqlite_ro,
    parse_timestamp,
    read_jsonl,
    resolve_root,
    short_project,
    short_title,
)


def _infer_provider(model: str) -> str:
    lower = model.lower()
    if "claude" in lower:
        return "anthropic"
    if "gpt" in lower or "codex" in lower:
        return "openai"
    return "google"


def _load_summaries(root, harness, warnings):
    parent_map: dict[str, str] = {}
    metas: dict[str, SessionMeta] = {}
    sum_db = root / "conversation_summaries.db"
    if not sum_db.is_file():
        return parent_map, metas
    try:
        con = open_sqlite_ro(sum_db)
        try:
            rows = con.execute(
                "SELECT conversation_id, title, preview, workspace_uris, parent_conversation_id "
                "FROM conversation_summaries"
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{sum_db}: {exc}")
        return parent_map, metas

    for cid, title, preview, ws_raw, parent in rows:
        if not cid:
            continue
        if parent:
            parent_map[cid] = parent
        cwd = ""
        if isinstance(ws_raw, str) and ws_raw.strip():
            try:
                uris = json.loads(ws_raw)
                if isinstance(uris, list) and uris and isinstance(uris[0], str):
                    cwd = uris[0]
            except json.JSONDecodeError:
                cwd = ws_raw
        metas[cid] = SessionMeta(
            harness=harness,
            session_id=cid,
            title=short_title(title or preview or ""),
            project=short_project(cwd),
            cwd=cwd,
        )
    return parent_map, metas


def _read_db_steps(db_path: Path, warnings: list[str]) -> dict[int, dict]:
    """Extract per-step usage, thinking tokens, response IDs, and timestamps from steps table."""
    step_map: dict[int, dict] = {}
    try:
        con = open_sqlite_ro(db_path)
        try:
            rows = con.execute("SELECT idx, metadata FROM steps").fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        warnings.append(f"{db_path}: {exc}")
        return step_map

    for idx, blob in rows:
        if not isinstance(blob, (bytes, bytearray)):
            continue
        top = decode_proto_fields(bytes(blob))
        if not top:
            continue
        ts_val = None
        usage_bytes = None
        for fnum, wire, val in top:
            if fnum == 1 and wire == 2 and isinstance(val, bytes) and ts_val is None:
                for sf, sw, sv in decode_proto_fields(val):
                    if sf == 1 and sw == 0 and isinstance(sv, int):
                        ts_val = parse_timestamp(sv)
                        break
            elif fnum == 9 and wire == 2 and isinstance(val, bytes):
                usage_bytes = val
        if usage_bytes is None:
            continue
        sub = decode_proto_fields(usage_bytes)
        if not sub:
            continue
        ints = {fnum: val for fnum, wire, val in sub if wire == 0 and isinstance(val, int)}
        rid = ""
        for fnum, wire, val in sub:
            if fnum == 7 and wire == 2 and isinstance(val, bytes):
                rid = val.decode("ascii", errors="replace")
                break
        inp = ints.get(2, 0)
        out = ints.get(3, 0)
        cw = ints.get(4, 0)
        cr = ints.get(5, 0)
        think = ints.get(9, 0)
        if inp + cr + cw + out == 0:
            continue
        step_map[int(idx)] = {
            "in": inp,
            "cr": cr,
            "cw": cw,
            "out": out,
            "think": min(think, out),
            "rid": rid,
            "ts": ts_val,
        }
    return step_map


def _collect_one(harness, root, seen_rids):
    result = AdapterResult()
    conv_dir = root / "conversations"
    brain_dir = root / "brain"
    if not conv_dir.is_dir() and not brain_dir.is_dir():
        result.statuses.append(HarnessStatus(harness=harness, root=str(root), present=False))
        return result

    warnings: list[str] = []
    parent_map, metas = _load_summaries(root, harness, warnings)

    db_files = {p.stem: p for p in sorted(conv_dir.glob("*.db"))} if conv_dir.is_dir() else {}
    tr_files: dict[str, Path] = {}
    if brain_dir.is_dir():
        for tp in sorted(brain_dir.glob("*/.system_generated/logs/transcript.jsonl")):
            tr_files[tp.parents[2].name] = tp

    conv_ids = sorted(set(db_files) | set(tr_files))
    child_sets: dict[str, set[str]] = {}

    for cid in conv_ids:
        root_sid = resolve_root(cid, parent_map)
        is_sub = root_sid != cid
        if is_sub:
            child_sets.setdefault(root_sid, set()).add(cid)

        db_steps = _read_db_steps(db_files[cid], warnings) if cid in db_files else {}
        seen_step_indices: set[int] = set()
        last_model = "unknown"

        if cid in tr_files:
            for entry_idx, entry in enumerate(
                read_jsonl(
                    tr_files[cid],
                    warnings,
                    needles=("input_tokens", "output_tokens", "cache_read_tokens", '"model"'),
                )
            ):
                model_raw = entry.get("model")
                if isinstance(model_raw, str) and model_raw.strip():
                    last_model = model_raw.strip()
                if not any(
                    k in entry for k in ("input_tokens", "output_tokens", "cache_read_tokens")
                ):
                    continue

                inp = int(entry.get("input_tokens") or 0)
                cr = int(entry.get("cache_read_tokens") or 0)
                tr_cw = int(
                    entry.get("cache_write_tokens") or entry.get("cache_creation_tokens") or 0
                )
                out = int(entry.get("output_tokens") or 0)
                if inp + cr + tr_cw + out == 0:
                    continue

                step_idx = entry.get("step_index")
                has_step_idx = isinstance(step_idx, int) and not isinstance(step_idx, bool)
                db_info = db_steps.get(step_idx) if has_step_idx else None
                if has_step_idx:
                    seen_step_indices.add(step_idx)

                cw = tr_cw or (db_info["cw"] if db_info else 0)
                think = db_info["think"] if db_info else 0
                if db_info and db_info["rid"]:
                    rid = db_info["rid"]
                elif has_step_idx:
                    rid = f"{cid}:{step_idx}"
                else:
                    rid = f"{tr_files[cid]}:{entry_idx}"
                if rid in seen_rids:
                    continue
                seen_rids.add(rid)

                model = (
                    model_raw.strip()
                    if isinstance(model_raw, str) and model_raw.strip()
                    else last_model
                )
                ts = parse_timestamp(entry.get("created_at")) or (
                    db_info["ts"] if db_info else None
                )
                prov = _infer_provider(model)
                result.records.append(
                    UsageRecord(
                        harness=harness,
                        session_id=root_sid,
                        model=model,
                        timestamp=ts,
                        input_fresh=inp,
                        cache_read=cr,
                        cache_write=cw,
                        output=out,
                        reasoning=min(think, out),
                        calls=1,
                        subagent=is_sub,
                        local=is_local_model(model, prov),
                        provider=prov,
                        dedup_key=rid,
                    )
                )

        # Pick up any DB-only steps that did not appear in transcript.jsonl.
        for step_idx, db_info in sorted(db_steps.items()):
            if step_idx in seen_step_indices:
                continue
            rid = db_info["rid"] or f"{cid}:{step_idx}"
            if rid in seen_rids:
                continue
            seen_rids.add(rid)
            prov = _infer_provider(last_model)
            result.records.append(
                UsageRecord(
                    harness=harness,
                    session_id=root_sid,
                    model=last_model,
                    timestamp=db_info["ts"],
                    input_fresh=db_info["in"],
                    cache_read=db_info["cr"],
                    cache_write=db_info["cw"],
                    output=db_info["out"],
                    reasoning=db_info["think"],
                    calls=1,
                    subagent=is_sub,
                    local=is_local_model(last_model, prov),
                    provider=prov,
                    dedup_key=rid,
                )
            )

    for root_sid, children in child_sets.items():
        meta = metas.get(root_sid)
        if meta is None:
            meta = SessionMeta(harness=harness, session_id=root_sid)
            metas[root_sid] = meta
        meta.subagent_count = len(children)

    for cid, meta in metas.items():
        if resolve_root(cid, parent_map) == cid:
            result.sessions[(harness, cid)] = meta

    result.statuses.append(
        HarnessStatus(
            harness=harness,
            root=str(root),
            present=True,
            files=len(conv_ids),
            warnings=warnings,
        )
    )
    return result


def collect(home: Path) -> AdapterResult:
    """Collect Antigravity CLI and Antigravity App as separate harnesses, deduped globally."""
    seen_rids: set[str] = set()
    combined = AdapterResult()
    roots = [
        ("Antigravity CLI", home / ".gemini" / "antigravity-cli"),
        ("Antigravity App", home / ".gemini" / "antigravity"),
    ]
    for harness, root in roots:
        part = _collect_one(harness, root, seen_rids)
        combined.records.extend(part.records)
        combined.sessions.update(part.sessions)
        combined.statuses.extend(part.statuses)
    return combined

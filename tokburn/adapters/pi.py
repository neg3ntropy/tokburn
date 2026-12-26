"""Pi coding agent adapter (~/.pi/agent/sessions/**/*.jsonl)."""

from pathlib import Path

from ..model import (
    AdapterResult,
    HarnessStatus,
    SessionMeta,
    UsageRecord,
    is_local_model,
)
from ..store import parse_timestamp, read_jsonl, short_project, short_title

HARNESS = "Pi"


def collect(home: Path) -> AdapterResult:
    """Collect Pi usage from session JSONL files when present."""
    result = AdapterResult()
    sessions_dir = home / ".pi" / "agent" / "sessions"
    if not sessions_dir.is_dir():
        result.statuses.append(
            HarnessStatus(harness=HARNESS, root=str(sessions_dir), present=False)
        )
        return result

    files = sorted(sessions_dir.rglob("*.jsonl"))
    warnings: list[str] = []
    seen_ids: set[str] = set()

    for path in files:
        sid = path.stem
        meta = SessionMeta(harness=HARNESS, session_id=sid)

        for idx, entry in enumerate(read_jsonl(path, warnings)):
            etype = entry.get("type")
            if etype == "session":
                if entry.get("id"):
                    sid = str(entry["id"])
                    meta.session_id = sid
                cwd = str(entry.get("cwd") or "")
                if cwd:
                    meta.cwd = cwd
                    meta.project = short_project(cwd)
                continue

            msg = entry.get("message")
            if not isinstance(msg, dict):
                continue

            if msg.get("role") == "user" and not meta.title:
                content = msg.get("content")
                if isinstance(content, str) and content.strip():
                    meta.title = short_title(content)
                elif isinstance(content, list):
                    for part in content:
                        if (
                            isinstance(part, dict)
                            and isinstance(part.get("text"), str)
                            and part["text"].strip()
                        ):
                            meta.title = short_title(part["text"])
                            break
                continue

            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue
            inp = int(usage.get("input") or 0)
            cr = int(usage.get("cacheRead") or 0)
            cw = int(usage.get("cacheWrite") or 0)
            out = int(usage.get("output") or 0)
            if inp + cr + cw + out == 0:
                continue

            ekey = str(entry.get("id") or f"{path}:{idx}")
            if ekey in seen_ids:
                continue
            seen_ids.add(ekey)

            model = str(msg.get("model") or "unknown")
            provider = str(msg.get("provider") or "")
            cost_obj = usage.get("cost")
            cost_raw = cost_obj.get("total") if isinstance(cost_obj, dict) else None
            cost = (
                float(cost_raw)
                if isinstance(cost_raw, (int, float)) and cost_raw > 0
                else None
            )
            ts = parse_timestamp(entry.get("timestamp") or msg.get("timestamp"))
            result.records.append(
                UsageRecord(
                    harness=HARNESS,
                    session_id=sid,
                    model=model,
                    timestamp=ts,
                    input_fresh=inp,
                    cache_read=cr,
                    cache_write=cw,
                    output=out,
                    calls=1,
                    local=is_local_model(model, provider),
                    provider=provider,
                    native_cost_usd=cost,
                    dedup_key=ekey,
                )
            )

        result.sessions[(HARNESS, sid)] = meta

    result.statuses.append(
        HarnessStatus(
            harness=HARNESS,
            root=str(sessions_dir),
            present=True,
            files=len(files),
            warnings=warnings,
        )
    )
    return result

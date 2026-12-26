"""Claude Code adapter (~/.claude/projects/**/*.jsonl, including subagents)."""

import json
from datetime import UTC, datetime
from pathlib import Path

from ..model import (
    AdapterResult,
    HarnessStatus,
    SessionMeta,
    UsageRecord,
    is_local_model,
)
from ..store import parse_timestamp, short_project, short_title

_MAX_DT = datetime.max.replace(tzinfo=UTC)


def _extract_fork_parent(entry: dict) -> str:
    parent = entry.get("forkedFrom") or entry.get("parentSessionId")
    if isinstance(parent, dict):
        parent = parent.get("sessionId")
    return parent.strip() if isinstance(parent, str) else ""


def _fork_depth(sid: str, fork_parent: dict[str, str]) -> int:
    depth = 0
    cur = sid
    visited = {cur}
    while (nxt := fork_parent.get(cur)) and nxt not in visited:
        visited.add(nxt)
        cur = nxt
        depth += 1
    return depth


def _owner_rank(owner, fork_parent, first_ts, last_ts):
    is_sub, sid = owner
    return (
        is_sub,
        _fork_depth(sid, fork_parent),
        first_ts.get(sid, _MAX_DT),
        last_ts.get(sid, _MAX_DT),
        sid,
    )


def _extract_user_text(msg: object) -> str:
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        text = content.strip()
        if text.startswith(("<command-name>", "<local-command-")):
            return ""
        return text
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    stripped = text.strip()
                    if not stripped.startswith(("<command-name>", "<local-command-")):
                        return stripped
    return ""


def _decode_project_dir(name: str) -> str:
    if name.startswith("-"):
        return short_project("/" + name.lstrip("-").replace("-", "/"))
    return name


def _iter_relevant(path: Path, is_sub: bool, warnings: list[str]):
    """Yield only JSONL entries needed for usage or session metadata."""
    bad = 0
    found_title = is_sub
    found_cwd = False
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                has_usage = '"usage"' in line
                has_explicit_title = not is_sub and (
                    '"customTitle"' in line or '"summary"' in line
                )
                has_fork_meta = not is_sub and (
                    '"forkedFrom"' in line or '"parentSessionId"' in line
                )
                need_meta = (not found_title or not found_cwd) and (
                    '"type":"user"' in line
                    or '"type": "user"' in line
                    or '"cwd"' in line
                    or '"slug"' in line
                )
                if not (has_usage or has_explicit_title or has_fork_meta or need_meta):
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if not isinstance(entry, dict):
                    continue
                if isinstance(entry.get("cwd"), str) and entry["cwd"]:
                    found_cwd = True
                if (
                    not is_sub
                    and not found_title
                    and (
                        entry.get("customTitle")
                        or entry.get("summary")
                        or (
                            entry.get("type") == "user"
                            and not entry.get("isMeta")
                            and _extract_user_text(entry.get("message"))
                        )
                    )
                ):
                    found_title = True
                yield entry
    except OSError as exc:
        warnings.append(f"{path}: {exc}")
        return
    if bad:
        warnings.append(f"{path}: skipped {bad} malformed JSON line(s)")


def collect_root(harness: str, root: Path, account: str = "") -> AdapterResult:
    """Collect deduplicated Claude Code usage from one config directory."""
    result = AdapterResult()
    projects_dir = root / "projects"
    if not projects_dir.is_dir():
        result.statuses.append(HarnessStatus(harness=harness, root=str(root), present=False))
        return result

    files = sorted(projects_dir.rglob("*.jsonl"))
    warnings: list[str] = []
    seen: dict[str, dict] = {}
    subagent_files: dict[str, set[str]] = {}
    meta_by_sid: dict[str, SessionMeta] = {}
    title_priority: dict[str, int] = {}  # 0=none, 1=slug, 2=user prompt, 3=customTitle/summary
    fork_parent: dict[str, str] = {}
    sess_first_ts: dict[str, datetime] = {}
    sess_last_ts: dict[str, datetime] = {}

    for path in files:
        is_sub = "subagents" in path.parts
        fallback_sid = path.parent.parent.name if is_sub else path.stem
        rel = path.relative_to(projects_dir)
        proj_dir = rel.parts[0] if rel.parts else ""

        for idx, entry in enumerate(_iter_relevant(path, is_sub, warnings)):
            sid = str(entry.get("sessionId") or fallback_sid)
            if is_sub:
                subagent_files.setdefault(sid, set()).add(str(path))
            else:
                parent_sid = _extract_fork_parent(entry)
                if parent_sid and parent_sid != sid:
                    fork_parent.setdefault(sid, parent_sid)
                entry_ts = parse_timestamp(entry.get("timestamp"))
                if entry_ts is not None:
                    if sid not in sess_first_ts or entry_ts < sess_first_ts[sid]:
                        sess_first_ts[sid] = entry_ts
                    if sid not in sess_last_ts or entry_ts > sess_last_ts[sid]:
                        sess_last_ts[sid] = entry_ts

            meta = meta_by_sid.get(sid)
            if meta is None:
                meta = SessionMeta(
                    harness=harness,
                    session_id=sid,
                    project=_decode_project_dir(proj_dir),
                )
                meta_by_sid[sid] = meta

            cwd = entry.get("cwd")
            if isinstance(cwd, str) and cwd and not meta.cwd:
                meta.cwd = cwd
                meta.project = short_project(cwd)

            if not is_sub:
                prio = title_priority.get(sid, 0)
                custom = entry.get("customTitle") or entry.get("summary")
                if isinstance(custom, str) and custom.strip():
                    meta.title = short_title(custom)
                    title_priority[sid] = 3
                elif prio < 2 and entry.get("type") == "user" and not entry.get("isMeta"):
                    text = _extract_user_text(entry.get("message"))
                    if text:
                        meta.title = short_title(text)
                        title_priority[sid] = 2
                elif prio < 1 and isinstance(entry.get("slug"), str) and entry["slug"].strip():
                    meta.title = short_title(entry["slug"])
                    title_priority[sid] = 1

            msg = entry.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue

            inp = int(usage.get("input_tokens") or 0)
            cw = int(usage.get("cache_creation_input_tokens") or 0)
            cr = int(usage.get("cache_read_input_tokens") or 0)
            out = int(usage.get("output_tokens") or 0)
            if inp + cw + cr + out == 0:
                continue

            cc = usage.get("cache_creation")
            cw5 = int(cc.get("ephemeral_5m_input_tokens") or 0) if isinstance(cc, dict) else 0
            cw1h = int(cc.get("ephemeral_1h_input_tokens") or 0) if isinstance(cc, dict) else 0
            od = usage.get("output_tokens_details")
            think = int(od.get("thinking_tokens") or 0) if isinstance(od, dict) else 0
            model = str(msg.get("model") or "unknown")
            ts = parse_timestamp(entry.get("timestamp"))

            mid = msg.get("id")
            rid = entry.get("requestId")
            if mid or rid:
                dkey = f"{mid or ''}|{rid or ''}"
            else:
                uid = entry.get("uuid") or f"{path}:{idx}"
                dkey = f"line|{uid}"

            prev = seen.get(dkey)
            if prev is None:
                seen[dkey] = {
                    "owners": {(is_sub, sid)},
                    "model": model,
                    "ts": ts,
                    "in": inp,
                    "cr": cr,
                    "cw": cw,
                    "cw5": cw5,
                    "cw1h": cw1h,
                    "out": out,
                    "think": min(think, out),
                }
            else:
                prev["owners"].add((is_sub, sid))
                prev["in"] = max(prev["in"], inp)
                prev["cr"] = max(prev["cr"], cr)
                prev["cw"] = max(prev["cw"], cw)
                prev["cw5"] = max(prev["cw5"], cw5)
                prev["cw1h"] = max(prev["cw1h"], cw1h)
                prev["out"] = max(prev["out"], out)
                prev["think"] = min(max(prev["think"], think), prev["out"])
                if ts is not None and (prev["ts"] is None or ts < prev["ts"]):
                    prev["ts"] = ts
                if prev["model"] == "unknown" and model != "unknown":
                    prev["model"] = model

    for sid, paths in subagent_files.items():
        if sid in meta_by_sid:
            meta_by_sid[sid].subagent_count = len(paths)

    for dkey, item in seen.items():
        is_sub, sid = min(
            item["owners"],
            key=lambda owner: _owner_rank(owner, fork_parent, sess_first_ts, sess_last_ts),
        )
        result.records.append(
            UsageRecord(
                harness=harness,
                session_id=sid,
                model=item["model"],
                timestamp=item["ts"],
                input_fresh=item["in"],
                cache_read=item["cr"],
                cache_write=item["cw"],
                cache_write_5m=item["cw5"],
                cache_write_1h=item["cw1h"],
                output=item["out"],
                reasoning=item["think"],
                calls=1,
                subagent=is_sub,
                local=is_local_model(item["model"], "anthropic"),
                provider="anthropic",
                account=account,
                dedup_key=dkey,
            )
        )

    for sid, meta in meta_by_sid.items():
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
    """Collect Claude Code usage across the primary and any extra Omarchy accounts."""
    targets = accounts or [("", home / ".claude")]
    multi = len(targets) > 1
    combined = AdapterResult()
    for acct, root in targets:
        label = f"Claude Code ({acct})" if multi and acct else "Claude Code"
        part = collect_root(label, root, account=acct)
        combined.records.extend(part.records)
        combined.sessions.update(part.sessions)
        combined.statuses.extend(part.statuses)
    return combined

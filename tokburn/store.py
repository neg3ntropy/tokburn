"""Read-only storage helpers: SQLite, JSONL, protobuf wire decoding, timestamps, and paths."""

import json
import math
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

_FRAC_RE = re.compile(r"(\.\d{6})\d+")
_XML_TAG_RE = re.compile(r"<[^>]+>")
_GENERIC_DIRS = frozenset({"r", "src", "app", "work", "repo", "code", "home"})


def parse_timestamp(value: object) -> datetime | None:
    """Parse ISO-8601 strings (incl. nanoseconds) or Unix epoch s/ms into UTC datetime."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value <= 0:
            return None
        secs = value / 1000.0 if value > 1e12 else float(value)
        try:
            dt = datetime.fromtimestamp(secs, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
        return dt if dt.year >= 2000 else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    text = _FRAC_RE.sub(r"\1", text)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    else:
        dt = dt.astimezone(UTC)
    return dt if dt.year >= 2000 else None


def open_sqlite_ro(path: Path) -> sqlite3.Connection:
    """Open a SQLite database strictly read-only, tolerating active WAL writers."""
    encoded = quote(str(path), safe="/:")
    try:
        con = sqlite3.connect(f"file:{encoded}?mode=ro", uri=True, timeout=5.0)
        con.execute("PRAGMA busy_timeout = 5000")
        con.execute("PRAGMA query_only = ON")
        return con
    except sqlite3.OperationalError:
        con = sqlite3.connect(f"file:{encoded}?mode=ro&immutable=1", uri=True, timeout=5.0)
        con.execute("PRAGMA query_only = ON")
        return con


def read_jsonl(path, warnings, *, needles=()):
    """Yield parsed JSON objects from a JSONL file, recording a single warning on bad lines."""
    bad = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                if needles and not any(n in line for n in needles):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError as exc:
        warnings.append(f"{path}: {exc}")
        return
    if bad:
        warnings.append(f"{path}: skipped {bad} malformed JSON line(s)")


def decode_proto_fields(buf: bytes) -> list[tuple[int, int, int | bytes]]:
    """Decode top-level protobuf wire fields as (field_number, wire_type, value)."""
    i = 0
    n = len(buf)
    fields: list[tuple[int, int, int | bytes]] = []
    while i < n:
        tag, i = _read_varint(buf, i, n)
        if tag is None:
            return []
        field_num = tag >> 3
        wire = tag & 7
        if field_num == 0:
            return []
        if wire == 0:
            val, i = _read_varint(buf, i, n)
            if val is None:
                return []
            fields.append((field_num, wire, val))
        elif wire == 1:
            if i + 8 > n:
                return []
            fields.append((field_num, wire, buf[i : i + 8]))
            i += 8
        elif wire == 2:
            length, i = _read_varint(buf, i, n)
            if length is None or i + length > n:
                return []
            fields.append((field_num, wire, buf[i : i + length]))
            i += length
        elif wire == 5:
            if i + 4 > n:
                return []
            fields.append((field_num, wire, buf[i : i + 4]))
            i += 4
        else:
            return []
    return fields


def _read_varint(buf: bytes, i: int, n: int) -> tuple[int | None, int]:
    result = 0
    shift = 0
    while i < n:
        byte = buf[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, i
        shift += 7
        if shift > 63:
            return None, i
    return None, i


def resolve_root(node_id: str, parent_map: dict[str, str]) -> str:
    """Follow parent_map to the root user-facing session ID, stopping on cycles."""
    cur = node_id
    seen: set[str] = {cur}
    while True:
        parent = parent_map.get(cur, "")
        if not parent or parent in seen:
            return cur
        seen.add(parent)
        cur = parent


def short_project(cwd: str) -> str:
    """Turn a directory path or file:// URI into a compact project label."""
    if not cwd:
        return ""
    raw = cwd.strip()
    if raw.startswith("file://"):
        raw = unquote(urlparse(raw).path)
    parts = [p for p in raw.rstrip("/").split("/") if p]
    if not parts:
        return ""
    if len(parts) >= 2 and parts[-1].lower() in _GENERIC_DIRS:
        return f"{parts[-2]}/{parts[-1]}"
    return parts[-1]


def normalize_workspace(cwd: str, *, home: Path | None = None) -> str:
    """Normalize a workspace CWD/URI to a canonical repo-root path relative to ~."""
    if not cwd or not cwd.strip():
        return ""
    raw = cwd.strip()
    if raw.startswith("file://"):
        raw = unquote(urlparse(raw).path)
    if not raw:
        return ""

    path = Path(raw)
    base_home = (home or Path.home()).resolve()
    if path.exists():
        path = path.resolve()
        cur = path
        while True:
            if (cur / ".git").exists():
                path = cur
                break
            if cur == base_home or cur.parent == cur:
                break
            cur = cur.parent

    if path == base_home:
        return "~"
    try:
        rel = path.relative_to(base_home)
        return f"~/{rel.as_posix()}"
    except ValueError:
        return path.as_posix()


def short_title(text: str, limit: int = 52) -> str:
    """Normalize whitespace and strip XML wrapper tags into a one-line session title."""
    cleaned = _XML_TAG_RE.sub(" ", text or "")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"

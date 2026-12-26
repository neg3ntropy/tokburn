"""Harness adapter registry, Omarchy multi-account discovery, and telemetry checks."""

import json
import os
from pathlib import Path

from ..model import AdapterResult, HarnessStatus
from . import antigravity, claude, cline, codex, copilot, grok, hermes, pi

__all__ = [
    "antigravity",
    "claude",
    "cline",
    "codex",
    "collect_all",
    "copilot",
    "discover_omarchy_accounts",
    "grok",
    "hermes",
    "pi",
]


def discover_omarchy_accounts(home: Path, provider: str) -> list[tuple[str, Path]]:
    """Return [(account_id, config_root), ...] from Omarchy's account registry, or default."""
    default_root = home / f".{provider}"
    xdg_state = os.environ.get("XDG_STATE_HOME", "") if home == Path.home() else ""
    state_root = Path(xdg_state) if xdg_state else (home / ".local" / "state")
    accounts_root = state_root / "omarchy" / "agents" / "accounts"
    registry = accounts_root / f"{provider}.json"
    if not registry.is_file():
        return [("", default_root)]

    try:
        data = json.loads(registry.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [("", default_root)]

    accounts = data.get("accounts") if isinstance(data, dict) else None
    if not isinstance(accounts, list) or not accounts:
        return [("", default_root)]

    seated = data.get("seated") if provider == "claude" else ""
    out: list[tuple[str, Path]] = []
    seen_paths: set[Path] = set()
    for acct in accounts:
        if not isinstance(acct, dict) or not isinstance(acct.get("id"), str) or not acct["id"]:
            continue
        aid = acct["id"]
        if provider == "claude":
            if aid == seated:
                path = default_root
            elif acct.get("primary") is True:
                path = accounts_root / "claude" / ".primary"
            elif isinstance(acct.get("home"), str) and acct["home"]:
                path = Path(acct["home"])
            else:
                path = default_root
        else:
            if acct.get("primary") is True:
                path = default_root
            elif isinstance(acct.get("home"), str) and acct["home"]:
                path = Path(acct["home"])
            else:
                path = default_root
        if path not in seen_paths:
            seen_paths.add(path)
            out.append((aid, path))
    return out or [("", default_root)]


def _cursor_status(home: Path) -> HarnessStatus | None:
    cursor_dir = home / ".cursor"
    if not cursor_dir.is_dir():
        return None
    return HarnessStatus(
        harness="Cursor",
        root=str(cursor_dir),
        present=True,
        kind="no-telemetry",
        note="installed, but local transcripts do not record token usage",
    )


def collect_all(home: Path | None = None) -> AdapterResult:
    """Collect normalized, deduplicated usage across every installed harness."""
    root = home or Path.home()
    combined = AdapterResult()
    parts = [
        claude.collect(root, discover_omarchy_accounts(root, "claude")),
        antigravity.collect(root),
        grok.collect(root, discover_omarchy_accounts(root, "grok")),
        copilot.collect(root),
        codex.collect(root, discover_omarchy_accounts(root, "codex")),
        hermes.collect(root),
        cline.collect(root),
        pi.collect(root),
    ]
    for part in parts:
        combined.records.extend(part.records)
        combined.sessions.update(part.sessions)
        combined.statuses.extend(part.statuses)
    cursor = _cursor_status(root)
    if cursor is not None:
        combined.statuses.append(cursor)
    return combined

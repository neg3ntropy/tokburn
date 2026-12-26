"""Synthetic fixture builders for every harness supported by tokburn."""

import json
import os
import sqlite3
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKBURN_BIN = os.environ.get("TOKBURN") or str(ROOT / "bin" / "tokburn")


def run_cli(*args: str, home: Path | None = None, env_extra: dict[str, str] | None = None):
    """Execute tokburn via TOKBURN_BIN (traced under tests/run)."""
    env = os.environ.copy()
    env.pop("JSON", None)
    env.pop("XDG_STATE_HOME", None)
    if home is not None:
        env["TOKBURN_HOME"] = str(home)
        env["HOME"] = str(home)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [TOKBURN_BIN, *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def enc_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def enc_field_varint(field_num: int, val: int) -> bytes:
    return enc_varint((field_num << 3) | 0) + enc_varint(val)


def enc_field_bytes(field_num: int, data: bytes) -> bytes:
    return enc_varint((field_num << 3) | 2) + enc_varint(len(data)) + data


def enc_agy_step_metadata(
    *,
    inp: int,
    out: int,
    cr: int = 0,
    cw: int = 0,
    think: int = 0,
    rid: str = "",
    ts_sec: int = 0,
) -> bytes:
    """Build a protobuf blob matching Antigravity steps.metadata field layout."""
    buf = bytearray()
    if ts_sec:
        buf += enc_field_bytes(1, enc_field_varint(1, ts_sec))
    usage = bytearray()
    if inp:
        usage += enc_field_varint(2, inp)
    if out:
        usage += enc_field_varint(3, out)
    if cw:
        usage += enc_field_varint(4, cw)
    if cr:
        usage += enc_field_varint(5, cr)
    if rid:
        usage += enc_field_bytes(7, rid.encode("ascii"))
    if think:
        usage += enc_field_varint(9, think)
        usage += enc_field_varint(10, max(0, out - think))
    buf += enc_field_bytes(9, bytes(usage))
    return bytes(buf)


def write_jsonl(path: Path, lines: list[dict | str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for item in lines:
            fh.write(item if isinstance(item, str) else json.dumps(item))
            fh.write("\n")
    return path


def seed_claude(home: Path, root: Path | None = None) -> Path:
    """Create Claude Code fixture: multi-block dedup, cross-file fork, subagent, 1h/5m CW."""
    base = root or (home / ".claude")
    proj = base / "projects" / "-home-dev-acme-r"
    sid = "sess-claude-1"
    write_jsonl(
        proj / f"{sid}.jsonl",
        [
            {
                "type": "user",
                "isMeta": True,
                "sessionId": sid,
                "cwd": "/home/dev/acme/r",
                "message": {"content": "<local-command-caveat>ignored</local-command-caveat>"},
            },
            {
                "type": "user",
                "sessionId": sid,
                "message": {"content": "<command-name>/clear</command-name>"},
            },
            {
                "type": "user",
                "sessionId": sid,
                "message": {"content": [{"type": "text", "text": "Fix billing pipeline"}]},
            },
            # Two content-block lines with DIFFERENT uuid but SAME (message.id, requestId)
            {
                "uuid": "u-1",
                "sessionId": sid,
                "requestId": "req-1",
                "timestamp": "2026-12-10T10:00:00.000Z",
                "message": {
                    "id": "msg-1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 100,
                        "cache_read_input_tokens": 5000,
                        "cache_creation_input_tokens": 1000,
                        "output_tokens": 200,
                        "output_tokens_details": {"thinking_tokens": 80},
                        "cache_creation": {
                            "ephemeral_5m_input_tokens": 200,
                            "ephemeral_1h_input_tokens": 800,
                        },
                    },
                },
            },
            {
                "uuid": "u-2",
                "sessionId": sid,
                "requestId": "req-1",
                "timestamp": "2026-12-10T10:00:00.500Z",
                "message": {
                    "id": "msg-1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 100,
                        "cache_read_input_tokens": 5000,
                        "cache_creation_input_tokens": 1000,
                        "output_tokens": 250,
                        "output_tokens_details": {"thinking_tokens": 90},
                        "cache_creation": {
                            "ephemeral_5m_input_tokens": 200,
                            "ephemeral_1h_input_tokens": 800,
                        },
                    },
                },
            },
            # 0-token synthetic error placeholder (must be ignored)
            {
                "uuid": "u-err",
                "sessionId": sid,
                "requestId": "req-err",
                "timestamp": "2026-12-10T10:01:00.000Z",
                "message": {
                    "id": "msg-err",
                    "model": "<synthetic>",
                    "usage": {"input_tokens": 0, "output_tokens": 0},
                },
            },
        ],
    )
    # Forked copy duplicating req-1 across files
    write_jsonl(
        proj / "sess-claude-fork.jsonl",
        [
            {
                "uuid": "u-fork",
                "sessionId": "sess-claude-fork",
                "requestId": "req-1",
                "slug": "fork-slug",
                "timestamp": "2026-12-10T10:00:00.500Z",
                "message": {
                    "id": "msg-1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 100,
                        "cache_read_input_tokens": 5000,
                        "cache_creation_input_tokens": 1000,
                        "output_tokens": 250,
                    },
                },
            },
        ],
    )
    # Subagent rolled into sess-claude-1
    write_jsonl(
        proj / sid / "subagents" / "agent-sub1.jsonl",
        [
            {
                "uuid": "u-sub",
                "sessionId": sid,
                "requestId": "req-sub1",
                "timestamp": "2026-12-10T10:05:00.000Z",
                "message": {
                    "id": "msg-sub1",
                    "model": "claude-haiku-5-5",
                    "usage": {
                        "input_tokens": 50,
                        "cache_read_input_tokens": 1000,
                        "cache_creation_input_tokens": 0,
                        "output_tokens": 100,
                    },
                },
            },
        ],
    )
    return base


def seed_antigravity(home: Path) -> None:
    """Create Antigravity CLI (with subagent + DB-only step) and App fixtures."""
    cli = home / ".gemini" / "antigravity-cli"
    (cli / "conversations").mkdir(parents=True)
    con = sqlite3.connect(cli / "conversation_summaries.db")
    con.execute(
        "CREATE TABLE conversation_summaries "
        "(conversation_id TEXT, title TEXT, preview TEXT, workspace_uris TEXT, "
        "parent_conversation_id TEXT)"
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
        ("conv-root", "Audit tokens", "", '["file:///home/dev/tokburn"]', ""),
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
        ("conv-sub", "Subagent", "", "", "conv-root"),
    )
    con.commit()
    con.close()

    # Root conversation DB + transcript
    con = sqlite3.connect(cli / "conversations" / "conv-root.db")
    con.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, metadata BLOB)")
    con.execute(
        "INSERT INTO steps VALUES (1, 15, ?)",
        (enc_agy_step_metadata(inp=1000, out=300, cr=5000, think=180, rid="rid-1"),),
    )
    con.execute(
        "INSERT INTO steps VALUES (2, 23, ?)",
        (enc_agy_step_metadata(inp=200, out=50, cr=6000, think=20, rid="rid-2"),),
    )
    con.commit()
    con.close()

    write_jsonl(
        cli / "brain" / "conv-root" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-12T12:00:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 1000,
                "cache_read_tokens": 5000,
                "output_tokens": 300,
            },
            # CHECKPOINT without model inherits gemini-4-neon-high
            {
                "step_index": 2,
                "type": "CHECKPOINT",
                "created_at": "2026-12-12T12:05:00Z",
                "input_tokens": 200,
                "cache_read_tokens": 6000,
                "output_tokens": 50,
            },
        ],
    )

    # Subagent conversation (DB-only, rolls into conv-root)
    con = sqlite3.connect(cli / "conversations" / "conv-sub.db")
    con.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, metadata BLOB)")
    con.execute(
        "INSERT INTO steps VALUES (1, 15, ?)",
        (
            enc_agy_step_metadata(
                inp=400, out=100, cr=800, think=40, rid="rid-sub", ts_sec=1797077400
            ),
        ),
    )
    con.commit()
    con.close()

    # Separate Antigravity App conversation
    app = home / ".gemini" / "antigravity"
    (app / "conversations").mkdir(parents=True)
    write_jsonl(
        app / "brain" / "conv-app" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-09T22:00:00Z",
                "model": "gemini-4-hydrogen-high",
                "input_tokens": 500,
                "cache_read_tokens": 1500,
                "output_tokens": 120,
            },
        ],
    )


def seed_grok(home: Path, root: Path | None = None) -> Path:
    """Create Grok CLI fixture with forked-turn duplication."""
    base = root or (home / ".grok")
    s1 = base / "sessions" / "%2Fhome%2Fdev%2Fwcard" / "01a1-parent"
    s2 = base / "sessions" / "%2Fhome%2Fdev%2Fwcard" / "01a2-fork"
    s1.mkdir(parents=True)
    s2.mkdir(parents=True)

    turn1 = {
        "turnNumber": 1,
        "endedAt": "2026-11-10T10:00:00.123456789+00:00",
        "inputTokens": 10000,
        "cachedReadTokens": 8000,
        "cacheCreationTokens": 0,
        "outputTokens": 500,
        "reasoningTokens": 300,
        "totalTokens": 10500,
        "modelCalls": 3,
        "costUsdTicks": 500_000_000,
        "modelUsage": {
            "grok-4.7-build": {
                "inputTokens": 10000,
                "cachedReadTokens": 8000,
                "cacheCreationTokens": 0,
                "outputTokens": 500,
                "reasoningTokens": 300,
                "modelCalls": 3,
                "costUsdTicks": 500_000_000,
            }
        },
    }
    turn2 = {
        "turnNumber": 2,
        "endedAt": "2026-11-10T10:05:00.000000000+00:00",
        "inputTokens": 4000,
        "cachedReadTokens": 3000,
        "cacheCreationTokens": 0,
        "outputTokens": 200,
        "reasoningTokens": 100,
        "totalTokens": 4200,
        "modelCalls": 2,
        "costUsdTicks": 200_000_000,
        "modelUsage": {
            "grok-4.7-build": {
                "inputTokens": 4000,
                "cachedReadTokens": 3000,
                "cacheCreationTokens": 0,
                "outputTokens": 200,
                "reasoningTokens": 100,
                "modelCalls": 2,
                "costUsdTicks": 200_000_000,
            }
        },
    }
    (s1 / "summary.json").write_text(
        json.dumps({"info": {"cwd": "/home/dev/wcard"}, "session_summary": "Parent task"}),
        encoding="utf-8",
    )
    (s1 / "usage.json").write_text(
        json.dumps(
            {
                "sessionId": "01a1-parent",
                "updatedAt": turn1["endedAt"],
                "session": turn1,
                "turns": [turn1],
            }
        ),
        encoding="utf-8",
    )
    (s2 / "summary.json").write_text(
        json.dumps(
            {
                "info": {"cwd": "/home/dev/wcard"},
                "parent_session_id": "01a1-parent",
                "fork_parent_prompt_id": "prompt-1",
            }
        ),
        encoding="utf-8",
    )
    # Child copies turn1 verbatim and adds turn2
    (s2 / "usage.json").write_text(
        json.dumps(
            {
                "sessionId": "01a2-fork",
                "updatedAt": turn2["endedAt"],
                "session": turn2,
                "turns": [turn1, turn2],
            }
        ),
        encoding="utf-8",
    )
    return base


def seed_copilot(home: Path) -> Path:
    db = home / ".copilot" / "session-store.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sessions (id TEXT, cwd TEXT, repository TEXT, summary TEXT)")
    con.execute(
        "CREATE TABLE assistant_usage_events ("
        "id INTEGER, session_id TEXT, agent_id TEXT, parent_tool_call_id TEXT, model TEXT, "
        "input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, "
        "cache_write_tokens INTEGER, reasoning_tokens INTEGER, created_at TEXT, event_id TEXT)"
    )
    con.execute(
        "INSERT INTO sessions VALUES ('cop-1', '/home/dev/wcard', 'org/wcard', 'Copilot task')"
    )
    # Cloud event: input_tokens (10000) == fresh (500) + cache_read (9000) + cache_write (500)
    con.execute(
        "INSERT INTO assistant_usage_events VALUES "
        "(1, 'cop-1', NULL, NULL, 'claude-opus-5.6', 10000, 400, 9000, 500, 100, "
        "'2026-12-11T08:00:00Z', 'ev-1')"
    )
    # Local ollama event + subagent
    con.execute(
        "INSERT INTO assistant_usage_events VALUES "
        "(2, 'cop-1', 'sub-1', 'tc-1', 'qwen4:35b-a3b', 5000, 200, 4000, 0, 0, "
        "'2026-12-11T08:01:00Z', 'ev-2')"
    )
    con.commit()
    con.close()
    return db


def seed_codex(home: Path, root: Path | None = None) -> Path:
    base = root or (home / ".codex")
    sdir = base / "sessions" / "2026" / "12" / "15"
    sdir.mkdir(parents=True)
    con = sqlite3.connect(base / "state_5.sqlite")
    con.execute(
        "CREATE TABLE threads (id TEXT, title TEXT, cwd TEXT, attached_thread_parent_id TEXT)"
    )
    con.execute(
        "CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT)"
    )
    con.execute("INSERT INTO threads VALUES ('cx-1', 'Codex work', '/home/dev/acme/r', NULL)")
    con.execute("INSERT INTO threads VALUES ('cx-child', 'Sub', '/home/dev/acme/r', NULL)")
    con.execute("INSERT INTO thread_spawn_edges VALUES ('cx-1', 'cx-child')")
    con.commit()
    con.close()

    write_jsonl(
        sdir / "rollout-cx-1.jsonl",
        [
            {"type": "session_meta", "payload": {"id": "cx-1", "cwd": "/home/dev/acme/r"}},
            {"type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
            {
                "timestamp": "2026-12-15T12:00:00Z",
                "type": "token_usage_record",
                "payload": {
                    "response_id": "resp-1",
                    "model": "gpt-6.3-astra",
                    "usage": {
                        "input_tokens": 20000,
                        "cached_input_tokens": 18000,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 300,
                        "reasoning_output_tokens": 120,
                    },
                },
            },
        ],
    )
    # Child thread using legacy token_count fallback (no token_usage_record)
    write_jsonl(
        sdir / "rollout-cx-child.jsonl",
        [
            {"type": "session_meta", "payload": {"id": "cx-child"}},
            {"type": "turn_context", "payload": {"model": "gpt-6.2-sol"}},
            {
                "timestamp": "2026-12-15T12:05:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 3000,
                            "cached_input_tokens": 2000,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 100,
                            "reasoning_output_tokens": 30,
                        },
                        "last_token_usage": {
                            "input_tokens": 3000,
                            "cached_input_tokens": 2000,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 100,
                            "reasoning_output_tokens": 30,
                        },
                    },
                },
            },
            # Repeated identical snapshot (must be skipped)
            {
                "timestamp": "2026-12-15T12:05:01Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 3000,
                            "cached_input_tokens": 2000,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 100,
                            "reasoning_output_tokens": 30,
                        },
                        "last_token_usage": {
                            "input_tokens": 3000,
                            "cached_input_tokens": 2000,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 100,
                            "reasoning_output_tokens": 30,
                        },
                    },
                },
            },
        ],
    )
    return base


def _create_hermes_db(db_path: Path, sid: str, inp: int, cr: int, out: int, ts: float) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE sessions (id TEXT, title TEXT, cwd TEXT, parent_session_id TEXT, "
        "started_at REAL, ended_at REAL, last_activity_at REAL)"
    )
    con.execute(
        "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, "
        "billing_mode TEXT, task TEXT, api_call_count INTEGER, input_tokens INTEGER, "
        "output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, "
        "reasoning_tokens INTEGER, estimated_cost_usd REAL, actual_cost_usd REAL, "
        "first_seen REAL, last_seen REAL)"
    )
    con.execute(
        "INSERT INTO sessions VALUES (?, 'Hermes chat', '/home/dev/app', NULL, ?, ?, ?)",
        (sid, ts, ts, ts),
    )
    con.execute(
        "INSERT INTO session_model_usage VALUES "
        "(?, 'qwen4:35b-a3b', 'custom', '', '', 5, ?, ?, ?, 0, 0, 0.0, NULL, ?, ?)",
        (sid, inp, out, cr, ts, ts),
    )
    con.execute(
        "INSERT INTO session_model_usage VALUES "
        "(?, 'qwen4:35b-a3b', 'custom', '', 'title_generation', 1, 100, 20, 0, 0, 0, 0.0, NULL, ?, ?)",
        (sid, ts, ts),
    )
    con.commit()
    con.close()


def seed_hermes(home: Path) -> None:
    _create_hermes_db(home / ".hermes" / "state.db", "hm-main", 1000, 5000, 200, 1797600000.0)
    _create_hermes_db(
        home / ".hermes" / "profiles" / "dangerzone" / "state.db",
        "hm-dz",
        500,
        2500,
        100,
        1797610000.0,
    )


def seed_cline(home: Path) -> None:
    db_dir = home / ".cline" / "data" / "db"
    db_dir.mkdir(parents=True)
    scon = sqlite3.connect(db_dir / "sessions.db")
    scon.execute(
        "CREATE TABLE sessions (session_id TEXT, provider TEXT, model TEXT, cwd TEXT, "
        "prompt TEXT, parent_session_id TEXT, is_subagent INTEGER)"
    )
    scon.execute(
        "INSERT INTO sessions VALUES ('cl-1', 'ollama', 'qwen4:35b-a3b', '/home/dev/joker', "
        "'<user_input>Run tests</user_input>', NULL, 0)"
    )
    scon.execute(
        "INSERT INTO sessions VALUES ('cl-sub', 'ollama', 'qwen4:35b-a3b', '/home/dev/joker', "
        "'sub', 'cl-1', 1)"
    )
    scon.commit()
    scon.close()

    econ = sqlite3.connect(db_dir / "hub-events-hub-production.db")
    econ.execute(
        "CREATE TABLE hub_events (sequence INTEGER, event TEXT, session_id TEXT, "
        "envelope_json TEXT, created_at INTEGER)"
    )
    env1 = {
        "eventId": "ce-1",
        "timestamp": 1797019141071,
        "payload": {
            "sessionId": "cl-1",
            "delta": {
                "inputTokens": 1000,
                "outputTokens": 100,
                "cacheReadTokens": 0,
                "cacheWriteTokens": 0,
            },
        },
    }
    env2 = {
        "eventId": "ce-2",
        "timestamp": 1797019150000,
        "payload": {
            "sessionId": "cl-sub",
            "delta": {
                "inputTokens": 500,
                "outputTokens": 50,
                "cacheReadTokens": 0,
                "cacheWriteTokens": 0,
            },
        },
    }
    econ.execute(
        "INSERT INTO hub_events VALUES (1, 'usage.updated', 'cl-1', ?, 1797019141071)",
        (json.dumps(env1),),
    )
    econ.execute(
        "INSERT INTO hub_events VALUES (2, 'usage.updated', 'cl-sub', ?, 1797019150000)",
        (json.dumps(env2),),
    )
    econ.commit()
    econ.close()


def seed_pi(home: Path) -> None:
    write_jsonl(
        home / ".pi" / "agent" / "sessions" / "pi-sess-1.jsonl",
        [
            {"type": "session", "id": "pi-1", "cwd": "/home/dev/piapp"},
            {"type": "message", "message": {"role": "user", "content": "Build parser"}},
            {
                "id": "pe-1",
                "timestamp": "2026-12-20T15:00:00Z",
                "message": {
                    "role": "assistant",
                    "model": "claude-sonnet-5-6",
                    "provider": "anthropic",
                    "usage": {
                        "input": 300,
                        "cacheRead": 1200,
                        "cacheWrite": 100,
                        "output": 80,
                        "cost": {"total": 0.012},
                    },
                },
            },
        ],
    )


def seed_all(home: Path) -> None:
    seed_claude(home)
    seed_antigravity(home)
    seed_grok(home)
    seed_copilot(home)
    seed_codex(home)
    seed_hermes(home)
    seed_cline(home)
    seed_pi(home)
    (home / ".cursor").mkdir(parents=True, exist_ok=True)

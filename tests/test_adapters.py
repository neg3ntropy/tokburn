"""Adapter tests covering every harness, dedup, subagent roll-up, and fault paths."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fixture
from tokburn import adapters
from tokburn.adapters import antigravity, claude, cline, codex, copilot, grok, hermes, pi


class TestAdapters(unittest.TestCase):
    def test_all_adapters_on_full_fixture(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            fixture.seed_all(home)
            res = adapters.collect_all(home)
            by_h: dict[str, int] = {}
            for rec in res.records:
                by_h[rec.harness] = by_h.get(rec.harness, 0) + rec.total

            # Claude: req-1 deduped across 2 blocks + 1 fork (100+5000+1000+250=6350)
            #       + subagent req-sub1 (50+1000+0+100=1150) = 7500, rolled to sess-claude-1
            self.assertEqual(by_h["Claude Code"], 7500)
            self.assertEqual(res.sessions[("Claude Code", "sess-claude-1")].subagent_count, 1)
            self.assertEqual(
                res.sessions[("Claude Code", "sess-claude-1")].title, "Fix billing pipeline"
            )

            # Antigravity CLI: root step1 (6300) + checkpoint step2 (6250) + subagent (1300) = 13850
            self.assertEqual(by_h["Antigravity CLI"], 13850)
            self.assertEqual(res.sessions[("Antigravity CLI", "conv-root")].subagent_count, 1)
            # Antigravity App: separate row (500+1500+120=2120)
            self.assertEqual(by_h["Antigravity App"], 2120)

            # Grok CLI: turn1 deduped once (10500) + turn2 (4200) = 14700
            self.assertEqual(by_h["Grok CLI"], 14700)

            # Copilot: input already includes cache -> (10000+400) + (5000+200) = 15600
            self.assertEqual(by_h["GitHub Copilot"], 15600)
            self.assertEqual(res.sessions[("GitHub Copilot", "cop-1")].subagent_count, 1)

            # Codex: cx-1 (20300) + cx-child legacy token_count rolled into cx-1 (3100) = 23400
            self.assertEqual(by_h["Codex"], 23400)
            self.assertEqual(res.sessions[("Codex", "cx-1")].subagent_count, 1)

            # Hermes: default (6200+120=6320) & dangerzone (3100+120=3220) kept separate
            self.assertEqual(by_h["Hermes (default)"], 6320)
            self.assertEqual(by_h["Hermes (dangerzone)"], 3220)

            # Cline: cl-1 (1100) + cl-sub rolled into cl-1 (550) = 1650
            self.assertEqual(by_h["Cline"], 1650)
            self.assertEqual(res.sessions[("Cline", "cl-1")].subagent_count, 1)

            # Pi: 300+1200+100+80 = 1680
            self.assertEqual(by_h["Pi"], 1680)

            # Cursor reported as no-telemetry
            cursor = [s for s in res.statuses if s.harness == "Cursor"]
            self.assertEqual(len(cursor), 1)
            self.assertEqual(cursor[0].kind, "no-telemetry")

    def test_empty_home_reports_missing_statuses(self):
        with tempfile.TemporaryDirectory() as td:
            res = adapters.collect_all(Path(td))
            self.assertEqual(res.records, [])
            self.assertTrue(all(not st.present for st in res.statuses))

    def test_omarchy_multi_account_discovery(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            state = home / ".local" / "state" / "omarchy" / "agents" / "accounts"
            state.mkdir(parents=True)

            # Invalid JSON falls back to default
            (state / "codex.json").write_text("{bad", encoding="utf-8")
            self.assertEqual(
                adapters.discover_omarchy_accounts(home, "codex"), [("", home / ".codex")]
            )

            # Empty accounts list falls back to default
            (state / "codex.json").write_text(json.dumps({"accounts": []}), encoding="utf-8")
            self.assertEqual(
                adapters.discover_omarchy_accounts(home, "codex"), [("", home / ".codex")]
            )

            # Claude multi-account (seated, primary, custom home, implicit default, invalid item)
            alt_claude = home / "claude-work"
            fixture.seed_claude(home, root=home / ".claude")
            fixture.seed_claude(home, root=alt_claude)
            (state / "claude.json").write_text(
                json.dumps(
                    {
                        "seated": "work",
                        "accounts": [
                            "bad-entry",
                            {"id": "main", "primary": True},
                            {"id": "work", "home": str(alt_claude)},
                            {"id": "extra", "home": str(alt_claude)},
                            {"id": "fallback"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            accts = adapters.discover_omarchy_accounts(home, "claude")
            self.assertEqual(len(accts), 3)
            res_c = claude.collect(home, accts)
            self.assertTrue(any("(" in st.harness for st in res_c.statuses))

            # Grok multi-account (primary + custom home + fallback)
            alt_grok = home / "grok-work"
            fixture.seed_grok(home, root=home / ".grok")
            fixture.seed_grok(home, root=alt_grok)
            (state / "grok.json").write_text(
                json.dumps(
                    {
                        "accounts": [
                            {"id": "main", "primary": True},
                            {"id": "work", "home": str(alt_grok)},
                            {"id": "dup-default"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(
                "os.environ", {"XDG_STATE_HOME": str(home / ".local" / "state")}
            ):
                g_accts = adapters.discover_omarchy_accounts(home, "grok")
            self.assertEqual(len(g_accts), 2)
            res_g = grok.collect(home, g_accts)
            self.assertTrue(any("Grok CLI (work)" == st.harness for st in res_g.statuses))

            # Codex multi-account
            res_x = codex.collect(home, [("main", home / ".codex"), ("work", home / "cx2")])
            self.assertEqual(len(res_x.statuses), 2)

    def test_claude_edge_cases(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            proj = home / ".claude" / "projects" / "plain_proj"
            fixture.write_jsonl(
                proj / "s1.jsonl",
                [
                    "",
                    '["usage"]',
                    '{"usage": bad',
                    {"type": "attachment", "sessionId": "s1"},
                    {"sessionId": "s2", "customTitle": "Early title"},
                    {"type": "user", "sessionId": "s1", "message": "not-a-dict"},
                    {"type": "user", "sessionId": "s1", "message": {"content": []}},
                    {
                        "type": "user",
                        "sessionId": "s1",
                        "message": {"content": "Hello prompt"},
                    },
                    {"sessionId": "s1", "slug": "my-slug"},
                    {"sessionId": "s1", "customTitle": "Renamed"},
                    # Usage without msg.id or requestId, plus update filling ts/model
                    {
                        "sessionId": "s1",
                        "uuid": "x1",
                        "message": {"usage": {"input_tokens": 5}},
                    },
                    {
                        "sessionId": "s1",
                        "uuid": "x1",
                        "timestamp": "2026-12-10T00:00:00Z",
                        "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 10}},
                    },
                ],
            )
            # Unreadable file warning
            bad_path = proj / "unreadable.jsonl"
            bad_path.write_text("{}", encoding="utf-8")
            bad_path.chmod(0)
            try:
                res = claude.collect(home)
            finally:
                bad_path.chmod(0o600)
            self.assertEqual(len(res.records), 1)
            self.assertEqual(res.records[0].input_fresh, 10)
            self.assertEqual(res.sessions[("Claude Code", "s1")].title, "Renamed")
            self.assertGreaterEqual(len(res.statuses[0].warnings), 1)

    def test_antigravity_edge_cases(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cli = home / ".gemini" / "antigravity-cli"
            (cli / "conversations").mkdir(parents=True)

            # Corrupt summaries DB triggers warning
            (cli / "conversation_summaries.db").write_text("not sqlite", encoding="utf-8")
            # Corrupt conversation DB triggers warning
            (cli / "conversations" / "bad.db").write_text("not sqlite", encoding="utf-8")

            # Valid conversation with malformed blobs, zero-token step, duplicate rid
            con = sqlite3.connect(cli / "conversations" / "c1.db")
            con.execute("CREATE TABLE steps (idx INTEGER, metadata BLOB)")
            con.execute("INSERT INTO steps VALUES (0, NULL)")
            con.execute("INSERT INTO steps VALUES (1, ?)", (b"\x00",))  # invalid proto
            con.execute("INSERT INTO steps VALUES (2, ?)", (fixture.enc_field_varint(2, 1),))
            con.execute(
                "INSERT INTO steps VALUES (3, ?)", (fixture.enc_field_bytes(9, b"\x00"),)
            )
            con.execute("INSERT INTO steps VALUES (4, ?)", (fixture.enc_field_bytes(9, b""),))
            con.execute(
                "INSERT INTO steps VALUES (6, ?)",
                (fixture.enc_field_bytes(9, fixture.enc_field_varint(2, 0)),),
            )
            con.execute(
                "INSERT INTO steps VALUES (5, ?)",
                (fixture.enc_agy_step_metadata(inp=100, out=20, rid="dup-rid"),),
            )
            con.commit()
            con.close()

            fixture.write_jsonl(
                cli / "brain" / "c1" / ".system_generated" / "logs" / "transcript.jsonl",
                [
                    {"step_index": 0, "type": "USER_INPUT", "model": "claude-opus"},
                    {"step_index": 1, "input_tokens": 0, "output_tokens": 0},
                    {
                        "step_index": 5,
                        "model": "gpt-6",
                        "input_tokens": 100,
                        "output_tokens": 20,
                    },
                    {
                        "step_index": 5,
                        "model": "gpt-6",
                        "input_tokens": 100,
                        "output_tokens": 20,
                    },
                ],
            )
            # Duplicate rid in App DB-only conv should be deduped globally
            app = home / ".gemini" / "antigravity"
            (app / "conversations").mkdir(parents=True)
            con2 = sqlite3.connect(app / "conversations" / "c2.db")
            con2.execute("CREATE TABLE steps (idx INTEGER, metadata BLOB)")
            con2.execute(
                "INSERT INTO steps VALUES (1, ?)",
                (fixture.enc_agy_step_metadata(inp=100, out=20, rid="dup-rid"),),
            )
            con2.commit()
            con2.close()

            # Valid summaries DB on App with non-JSON workspace_uris & orphan child
            scon = sqlite3.connect(app / "conversation_summaries.db")
            scon.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT, title TEXT, preview TEXT, workspace_uris TEXT, "
                "parent_conversation_id TEXT)"
            )
            scon.execute("INSERT INTO conversation_summaries VALUES ('', '', '', '', '')")
            scon.execute(
                "INSERT INTO conversation_summaries VALUES ('child-only', 'C', '', 'raw/path', 'ghost')"
            )
            scon.commit()
            scon.close()
            con3 = sqlite3.connect(app / "conversations" / "child-only.db")
            con3.execute("CREATE TABLE steps (idx INTEGER, metadata BLOB)")
            con3.execute(
                "INSERT INTO steps VALUES (1, ?)",
                (fixture.enc_agy_step_metadata(inp=10, out=5, rid="r-child"),),
            )
            con3.commit()
            con3.close()

            res = antigravity.collect(home)
            self.assertEqual(len(res.records), 2)
            self.assertEqual(res.records[0].provider, "openai")
            self.assertEqual(antigravity._infer_provider("claude-opus"), "anthropic")
            self.assertGreaterEqual(len(res.statuses[0].warnings), 2)

    def test_grok_edge_cases(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            base = home / ".grok" / "sessions"
            base.mkdir(parents=True)
            # Corrupt search DB
            (base / "session_search.sqlite").write_text("bad", encoding="utf-8")

            # Session with valid search fallback + non-fork child + session-only (no turns)
            s_bad = base / "p" / "bad"
            s_bad.mkdir(parents=True)
            (s_bad / "usage.json").write_text("{bad", encoding="utf-8")
            (s_bad / "summary.json").write_text("{bad", encoding="utf-8")

            s_empty = base / "p" / "empty"
            s_empty.mkdir(parents=True)
            (s_empty / "usage.json").write_text("{}", encoding="utf-8")

            s_main = base / "p" / "s-main"
            s_main.mkdir(parents=True)
            (s_main / "summary.json").write_text("{bad", encoding="utf-8")
            (s_main / "usage.json").write_text(
                json.dumps(
                    {
                        "sessionId": "s-main",
                        "updatedAt": "2026-12-01T10:00:00Z",
                        "session": {
                            "primaryModelId": "grok-x",
                            "inputTokens": 100,
                            "outputTokens": 20,
                        },
                        "turns": [
                            "not-a-dict",
                            {
                                "turnNumber": 1,
                                "endedAt": "2026-12-01T10:00:00Z",
                                "modelUsage": {"bad": "skip", "zero": {"inputTokens": 0}},
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            s_sub = base / "p" / "s-sub"
            s_sub.mkdir(parents=True)
            (s_sub / "summary.json").write_text(
                json.dumps({"parent_session_id": "s-main"}), encoding="utf-8"
            )
            (s_sub / "usage.json").write_text(
                json.dumps(
                    {
                        "sessionId": "s-sub",
                        "updatedAt": "2026-12-01T10:01:00Z",
                        "session": {
                            "primaryModelId": "grok-x",
                            "inputTokens": 50,
                            "outputTokens": 10,
                        },
                    }
                ),
                encoding="utf-8",
            )

            s_nosum = base / "p" / "s-nosum"
            s_nosum.mkdir(parents=True)
            (s_nosum / "usage.json").write_text(
                json.dumps(
                    {
                        "sessionId": "s-nosum",
                        "updatedAt": "2026-12-01T10:02:00Z",
                        "session": {
                            "primaryModelId": "grok-x",
                            "inputTokens": 0,
                            "outputTokens": 0,
                        },
                    }
                ),
                encoding="utf-8",
            )

            res = grok.collect(home)
            self.assertEqual(len(res.records), 1)
            self.assertEqual(res.records[0].session_id, "s-main")
            self.assertEqual(res.sessions[("Grok CLI", "s-main")].subagent_count, 1)
            self.assertGreaterEqual(len(res.statuses[0].warnings), 2)

            # Valid session_search.sqlite
            (base / "session_search.sqlite").unlink()
            scon = sqlite3.connect(base / "session_search.sqlite")
            scon.execute("CREATE TABLE session_docs (session_id TEXT, title TEXT, cwd TEXT)")
            scon.execute("INSERT INTO session_docs VALUES ('s-main', 'Found', '/home/dev/x')")
            scon.execute("INSERT INTO session_docs VALUES ('', '', '')")
            scon.commit()
            scon.close()
            res2 = grok.collect(home)
            self.assertEqual(res2.sessions[("Grok CLI", "s-main")].title, "Found")

    def test_copilot_codex_hermes_cline_pi_faults(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)

            # Copilot corrupt DB + duplicate/zero rows
            cdb = home / ".copilot" / "session-store.db"
            cdb.parent.mkdir(parents=True)
            cdb.write_text("not sqlite", encoding="utf-8")
            self.assertEqual(len(copilot.collect(home).statuses[0].warnings), 1)
            cdb.unlink()

            con = sqlite3.connect(cdb)
            con.execute(
                "CREATE TABLE sessions (id TEXT, cwd TEXT, repository TEXT, summary TEXT)"
            )
            con.execute("INSERT INTO sessions VALUES ('', '', '', '')")
            con.execute(
                "CREATE TABLE assistant_usage_events ("
                "id INT, session_id TEXT, agent_id TEXT, parent_tool_call_id TEXT, model TEXT, "
                "input_tokens INT, output_tokens INT, cache_read_tokens INT, "
                "cache_write_tokens INT, reasoning_tokens INT, created_at TEXT, event_id TEXT)"
            )
            con.execute(
                "INSERT INTO assistant_usage_events VALUES "
                "(1, 's1', NULL, NULL, 'm', 10, 5, 0, 0, 0, '2026-12-01T00:00:00Z', 'e1')"
            )
            con.execute(
                "INSERT INTO assistant_usage_events VALUES "
                "(2, 's1', NULL, NULL, 'm', 10, 5, 0, 0, 0, '2026-12-01T00:00:00Z', 'e1')"
            )
            con.execute(
                "INSERT INTO assistant_usage_events VALUES "
                "(3, 's1', NULL, NULL, 'm', 0, 0, 0, 0, 0, '2026-12-01T00:00:00Z', 'e2')"
            )
            con.commit()
            con.close()
            self.assertEqual(len(copilot.collect(home).records), 1)

            # Codex corrupt state_5 + payload edge cases + duplicate response_id + zero tokens
            cx = home / ".codex"
            (cx / "sessions").mkdir(parents=True)
            (cx / "state_5.sqlite").write_text("not sqlite", encoding="utf-8")
            fixture.write_jsonl(
                cx / "sessions" / "r1.jsonl",
                [
                    {"type": "session_meta", "payload": "bad"},
                    {"type": "session_meta", "payload": {"id": "c1", "cwd": "/home/dev/p"}},
                    {"type": "event_msg", "payload": {"type": "token_count", "info": None}},
                    {"type": "event_msg", "payload": {"type": "token_count", "info": {}}},
                    {
                        "type": "token_usage_record",
                        "payload": {
                            "response_id": "r1",
                            "usage": {"input_tokens": 0, "output_tokens": 0},
                        },
                    },
                    {
                        "type": "token_usage_record",
                        "payload": {
                            "response_id": "r2",
                            "usage": {"input_tokens": 10, "output_tokens": 5},
                        },
                    },
                    {
                        "type": "token_usage_record",
                        "payload": {
                            "response_id": "r2",
                            "usage": {"input_tokens": 10, "output_tokens": 5},
                        },
                    },
                ],
            )
            res_cx = codex.collect(home)
            self.assertEqual(len(res_cx.records), 1)
            self.assertEqual(len(res_cx.statuses[0].warnings), 1)

            # Codex without state_5.sqlite at all
            (cx / "state_5.sqlite").unlink()
            codex.collect(home)
            # Codex valid state_5 with attached_thread_parent_id and empty tid
            con_cx = sqlite3.connect(cx / "state_5.sqlite")
            con_cx.execute(
                "CREATE TABLE threads (id TEXT, title TEXT, cwd TEXT, attached_thread_parent_id TEXT)"
            )
            con_cx.execute("INSERT INTO threads VALUES ('', '', '', NULL)")
            con_cx.execute("INSERT INTO threads VALUES ('sub', 's', '/a', 'c1')")
            con_cx.commit()
            con_cx.close()
            codex.collect(home)

            # Hermes corrupt DB + zero tokens + child session
            hdb = home / ".hermes" / "state.db"
            hdb.parent.mkdir(parents=True)
            hdb.write_text("bad", encoding="utf-8")
            self.assertEqual(len(hermes.collect(home).statuses[0].warnings), 1)
            hdb.unlink()
            con_h = sqlite3.connect(hdb)
            con_h.execute(
                "CREATE TABLE sessions (id TEXT, title TEXT, cwd TEXT, parent_session_id TEXT, "
                "started_at REAL, ended_at REAL, last_activity_at REAL)"
            )
            con_h.execute(
                "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, "
                "billing_mode TEXT, task TEXT, api_call_count INT, input_tokens INT, output_tokens INT, "
                "cache_read_tokens INT, cache_write_tokens INT, reasoning_tokens INT, "
                "estimated_cost_usd REAL, actual_cost_usd REAL, first_seen REAL, last_seen REAL)"
            )
            con_h.execute("INSERT INTO sessions VALUES ('', '', '', NULL, 0, 0, 0)")
            con_h.execute(
                "INSERT INTO sessions VALUES ('p1', 'P', '/a', NULL, 1797600000, NULL, NULL)"
            )
            con_h.execute(
                "INSERT INTO sessions VALUES ('c1', 'C', '/a', 'p1', 1797600000, NULL, NULL)"
            )
            con_h.execute(
                "INSERT INTO session_model_usage VALUES "
                "('c1', 'claude-opus', 'anthropic', 'api', '', 1, 0, 0, 0, 0, 0, 0, NULL, NULL, NULL)"
            )
            con_h.execute(
                "INSERT INTO session_model_usage VALUES "
                "('c1', 'claude-opus', 'anthropic', 'api', 'x', 2, 100, 20, 0, 0, 0, 0.01, 0.02, NULL, NULL)"
            )
            con_h.commit()
            con_h.close()
            res_h = hermes.collect(home)
            self.assertEqual(len(res_h.records), 1)
            self.assertEqual(res_h.records[0].session_id, "p1")
            self.assertEqual(res_h.sessions[("Hermes (default)", "p1")].subagent_count, 1)

            # Cline corrupt DBs + malformed/duplicate/zero envelopes
            cldir = home / ".cline" / "data" / "db"
            cldir.mkdir(parents=True)
            (cldir / "sessions.db").write_text("bad", encoding="utf-8")
            (cldir / "hub-events-hub-production.db").write_text("bad", encoding="utf-8")
            self.assertEqual(len(cline.collect(home).statuses[0].warnings), 2)

            (cldir / "sessions.db").unlink()
            (cldir / "hub-events-hub-production.db").unlink()
            con_cl = sqlite3.connect(cldir / "hub-events-hub-production.db")
            con_cl.execute(
                "CREATE TABLE hub_events (sequence INT, event TEXT, session_id TEXT, "
                "envelope_json TEXT, created_at INT)"
            )
            con_cl.execute(
                "INSERT INTO hub_events VALUES (1, 'usage.updated', 's1', '{bad', 0)"
            )
            con_cl.execute("INSERT INTO hub_events VALUES (2, 'usage.updated', 's1', '[]', 0)")
            con_cl.execute(
                "INSERT INTO hub_events VALUES (3, 'usage.updated', 's1', ?, 1797019141071)",
                (json.dumps({"eventId": "e1", "payload": {}}),),
            )
            con_cl.execute(
                "INSERT INTO hub_events VALUES (4, 'usage.updated', 's1', ?, 1797019141071)",
                (json.dumps({"eventId": "e1", "payload": {"delta": {"inputTokens": 10}}}),),
            )
            con_cl.execute(
                "INSERT INTO hub_events VALUES (5, 'usage.updated', 's1', ?, 1797019141071)",
                (json.dumps({"eventId": "e2", "payload": {"delta": {"inputTokens": 0}}}),),
            )
            con_cl.execute(
                "INSERT INTO hub_events VALUES (6, 'usage.updated', 's1', ?, 1797019141071)",
                (
                    json.dumps(
                        {
                            "eventId": "e3",
                            "payload": {"delta": {"inputTokens": 10, "totalCost": 0.5}},
                        }
                    ),
                ),
            )
            con_cl.commit()
            con_cl.close()
            res_cl = cline.collect(home)
            self.assertEqual(len(res_cl.records), 1)
            self.assertEqual(res_cl.records[0].native_cost_usd, 0.5)

            # Cline sessions.db with empty session_id
            scon_cl = sqlite3.connect(cldir / "sessions.db")
            scon_cl.execute(
                "CREATE TABLE sessions (session_id TEXT, provider TEXT, model TEXT, cwd TEXT, "
                "prompt TEXT, parent_session_id TEXT, is_subagent INT)"
            )
            scon_cl.execute("INSERT INTO sessions VALUES ('', '', '', '', '', NULL, 0)")
            scon_cl.commit()
            scon_cl.close()
            cline.collect(home)

            # Pi edge cases: list content, non-dict message, zero usage, duplicate id
            fixture.write_jsonl(
                home / ".pi" / "agent" / "sessions" / "p2.jsonl",
                [
                    {"type": "message", "message": "bad"},
                    {
                        "type": "message",
                        "message": {"role": "user", "content": [{"text": "List title"}]},
                    },
                    {"type": "message", "message": {"role": "assistant"}},
                    {"id": "x1", "message": {"role": "assistant", "usage": {"input": 0}}},
                    {"id": "x2", "message": {"role": "assistant", "usage": {"input": 10}}},
                    {"id": "x2", "message": {"role": "assistant", "usage": {"input": 10}}},
                ],
            )
            res_pi = pi.collect(home)
            self.assertEqual(len(res_pi.records), 1)
            self.assertEqual(res_pi.sessions[("Pi", "p2")].title, "List title")

    def test_antigravity_placeholder_db_recovery_and_missing_step_index(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cli = home / ".gemini" / "antigravity-cli"
            (cli / "conversations").mkdir(parents=True)

            # DB has nonzero usage (incl. cache_write) at step 7
            con = sqlite3.connect(cli / "conversations" / "c-rec.db")
            con.execute("CREATE TABLE steps (idx INTEGER, metadata BLOB)")
            con.execute(
                "INSERT INTO steps VALUES (7, ?)",
                (fixture.enc_agy_step_metadata(inp=400, out=80, cr=1000, cw=200, rid="r7"),),
            )
            con.commit()
            con.close()

            # Transcript has a zero-token placeholder for step 7 + two entries missing step_index
            fixture.write_jsonl(
                cli / "brain" / "c-rec" / ".system_generated" / "logs" / "transcript.jsonl",
                [
                    {
                        "step_index": 7,
                        "model": "gemini-4-neon-high",
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cache_read_tokens": 0,
                    },
                    {
                        "model": "gemini-4-neon-high",
                        "input_tokens": 100,
                        "output_tokens": 20,
                    },
                    {
                        "model": "gemini-4-neon-high",
                        "input_tokens": 200,
                        "output_tokens": 30,
                    },
                ],
            )
            res = antigravity.collect(home)
            self.assertEqual(len(res.records), 3)
            self.assertEqual(
                sum(r.total for r in res.records), (400 + 80 + 1000 + 200) + 120 + 230
            )

    def test_claude_fork_provenance_independent_of_filename_order(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            proj = home / ".claude" / "projects" / "-home-dev-acme"
            # Implicit fork sorts alphabetically BEFORE its original source
            fixture.write_jsonl(
                proj / "aaaa-fork.jsonl",
                [
                    {
                        "sessionId": "aaaa-fork",
                        "requestId": "req-shared",
                        "timestamp": "2026-12-10T10:00:00Z",
                        "message": {
                            "id": "msg-shared",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 100, "output_tokens": 20},
                        },
                    },
                    {
                        "sessionId": "aaaa-fork",
                        "requestId": "req-fork-only",
                        "timestamp": "2026-12-10T10:15:00Z",
                        "message": {
                            "id": "msg-fork-only",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 50, "output_tokens": 10},
                        },
                    },
                ],
            )
            fixture.write_jsonl(
                proj / "zzzz-orig.jsonl",
                [
                    {
                        "sessionId": "zzzz-orig",
                        "requestId": "req-shared",
                        "timestamp": "2026-12-10T10:00:00Z",
                        "message": {
                            "id": "msg-shared",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 100, "output_tokens": 20},
                        },
                    },
                ],
            )
            # Explicit forkedFrom (dict) + chained parentSessionId (str) beats later original
            fixture.write_jsonl(
                proj / "0001-explicit-fork.jsonl",
                [
                    {
                        "sessionId": "0001-explicit-fork",
                        "forkedFrom": {"sessionId": "9999-explicit-orig"},
                    },
                    {
                        "sessionId": "0001-explicit-fork",
                        "requestId": "req-exp",
                        "timestamp": "2026-12-10T11:00:00Z",
                        "message": {
                            "id": "msg-exp",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 200, "output_tokens": 40},
                        },
                    },
                ],
            )
            fixture.write_jsonl(
                proj / "0002-nested-fork.jsonl",
                [
                    {
                        "sessionId": "0002-nested-fork",
                        "parentSessionId": "0001-explicit-fork",
                    },
                    {
                        "sessionId": "0002-nested-fork",
                        "requestId": "req-exp",
                        "timestamp": "2026-12-10T11:00:00Z",
                        "message": {
                            "id": "msg-exp",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 200, "output_tokens": 40},
                        },
                    },
                ],
            )
            fixture.write_jsonl(
                proj / "9999-explicit-orig.jsonl",
                [
                    {
                        "sessionId": "9999-explicit-orig",
                        "requestId": "req-exp",
                        "timestamp": "2026-12-10T11:00:00Z",
                        "message": {
                            "id": "msg-exp",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 200, "output_tokens": 40},
                        },
                    },
                    {
                        "sessionId": "9999-explicit-orig",
                        "requestId": "req-orig-later",
                        "timestamp": "2026-12-10T12:00:00Z",
                        "message": {
                            "id": "msg-orig-later",
                            "model": "claude-opus-5-5",
                            "usage": {"input_tokens": 300, "output_tokens": 50},
                        },
                    },
                ],
            )
            res = claude.collect(home)
            by_key = {r.dedup_key: r.session_id for r in res.records}
            self.assertEqual(by_key["msg-shared|req-shared"], "zzzz-orig")
            self.assertEqual(by_key["msg-fork-only|req-fork-only"], "aaaa-fork")
            self.assertEqual(by_key["msg-exp|req-exp"], "9999-explicit-orig")
            self.assertEqual(by_key["msg-orig-later|req-orig-later"], "9999-explicit-orig")

    def test_codex_mixed_reconciliation_and_legacy_cross_file_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cx = home / ".codex"
            legacy_call = {
                "timestamp": "2026-12-15T10:00:00Z",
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
            }
            zero_tc = {
                "timestamp": "2026-12-15T10:01:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 3001,
                            "cached_input_tokens": 2000,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 100,
                            "reasoning_output_tokens": 30,
                        },
                        "last_token_usage": {
                            "input_tokens": 0,
                            "cached_input_tokens": 0,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 0,
                            "reasoning_output_tokens": 0,
                        },
                    },
                },
            }
            # Mixed resumed rollout: legacy token_count + 0-token TUR + modern TUR with mirrored token_count
            fixture.write_jsonl(
                cx / "sessions" / "mix.jsonl",
                [
                    {"type": "session_meta", "payload": {"id": "mix-1"}},
                    {"type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
                    legacy_call,
                    zero_tc,
                    {
                        "timestamp": "2026-12-15T10:02:00Z",
                        "type": "token_usage_record",
                        "payload": {
                            "response_id": "resp-zero",
                            "usage": {"input_tokens": 0, "output_tokens": 0},
                        },
                    },
                    {
                        "timestamp": "2026-12-15T10:05:00Z",
                        "type": "token_usage_record",
                        "payload": {
                            "response_id": "resp-modern",
                            "model": "gpt-6.3-astra",
                            "usage": {
                                "input_tokens": 5000,
                                "cached_input_tokens": 4000,
                                "cache_write_input_tokens": 0,
                                "output_tokens": 200,
                                "reasoning_output_tokens": 50,
                            },
                        },
                    },
                    {
                        "timestamp": "2026-12-15T10:05:00Z",
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "info": {
                                "total_token_usage": {
                                    "input_tokens": 8000,
                                    "cached_input_tokens": 6000,
                                    "cache_write_input_tokens": 0,
                                    "output_tokens": 300,
                                    "reasoning_output_tokens": 80,
                                },
                                "last_token_usage": {
                                    "input_tokens": 5000,
                                    "cached_input_tokens": 4000,
                                    "cache_write_input_tokens": 0,
                                    "output_tokens": 200,
                                    "reasoning_output_tokens": 50,
                                },
                            },
                        },
                    },
                ],
            )
            # Copied/forked rollout in archived_sessions repeating legacy_call under a new session ID
            fixture.write_jsonl(
                cx / "archived_sessions" / "mix-fork.jsonl",
                [
                    {"type": "session_meta", "payload": {"id": "mix-fork"}},
                    {"type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
                    legacy_call,
                ],
            )
            # Untimestamped unrelated sessions with identical legacy token_count stay distinct
            no_ts_tc = {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"input_tokens": 500, "output_tokens": 50},
                        "last_token_usage": {"input_tokens": 500, "output_tokens": 50},
                    },
                },
            }
            fixture.write_jsonl(
                cx / "sessions" / "notime-a.jsonl",
                [{"type": "session_meta", "payload": {"id": "notime-a"}}, no_ts_tc],
            )
            fixture.write_jsonl(
                cx / "sessions" / "notime-b.jsonl",
                [{"type": "session_meta", "payload": {"id": "notime-b"}}, no_ts_tc],
            )
            fixture.write_jsonl(
                cx / "archived_sessions" / "notime-a.jsonl",
                [{"type": "session_meta", "payload": {"id": "notime-a"}}, no_ts_tc],
            )

            res = codex.collect(home)
            # 1 legacy + 1 modern from mix + 2 distinct untimestamped sessions = 4 records
            self.assertEqual(len(res.records), 4)
            self.assertEqual(sum(r.total for r in res.records), 3100 + 5200 + 550 + 550)

    def test_hermes_multiday_cumulative_warning_and_note(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            hdb = home / ".hermes" / "state.db"
            hdb.parent.mkdir(parents=True)
            con = sqlite3.connect(hdb)
            con.execute(
                "CREATE TABLE sessions (id TEXT, title TEXT, cwd TEXT, parent_session_id TEXT, "
                "started_at REAL, ended_at REAL, last_activity_at REAL)"
            )
            con.execute(
                "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, "
                "billing_mode TEXT, task TEXT, api_call_count INT, input_tokens INT, output_tokens INT, "
                "cache_read_tokens INT, cache_write_tokens INT, reasoning_tokens INT, "
                "estimated_cost_usd REAL, actual_cost_usd REAL, first_seen REAL, last_seen REAL)"
            )
            con.execute(
                "INSERT INTO sessions VALUES ('hm-multi', 'Long', '/a', NULL, 1797400000, 1797600000, 1797600000)"
            )
            con.execute(
                "INSERT INTO session_model_usage VALUES "
                "('hm-multi', 'claude-opus', 'anthropic', 'api', '', 4, 500, 100, 0, 0, 0, 0, NULL, "
                "1797400000, 1797600000)"
            )
            con.commit()
            con.close()

            res = hermes.collect(home)
            self.assertEqual(len(res.records), 1)
            self.assertEqual(len(res.statuses[0].warnings), 1)
            self.assertIn("cumulative session_model_usage", res.statuses[0].warnings[0])
            self.assertIn("last_seen", res.statuses[0].note)

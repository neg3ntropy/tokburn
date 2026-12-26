"""End-to-end CLI tests covering all commands, flags, JSON output, help, and errors."""

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from tests import fixture


class TestCLI(unittest.TestCase):
    def test_all_commands_text_human_and_json(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            fixture.seed_all(home)

            # Bare tokburn -> summary (all retained logs here: the fixture dates are fixed)
            p = fixture.run_cli("--all", home=home)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("GRAND TOTAL", p.stdout)
            self.assertIn("Claude Code", p.stdout)
            self.assertIn("Antigravity CLI", p.stdout)
            self.assertIn("Antigravity App", p.stdout)
            self.assertIn("1d*", p.stdout)
            self.assertIn("* span shorter than the full 41d period", p.stdout)

            # Bare flags default to summary
            p_human = fixture.run_cli("--human", "--utc", "--all", home=home)
            self.assertEqual(p_human.returncode, 0, p_human.stderr)
            self.assertIn("GRAND TOTAL", p_human.stdout)

            # JSON via flag and JSON=1 env
            p_json = fixture.run_cli("summary", "--json", "--all", home=home)
            self.assertEqual(p_json.returncode, 0, p_json.stderr)
            data = json.loads(p_json.stdout)
            self.assertEqual(len(data["harnesses"]), 10)
            self.assertEqual(
                data["grand_total"]["total"],
                data["grand_total"]["input_fresh"]
                + data["grand_total"]["cache_read"]
                + data["grand_total"]["cache_write"]
                + data["grand_total"]["output"],
            )

            p_env_json = fixture.run_cli(
                "summary", "--all", home=home, env_extra={"JSON": "1"}
            )
            self.assertEqual(p_env_json.returncode, 0)
            self.assertEqual(json.loads(p_env_json.stdout)["grand_total"], data["grand_total"])

            # Time series: monthly, weekly, daily (--all)
            for cmd in ("monthly", "weekly", "daily"):
                extra = ["--all"] if cmd == "daily" else []
                pt = fixture.run_cli(cmd, *extra, home=home)
                self.assertEqual(pt.returncode, 0, pt.stderr)
                self.assertIn("GRAND TOTAL", pt.stdout)
                pj = fixture.run_cli(cmd, *extra, "--json", home=home)
                self.assertEqual(pj.returncode, 0, pj.stderr)
                self.assertEqual(
                    json.loads(pj.stdout)["granularity"],
                    cmd.removesuffix("ly") if cmd != "daily" else "day",
                )

            # Models (cloud + local + CW TTL tiers)
            pm = fixture.run_cli("models", "--all", home=home)
            self.assertEqual(pm.returncode, 0, pm.stderr)
            self.assertIn("CW TTL", pm.stdout)
            self.assertIn("local", pm.stdout)
            self.assertIn("cloud", pm.stdout)
            pm_cloud = fixture.run_cli(
                "models", "--cloud", "--harness", "grok,codex", "--all", home=home
            )
            self.assertEqual(pm_cloud.returncode, 0, pm_cloud.stderr)
            self.assertNotIn("CW TTL", pm_cloud.stdout)
            pm_json = fixture.run_cli("models", "--json", "--all", home=home)
            self.assertEqual(pm_json.returncode, 0)
            self.assertIn("models", json.loads(pm_json.stdout))

            # Report (text with --all & --month for prior delta + json + callouts)
            pr = fixture.run_cli("report", "--all", "--human", home=home)
            self.assertEqual(pr.returncode, 0, pr.stderr)
            self.assertIn("tokburn report", pr.stdout)
            self.assertIn("By Harness:", pr.stdout)
            self.assertIn("Top Workspaces:", pr.stdout)
            self.assertIn("Top Models:", pr.stdout)
            self.assertIn("Top Sessions", pr.stdout)
            pr_m = fixture.run_cli("report", "--month", "2026-12", home=home)
            self.assertEqual(pr_m.returncode, 0, pr_m.stderr)
            self.assertIn("vs prior", pr_m.stdout)
            pr_j = fixture.run_cli("report", "--month", "2026-12", "--json", home=home)
            self.assertEqual(pr_j.returncode, 0)
            rdata = json.loads(pr_j.stdout)
            self.assertIsNotNone(rdata["delta_pct"])
            self.assertGreater(rdata["prior_total"], 0)
            pr_all_j = fixture.run_cli("report", "--all", "--json", home=home)
            self.assertEqual(pr_all_j.returncode, 0)
            self.assertIsNone(json.loads(pr_all_j.stdout)["delta_pct"])

            # Summary & models with --sort
            self.assertEqual(
                fixture.run_cli("summary", "--sort", "output", "--all", home=home).returncode,
                0,
            )
            self.assertEqual(
                fixture.run_cli("models", "--sort", "fresh", "--all", home=home).returncode, 0
            )

            # Workspaces (text, --top other rollup, --workspace filter, json)
            pws = fixture.run_cli("workspaces", "--human", "--all", home=home)
            self.assertEqual(pws.returncode, 0, pws.stderr)
            self.assertIn("GRAND TOTAL", pws.stdout)
            pws_top = fixture.run_cli(
                "workspaces", "--top", "2", "--sort", "output", "--all", home=home
            )
            self.assertEqual(pws_top.returncode, 0, pws_top.stderr)
            self.assertIn("Other (", pws_top.stdout)
            pws_j = fixture.run_cli("workspaces", "--top", "2", "--json", "--all", home=home)
            self.assertEqual(pws_j.returncode, 0)
            ws_data = json.loads(pws_j.stdout)
            self.assertEqual(len(ws_data["workspaces"]), 2)
            self.assertIsNotNone(ws_data["other"])
            pws_all_j = fixture.run_cli("workspaces", "--json", "--all", home=home)
            self.assertEqual(pws_all_j.returncode, 0)
            self.assertIsNone(json.loads(pws_all_j.stdout)["other"])
            pws_f = fixture.run_cli("summary", "--workspace", "wcard", "--all", home=home)
            self.assertEqual(pws_f.returncode, 0, pws_f.stderr)
            self.assertIn("Grok CLI", pws_f.stdout)

            # Sessions (subagents rolled up + top + sort)
            ps = fixture.run_cli(
                "sessions", "--top", "5", "--sort", "total", "--all", home=home
            )
            self.assertEqual(ps.returncode, 0, ps.stderr)
            self.assertIn("(+1s)", ps.stdout)
            ps_j = fixture.run_cli("sessions", "--top", "3", "--json", "--all", home=home)
            self.assertEqual(ps_j.returncode, 0)
            self.assertEqual(len(json.loads(ps_j.stdout)["sessions"]), 3)

            # Doctor (text + json + Cursor note + warnings)
            (home / ".claude" / "projects" / "-home-dev-acme-r" / "bad.jsonl").write_text(
                '{"usage": bad}\n', encoding="utf-8"
            )
            pd = fixture.run_cli("doctor", home=home)
            self.assertEqual(pd.returncode, 0, pd.stderr)
            self.assertIn("no-telemetry", pd.stdout)
            self.assertIn("Notes:", pd.stdout)
            self.assertIn("Warnings:", pd.stdout)
            pd_j = fixture.run_cli("doctor", "--json", "--utc", home=home)
            self.assertEqual(pd_j.returncode, 0)
            self.assertIn("harnesses", json.loads(pd_j.stdout))

            # --warnings prints to stderr
            pw = fixture.run_cli("summary", "--warnings", "--all", home=home)
            self.assertEqual(pw.returncode, 0)
            self.assertIn("warning:", pw.stderr)

    def test_empty_home_and_session_label_variants(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            for cmd in ("summary", "report", "monthly", "models", "workspaces", "sessions"):
                p = fixture.run_cli(cmd, home=home)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("No ", p.stdout)

            # Bare tokburn -> summary of the current week, from Monday
            p = fixture.run_cli(home=home, env_extra={"TZ": "UTC"})
            iso = datetime.now(UTC).isocalendar()
            self.assertIn(f"(window: {iso.year}-W{iso.week:02d})", p.stdout)

            # Doctor on empty home shows missing + empty status
            (home / ".pi" / "agent" / "sessions").mkdir(parents=True)
            pd = fixture.run_cli("doctor", home=home)
            self.assertEqual(pd.returncode, 0)
            self.assertIn("empty", pd.stdout)
            self.assertIn("missing", pd.stdout)

            # Session label fallbacks: title-only, project-only, id-only, >3 models summary
            proj = home / ".claude" / "projects" / "p"
            fixture.write_jsonl(
                proj / "only-id.jsonl",
                [
                    {
                        "sessionId": "s-id-only-123456",
                        "timestamp": "2026-12-10T00:00:00Z",
                        "message": {"id": "m1", "model": "m-a", "usage": {"input_tokens": 10}},
                    },
                    {
                        "sessionId": "s-id-only-123456",
                        "timestamp": "2026-12-10T00:01:00Z",
                        "message": {"id": "m2", "model": "m-b", "usage": {"input_tokens": 10}},
                    },
                    {
                        "sessionId": "s-id-only-123456",
                        "timestamp": "2026-12-10T00:02:00Z",
                        "message": {"id": "m3", "model": "m-c", "usage": {"input_tokens": 10}},
                    },
                    {
                        "sessionId": "s-id-only-123456",
                        "timestamp": "2026-12-10T00:03:00Z",
                        "message": {"id": "m4", "model": "m-d", "usage": {"input_tokens": 10}},
                    },
                ],
            )
            # Title-only (no project) via Pi, project-only via Pi
            fixture.write_jsonl(
                home / ".pi" / "agent" / "sessions" / "a.jsonl",
                [
                    {"type": "message", "message": {"role": "user", "content": "Only title"}},
                    {
                        "id": "1",
                        "message": {"role": "assistant", "model": "m", "usage": {"input": 5}},
                    },
                ],
            )
            fixture.write_jsonl(
                home / ".pi" / "agent" / "sessions" / "b.jsonl",
                [
                    {"type": "session", "id": "proj-only-123456", "cwd": "/home/dev/projonly"},
                    {
                        "id": "2",
                        "message": {"role": "assistant", "model": "m", "usage": {"input": 5}},
                    },
                ],
            )
            fixture.write_jsonl(
                home / ".pi" / "agent" / "sessions" / "c.jsonl",
                [
                    {
                        "id": "3",
                        "message": {"role": "assistant", "model": "m", "usage": {"input": 5}},
                    }
                ],
            )
            p_sum = fixture.run_cli("summary", "--all", home=home)
            self.assertIn("+1 more", p_sum.stdout)
            p_ses = fixture.run_cli("sessions", "--top", "10", "--all", home=home)
            self.assertIn("Only title", p_ses.stdout)
            self.assertIn("projonly", p_ses.stdout)
            self.assertIn("c", p_ses.stdout)

            # Report efficiency callouts section triggered in CLI
            fixture.write_jsonl(
                home / ".pi" / "agent" / "sessions" / "big.jsonl",
                [
                    {
                        "id": "big-1",
                        "timestamp": "2026-12-20T00:00:00Z",
                        "message": {
                            "role": "assistant",
                            "model": "qwen4:35b",
                            "usage": {"input": 600_000, "output": 1000},
                        },
                    }
                ],
            )
            pr_call = fixture.run_cli("report", "--all", home=home)
            self.assertEqual(pr_call.returncode, 0, pr_call.stderr)
            self.assertIn("Efficiency Callouts:", pr_call.stdout)

            # Summary with 0-token models dict edge case
            from tokburn.commands import summary as sum_mod

            self.assertEqual(sum_mod._top_models_str({}), "-")

    def test_help_version_completion_and_errors(self):
        self.assertEqual(fixture.run_cli("--help").returncode, 0)
        self.assertEqual(fixture.run_cli("help").returncode, 0)
        self.assertEqual(fixture.run_cli("help", "summary").returncode, 0)
        self.assertEqual(fixture.run_cli("help", "completion").returncode, 0)
        self.assertEqual(fixture.run_cli("sessions", "--help").returncode, 0)
        self.assertEqual(fixture.run_cli("doctor", "--help").returncode, 0)

        pv = fixture.run_cli("--version")
        self.assertEqual(pv.returncode, 0)
        self.assertTrue(pv.stdout.startswith("tokburn"))

        pc = fixture.run_cli("completion", "bash")
        self.assertEqual(pc.returncode, 0)
        self.assertIn("complete -F _tokburn tokburn", pc.stdout)

        # Error exit code 2 paths
        for bad_args in (
            ("--version", "extra"),
            ("help", "bogus"),
            ("completion",),
            ("completion", "zsh"),
            ("bogus",),
            ("summary", "--bogus"),
            ("summary", "--last"),
            ("sessions", "--top", "abc"),
            ("sessions", "--top", "0"),
            ("sessions", "--sort", "bogus"),
            ("summary", "--cloud", "--local"),
            ("summary", "--today", "--last", "7d"),
        ):
            p = fixture.run_cli(*bad_args)
            self.assertEqual(p.returncode, 2, f"args={bad_args} out={p.stdout} err={p.stderr}")
            self.assertIn("tokburn:", p.stderr)

"""Unit tests for model, store, aggregate, output, and version modules."""

import io
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from tests import fixture
from tokburn import aggregate, model, output, store, version


class TestModel(unittest.TestCase):
    def test_is_local_model(self):
        self.assertTrue(model.is_local_model("qwen4:35b-a3b"))
        self.assertTrue(model.is_local_model("gpt-oss:20b", "ollama"))
        self.assertTrue(model.is_local_model("custom-model", "local"))
        self.assertFalse(model.is_local_model("claude-opus-5-5", "anthropic"))
        self.assertFalse(model.is_local_model("anthropic.claude-3:0"))
        self.assertFalse(model.is_local_model("deepseek-r1:free"))
        self.assertFalse(model.is_local_model("foo:"))

    def test_totals_add_merge_and_invariants(self):
        t1 = model.TokenTotals()
        t2 = model.TokenTotals()
        self.assertIsNone(t1.cache_hit_rate)
        self.assertIsNone(t1.thinking_rate)
        self.assertEqual(t1.ctx_per_call, 0.0)
        self.assertEqual(t1.span_days, 0)
        self.assertEqual(t1.tokens_per_day, 0.0)

        ts1 = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
        ts2 = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
        r1 = model.UsageRecord(
            harness="A",
            session_id="s1",
            model="m1",
            timestamp=ts1,
            input_fresh=100,
            cache_read=900,
            cache_write=50,
            cache_write_5m=10,
            cache_write_1h=40,
            output=200,
            reasoning=80,
            calls=2,
            subagent=True,
            native_cost_usd=0.05,
        )
        r2 = model.UsageRecord(
            harness="A",
            session_id="s2",
            model="m2",
            timestamp=ts2,
            input_fresh=50,
            cache_read=0,
            cache_write=0,
            output=50,
            calls=1,
            native_cost_usd=0.01,
        )
        self.assertEqual(r1.total, 1250)
        t1.add(r1)
        t2.add(r2)
        t1.merge(t2)
        self.assertEqual(t1.input_total, 1100)
        self.assertEqual(t1.total, 1350)
        self.assertEqual(t1.subagent_calls, 2)
        self.assertEqual(t1.span_days, 3)
        self.assertAlmostEqual(t1.tokens_per_day, 450.0)
        d = t1.to_dict()
        self.assertEqual(d["sessions"], 2)
        self.assertEqual(d["cache_write_1h"], 40)
        self.assertAlmostEqual(d["native_cost_usd"], 0.06)

        # Merge earlier timestamp into later timestamp
        earlier = model.TokenTotals()
        earlier.add(r1)
        later = model.TokenTotals()
        later.add(r2)
        later.merge(earlier)
        self.assertEqual(later.first_ts, ts1)
        self.assertEqual(later.last_ts, ts2)


class TestStore(unittest.TestCase):
    def test_parse_timestamp_variants(self):
        self.assertIsNone(store.parse_timestamp(None))
        self.assertIsNone(store.parse_timestamp(True))
        self.assertIsNone(store.parse_timestamp(0))
        self.assertIsNone(store.parse_timestamp(-5))
        self.assertIsNone(store.parse_timestamp(10**30))
        self.assertIsNone(store.parse_timestamp(float("inf")))
        self.assertIsNone(store.parse_timestamp(float("nan")))
        self.assertIsNone(store.parse_timestamp([]))
        self.assertIsNone(store.parse_timestamp(""))
        self.assertIsNone(store.parse_timestamp("not-a-date"))
        self.assertIsNone(store.parse_timestamp("0001-01-01T00:00:00Z"))

        dt_z = store.parse_timestamp("2026-12-10T10:00:00Z")
        self.assertEqual(dt_z, datetime(2026, 12, 10, 10, 0, tzinfo=UTC))
        dt_ns = store.parse_timestamp("2026-10-13T07:51:50.273559009+00:00")
        self.assertEqual(dt_ns.microsecond, 273559)
        dt_naive = store.parse_timestamp("2026-12-10T10:00:00")
        self.assertEqual(dt_naive, dt_z)
        dt_s = store.parse_timestamp(1797000000)
        self.assertEqual(dt_s.year, 2026)
        dt_ms = store.parse_timestamp(1797019141071)
        self.assertEqual(dt_ms.year, 2026)

    def test_open_sqlite_ro_and_immutable_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "test.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE t (x INT)")
            con.execute("INSERT INTO t VALUES (42)")
            con.commit()
            con.close()

            ro = store.open_sqlite_ro(db)
            self.assertEqual(ro.execute("SELECT x FROM t").fetchone()[0], 42)
            ro.close()

            real_connect = sqlite3.connect
            calls = []

            def flaky_connect(target, *a, **kw):
                calls.append(target)
                if len(calls) == 1:
                    raise sqlite3.OperationalError("readonly shm")
                return real_connect(target, *a, **kw)

            with mock.patch("tokburn.store.sqlite3.connect", side_effect=flaky_connect):
                ro2 = store.open_sqlite_ro(db)
                self.assertEqual(ro2.execute("SELECT x FROM t").fetchone()[0], 42)
                ro2.close()
            self.assertIn("immutable=1", calls[1])

    def test_read_jsonl_malformed_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.jsonl"
            p.write_text('\n{"a": 1}\nnot-json\n[1, 2]\n{"b": 2}\n', encoding="utf-8")
            warns: list[str] = []
            items = list(store.read_jsonl(p, warns))
            self.assertEqual(items, [{"a": 1}, {"b": 2}])
            self.assertEqual(len(warns), 1)

            warns2: list[str] = []
            filtered = list(store.read_jsonl(p, warns2, needles=('"b"',)))
            self.assertEqual(filtered, [{"b": 2}])
            self.assertEqual(warns2, [])

            warns3: list[str] = []
            self.assertEqual(list(store.read_jsonl(Path(td) / "missing.jsonl", warns3)), [])
            self.assertEqual(len(warns3), 1)

    def test_decode_proto_fields_valid_and_invalid(self):
        # wire 0 (varint), wire 1 (i64), wire 2 (bytes), wire 5 (i32)
        buf = (
            fixture.enc_field_varint(1, 150)
            + bytes([(2 << 3) | 1])
            + b"\x01\x00\x00\x00\x00\x00\x00\x00"
            + fixture.enc_field_bytes(3, b"abc")
            + bytes([(4 << 3) | 5])
            + b"\x02\x00\x00\x00"
        )
        decoded = store.decode_proto_fields(buf)
        self.assertEqual(len(decoded), 4)
        self.assertEqual(decoded[0], (1, 0, 150))
        self.assertEqual(decoded[2], (3, 2, b"abc"))

        # Error cases: truncated tag, field 0, truncated varint, overlong varint,
        # truncated i64, truncated length, truncated bytes, truncated i32, invalid wire type
        for bad in (
            b"\x80",
            b"\x00",
            b"\x08\x80",
            b"\x08" + b"\x80" * 11,
            bytes([(1 << 3) | 1]) + b"\x00\x00",
            bytes([(1 << 3) | 2]) + b"\x80",
            bytes([(1 << 3) | 2]) + b"\x05abc",
            bytes([(1 << 3) | 5]) + b"\x00",
            bytes([(1 << 3) | 3]),
        ):
            self.assertEqual(store.decode_proto_fields(bad), [])

    def test_resolve_root_and_formatting_helpers(self):
        parents = {"c": "b", "b": "a", "cyc1": "cyc2", "cyc2": "cyc1"}
        self.assertEqual(store.resolve_root("c", parents), "a")
        self.assertIn(store.resolve_root("cyc1", parents), {"cyc1", "cyc2"})

        self.assertEqual(store.short_project(""), "")
        self.assertEqual(store.short_project("/"), "")
        self.assertEqual(
            store.short_project("file:///home/dev/enterprise-r/r"), "enterprise-r/r"
        )
        self.assertEqual(store.short_project("/home/dev/tokburn"), "tokburn")
        self.assertEqual(store.short_title("<tag>hello\n  world</tag>"), "hello world")
        self.assertTrue(store.short_title("a " * 40, limit=12).endswith("…"))

    def test_normalize_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            repo = home / "dev" / "myrepo"
            sub = repo / "nested" / "dir"
            sub.mkdir(parents=True)
            (repo / ".git").mkdir()
            link = home / "alias"
            link.symlink_to(repo)
            plain = home / "plain"
            plain.mkdir()

            self.assertEqual(store.normalize_workspace("", home=home), "")
            self.assertEqual(store.normalize_workspace("file://", home=home), "")
            self.assertEqual(store.normalize_workspace(str(home), home=home), "~")
            self.assertEqual(
                store.normalize_workspace(f"file://{sub}", home=home), "~/dev/myrepo"
            )
            self.assertEqual(store.normalize_workspace(str(link), home=home), "~/dev/myrepo")
            self.assertEqual(store.normalize_workspace(str(plain), home=home), "~/plain")
            self.assertEqual(
                store.normalize_workspace("/var/tmp/nonexistent", home=home),
                "/var/tmp/nonexistent",
            )


class TestAggregateAndOutput(unittest.TestCase):
    def test_build_window_all_modes_and_errors(self):
        now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
        w_all = aggregate.build_window(all_time=True, utc=True, now=now)
        self.assertTrue(w_all.contains(None))
        self.assertEqual(w_all.label, "all retained")

        w_today = aggregate.build_window(today=True, utc=True, now=now)
        self.assertTrue(w_today.contains(datetime(2026, 12, 26, 0, 0, tzinfo=UTC)))
        self.assertFalse(w_today.contains(datetime(2026, 12, 25, 23, 59, tzinfo=UTC)))
        self.assertFalse(w_today.contains(datetime(2026, 12, 27, 0, 0, tzinfo=UTC)))
        self.assertFalse(w_today.contains(None))

        w_tm = aggregate.build_window(this_month=True, utc=True, now=now)
        self.assertEqual(w_tm.label, "2026-12")
        w_lm = aggregate.build_window(last_month=True, utc=True, now=now)
        self.assertEqual(w_lm.label, "2026-11")
        w_jan = aggregate.build_window(
            last_month=True, utc=True, now=datetime(2026, 1, 5, tzinfo=UTC)
        )
        self.assertEqual(w_jan.label, "2025-12")
        w_m = aggregate.build_window(month="2026-10", utc=True, now=now)
        self.assertEqual(w_m.label, "2026-10")
        w_l = aggregate.build_window(last="24h", utc=True, now=now)
        self.assertEqual(w_l.label, "last 24h")
        w_d = aggregate.build_window(default="14d", utc=True, now=now)
        self.assertEqual(w_d.label, "last 14d")

        # Weeks run Monday 00:00 to Monday 00:00 (now is Saturday 2026-12-26)
        w_tw = aggregate.build_window(this_week=True, utc=True, now=now)
        self.assertEqual(w_tw.label, "2026-W52")
        self.assertEqual(w_tw.start, datetime(2026, 12, 21, tzinfo=UTC))
        self.assertEqual(w_tw.end, datetime(2026, 12, 28, tzinfo=UTC))
        self.assertEqual(aggregate.build_window(default="this-week", utc=True, now=now), w_tw)
        self.assertEqual(
            aggregate.build_window(default="this-week", last="24h", utc=True, now=now).label,
            "last 24h",
        )
        self.assertEqual(
            aggregate.build_window(default="this-week", since="2026-12-01", utc=True).label,
            "2026-12-01..now",
        )
        w_lw = aggregate.build_window(last_week=True, utc=True, now=now)
        self.assertEqual(w_lw.label, "2026-W51")
        self.assertEqual(w_lw.start, datetime(2026, 12, 14, tzinfo=UTC))
        self.assertEqual(aggregate.previous_window(w_tw), w_lw)
        w_new_year = aggregate.build_window(
            this_week=True, utc=True, now=datetime(2027, 1, 6, tzinfo=UTC)
        )
        self.assertEqual(w_new_year.label, "2027-W01")
        self.assertEqual(aggregate.previous_window(w_new_year).label, "2026-W53")
        w_su = aggregate.build_window(
            since="2026-12-01", until="2026-12-10", utc=True, now=now
        )
        self.assertEqual(w_su.label, "2026-12-01..2026-12-10")
        w_none = aggregate.build_window(utc=False, now=now)
        self.assertEqual(w_none.label, "all retained")
        self.assertIsNone(aggregate.previous_window(w_none))

        # DST-aware local timezone: July in America/New_York uses EDT (UTC-4), even when run in Dec
        with mock.patch.dict("os.environ", {"TZ": ":America/New_York"}):
            tz_ny = aggregate.local_tz()
            w_july = aggregate.build_window(
                since="2026-07-01", until="2026-07-01", utc=False, now=now
            )
            self.assertEqual(w_july.start, datetime(2026, 7, 1, 4, 0, tzinfo=UTC))
            self.assertEqual(w_july.end, datetime(2026, 7, 2, 4, 0, tzinfo=UTC))
            self.assertEqual(
                aggregate.period_key(datetime(2026, 7, 2, 3, 30, tzinfo=UTC), "day", tz_ny),
                "2026-07-01",
            )
            self.assertEqual(
                aggregate.period_key(datetime(2026, 7, 2, 4, 30, tzinfo=UTC), "day", tz_ny),
                "2026-07-02",
            )

        # Cover _load_zone / /etc/localtime / /etc/timezone / fallback branches
        self.assertIsNone(aggregate._load_zone(""))
        self.assertIsNone(aggregate._load_zone("No/Such_Zone"))
        with mock.patch.dict("os.environ", {"TZ": "No/Such_Zone"}):
            self.assertIsNotNone(aggregate.local_tz())
        with (
            mock.patch.dict("os.environ", {"TZ": ""}, clear=False),
            mock.patch.object(Path, "exists", return_value=False),
            mock.patch.object(Path, "is_file", return_value=True),
            mock.patch.object(Path, "read_text", return_value="Europe/Rome\n"),
        ):
            self.assertEqual(str(aggregate.local_tz()), "Europe/Rome")
        with (
            mock.patch.dict("os.environ", {"TZ": ""}, clear=False),
            mock.patch.object(Path, "exists", return_value=False),
            mock.patch.object(Path, "is_file", return_value=True),
            mock.patch.object(Path, "read_text", side_effect=OSError("no access")),
        ):
            self.assertIsNotNone(aggregate.local_tz())
        self.assertEqual(aggregate.previous_window(w_tm).label, "2026-11")
        self.assertEqual(
            aggregate.previous_window(aggregate.build_window(month="2026-01", utc=True)).label,
            "2025-12",
        )
        self.assertEqual(
            aggregate.previous_window(w_l, now=now).label,
            "prior last 24h",
        )

        for kwargs in (
            {"today": True, "last": "7d"},
            {"this_week": True, "last_week": True},
            {"last": "this-week"},
            {"today": True, "since": "2026-12-01"},
            {"since": "2026-12-10", "until": "2026-12-01"},
            {"last": "abc"},
            {"last": "0d"},
            {"month": "2026-13"},
            {"month": "bad"},
            {"since": "bad-date"},
            {"since": "2026-02-31"},
        ):
            with self.assertRaises(ValueError):
                aggregate.build_window(utc=True, now=now, **kwargs)

    def test_filter_and_summaries(self):
        ts = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
        recs = [
            model.UsageRecord("Claude Code", "s1", "claude-opus", ts, 100, 900, 0, 50),
            model.UsageRecord("Hermes", "s2", "qwen4:35b", ts, 50, 0, 0, 20, local=True),
            model.UsageRecord("Hermes", "s3", "zero", ts, 0, 0, 0, 0, local=True),
        ]
        win = aggregate.TimeWindow(None, None, UTC, "all")
        with self.assertRaises(ValueError):
            aggregate.filter_records(recs, window=win, cloud_only=True, local_only=True)
        self.assertEqual(
            len(aggregate.filter_records(recs, window=win, harnesses=["claude"])), 1
        )
        self.assertEqual(len(aggregate.filter_records(recs, window=win, model="qwen")), 1)
        self.assertEqual(len(aggregate.filter_records(recs, window=win, cloud_only=True)), 1)
        self.assertEqual(len(aggregate.filter_records(recs, window=win, local_only=True)), 2)

        win_narrow = aggregate.build_window(since="2026-12-20", utc=True)
        self.assertEqual(aggregate.filter_records(recs, window=win_narrow), [])

        self.assertEqual(aggregate.period_key(ts, "month", UTC), "2026-12")
        self.assertEqual(aggregate.period_key(ts, "week", UTC), "2026-W51")
        self.assertEqual(aggregate.period_key(ts, "day", UTC), "2026-12-15")
        h_rows, h_grand = aggregate.summarize_by_harness(recs)
        self.assertEqual(len(h_rows), 2)
        self.assertEqual(h_grand.total, 1120)
        p_rows, p_grand = aggregate.summarize_by_period(recs, "month", UTC)
        self.assertEqual(p_rows[0][0], "2026-12")
        self.assertEqual(p_grand.total, 1120)
        models, _ = aggregate.summarize_by_model(recs)
        self.assertEqual(len(models), 2)
        sess, _, count = aggregate.summarize_sessions(recs, {}, sort_by="fresh", top=5)
        self.assertEqual(count, 2)
        self.assertEqual(sess[0]["session_id"], "s1")

        metas = {
            ("Claude Code", "s1"): model.SessionMeta("Claude Code", "s1", cwd="/ext/repo1"),
            ("Hermes", "s2"): model.SessionMeta("Hermes", "s2", project="proj2"),
        }
        self.assertEqual(aggregate.session_workspace(None), "(no workspace)")
        self.assertEqual(aggregate.session_workspace(metas[("Hermes", "s2")]), "proj2")
        cache: dict[str, str] = {}
        self.assertEqual(
            aggregate.session_workspace(metas[("Claude Code", "s1")], cache=cache),
            "/ext/repo1",
        )
        self.assertEqual(
            aggregate.session_workspace(metas[("Claude Code", "s1")], cache=cache),
            "/ext/repo1",
        )
        ws_f = aggregate.filter_records(
            recs, window=win, workspace="repo1", sessions_meta=metas
        )
        self.assertEqual(len(ws_f), 1)
        ws_rows, ws_other, _, ws_cnt = aggregate.summarize_by_workspace(
            recs, metas, sort_by="total", top=1
        )
        self.assertEqual(ws_cnt, 2)
        self.assertEqual(len(ws_rows), 1)
        self.assertEqual(ws_other["count"], 1)

        # Efficiency callouts (low cache, 1h cw, heavy reasoning, marathon >= 300 calls)
        big_recs = [
            model.UsageRecord(
                "Copilot", "s-low", "qwen4:35b", ts, 600_000, 50_000, 0, 10_000, calls=10
            ),
            model.UsageRecord(
                "Claude Code",
                "s-big",
                "opus",
                ts,
                100,
                10_000_000,
                2_000_000,
                300_000,
                reasoning=220_000,
                cache_write_1h=1_800_000,
                calls=350,
            ),
        ]
        callouts = aggregate.detect_efficiency_callouts(big_recs, {})
        self.assertEqual(len(callouts), 4)

    def test_output_formatters_and_version(self):
        self.assertEqual(output.fmt_int(1234567), "1,234,567")
        self.assertEqual(output.fmt_int(1_500_000_000, human=True), "1.50B")
        self.assertEqual(output.fmt_compact(2_500_000), "2.5M")
        self.assertEqual(output.fmt_compact(3_400), "3.4k")
        self.assertEqual(output.fmt_compact(42), "42")
        self.assertEqual(output.fmt_pct(None), "-")
        self.assertEqual(output.fmt_pct(0.985), "98.5%")
        self.assertEqual(output.fmt_delta(120, None), "-")
        self.assertEqual(output.fmt_delta(120, 0), "-")
        self.assertEqual(output.fmt_delta(120, 100), "+20.0%")
        self.assertEqual(output.fmt_delta(80, 100), "-20.0%")
        self.assertEqual(output.fmt_ts(None, UTC), "-")
        self.assertEqual(
            output.fmt_ts(datetime(2026, 12, 15, 10, 30, tzinfo=UTC), UTC),
            "2026-12-15 10:30",
        )
        self.assertEqual(output.fmt_date(None, UTC), "-")
        self.assertEqual(
            output.fmt_date(datetime(2026, 12, 15, 10, 30, tzinfo=UTC), UTC),
            "2026-12-15",
        )
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            output.emit({"ok": True})
        self.assertEqual(buf.getvalue().strip(), '{"ok": true}')

        with mock.patch("sys.stdout", mock.MagicMock(encoding="ascii")):
            tbl = output.render_table(["A", "B"], [["x", "1"]], {1}, separators={0})
        self.assertIn("---", tbl)

        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(version.read_version(Path(td)), "")

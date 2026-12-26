"""Time window parsing, record filtering, and billing/volume aggregations."""

import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .model import TokenTotals, UsageRecord
from .store import normalize_workspace

_DURATION_RE = re.compile(r"^(\d+)([dh])$")
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


@dataclass(frozen=True, slots=True)
class TimeWindow:
    """UTC half-open filter [start, end) plus display timezone and label."""

    start: datetime | None
    end: datetime | None
    tz: tzinfo
    label: str

    def contains(self, ts: datetime | None) -> bool:
        if self.start is None and self.end is None:
            return True
        if ts is None:
            return False
        if self.start is not None and ts < self.start:
            return False
        return not (self.end is not None and ts >= self.end)


def _load_zone(name: str) -> tzinfo | None:
    cleaned = name.strip().lstrip(":")
    if not cleaned:
        return None
    try:
        return ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def local_tz() -> tzinfo:
    """Resolve a DST-aware local IANA timezone, falling back to fixed OS offset."""
    tz_env = os.environ.get("TZ", "")
    if tz_env:
        zone = _load_zone(tz_env)
        if zone is not None:
            return zone

    localtime = Path("/etc/localtime")
    if localtime.exists():
        resolved = localtime.resolve().as_posix()
        if "/zoneinfo/" in resolved:
            zone = _load_zone(resolved.split("/zoneinfo/", 1)[1])
            if zone is not None:
                return zone

    etc_tz = Path("/etc/timezone")
    if etc_tz.is_file():
        try:
            zone = _load_zone(etc_tz.read_text(encoding="utf-8"))
        except OSError:
            zone = None
        if zone is not None:
            return zone

    return datetime.now().astimezone().tzinfo or UTC


def build_window(
    *,
    today=False,
    this_week=False,
    last_week=False,
    last="",
    month="",
    this_month=False,
    last_month=False,
    since="",
    until="",
    all_time=False,
    utc=False,
    default="",
    now=None,
):
    """Build a TimeWindow from CLI time-filter flags, validating inputs.

    `default` applies when no time flag is given: "this-week", a duration such as
    "14d", or "" for all retained logs.
    """
    tz = UTC if utc else local_tz()
    ref = (now or datetime.now(tz)).astimezone(tz)

    presets = sum(
        bool(x)
        for x in (today, this_week, last_week, last, month, this_month, last_month, all_time)
    )
    if presets > 1:
        raise ValueError(
            "choose only one of --today, --this-week, --last-week, --last, --month,"
            " --this-month, --last-month, --all"
        )
    if (since or until) and presets:
        raise ValueError("--since/--until cannot be combined with preset window flags")

    if all_time:
        return TimeWindow(None, None, tz, "all retained")
    if today:
        start_local = ref.replace(hour=0, minute=0, second=0, microsecond=0)
        return TimeWindow(
            start_local.astimezone(UTC),
            (start_local + timedelta(days=1)).astimezone(UTC),
            tz,
            f"today ({start_local.strftime('%Y-%m-%d')})",
        )
    monday = ref.date() - timedelta(days=ref.weekday())
    if this_week:
        return _week_window(monday, tz)
    if last_week:
        return _week_window(monday - timedelta(weeks=1), tz)
    if this_month:
        return _month_window(ref.year, ref.month, tz)
    if last_month:
        year, mon = (ref.year - 1, 12) if ref.month == 1 else (ref.year, ref.month - 1)
        return _month_window(year, mon, tz)
    if month:
        year, mon = _parse_month(month)
        return _month_window(year, mon, tz)
    if since or until:
        start_dt = _parse_date_start(since, tz) if since else None
        end_dt = _parse_date_end(until, tz) if until else None
        if start_dt and end_dt and start_dt >= end_dt:
            raise ValueError("--since must be on or before --until")
        label = f"{since or '…'}..{until or 'now'}"
        return TimeWindow(start_dt, end_dt, tz, label)

    if not last and default == "this-week":
        return _week_window(monday, tz)
    effective_last = last or default
    if effective_last:
        delta = _parse_duration(effective_last)
        start_utc = (ref - delta).astimezone(UTC)
        return TimeWindow(start_utc, None, tz, f"last {effective_last}")
    return TimeWindow(None, None, tz, "all retained")


def _parse_duration(spec: str) -> timedelta:
    match = _DURATION_RE.match(spec.strip().lower())
    if not match:
        raise ValueError(f"invalid duration {spec!r}, expected <N>d or <N>h (e.g. 7d, 24h)")
    amount, unit = int(match.group(1)), match.group(2)
    if amount <= 0:
        raise ValueError(f"duration must be positive, got {spec!r}")
    return timedelta(days=amount) if unit == "d" else timedelta(hours=amount)


def _parse_month(spec: str) -> tuple[int, int]:
    match = _MONTH_RE.match(spec.strip())
    if not match:
        raise ValueError(f"invalid month {spec!r}, expected YYYY-MM")
    year, mon = int(match.group(1)), int(match.group(2))
    if not 1 <= mon <= 12:
        raise ValueError(f"invalid month {spec!r}, expected 01..12")
    return year, mon


def _month_window(year: int, mon: int, tz: tzinfo) -> TimeWindow:
    start_local = datetime(year, mon, 1, tzinfo=tz)
    ny, nm = (year + 1, 1) if mon == 12 else (year, mon + 1)
    end_local = datetime(ny, nm, 1, tzinfo=tz)
    return TimeWindow(
        start_local.astimezone(UTC),
        end_local.astimezone(UTC),
        tz,
        f"{year:04d}-{mon:02d}",
    )


def _week_window(monday: date, tz: tzinfo) -> TimeWindow:
    """The ISO week (Monday 00:00 to next Monday 00:00, local) starting on `monday`."""
    start_local = datetime(monday.year, monday.month, monday.day, tzinfo=tz)
    nxt = monday + timedelta(weeks=1)
    end_local = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)
    iso = monday.isocalendar()
    return TimeWindow(
        start_local.astimezone(UTC),
        end_local.astimezone(UTC),
        tz,
        f"{iso.year:04d}-W{iso.week:02d}",
    )


def _parse_date(spec: str) -> date:
    match = _DATE_RE.match(spec.strip())
    if not match:
        raise ValueError(f"invalid date {spec!r}, expected YYYY-MM-DD")
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError as exc:
        raise ValueError(f"invalid date {spec!r}") from exc


def _parse_date_start(spec: str, tz: tzinfo) -> datetime:
    d = _parse_date(spec)
    return datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(UTC)


def _parse_date_end(spec: str, tz: tzinfo) -> datetime:
    d = _parse_date(spec) + timedelta(days=1)
    return datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(UTC)


def session_workspace(meta, *, home=None, cache=None):
    """Resolve the display workspace name for a SessionMeta, using cache when provided."""
    if meta is None:
        return "(no workspace)"
    raw = meta.cwd
    if raw:
        if cache is not None and raw in cache:
            ws = cache[raw]
        else:
            ws = normalize_workspace(raw, home=home)
            if cache is not None:
                cache[raw] = ws
        if ws:
            return ws
    return meta.project or "(no workspace)"


def filter_records(
    records,
    *,
    window,
    harnesses=None,
    model="",
    workspace="",
    sessions_meta=None,
    home=None,
    cloud_only=False,
    local_only=False,
):
    """Filter usage records by time window, harness, model, workspace, and cloud/local."""
    if cloud_only and local_only:
        raise ValueError("--cloud and --local cannot be used together")
    harness_terms = [h.strip().lower() for h in (harnesses or []) if h.strip()]
    model_term = model.strip().lower()
    ws_term = workspace.strip().lower()
    ws_cache: dict[str, str] = {}
    metas = sessions_meta or {}
    out: list[UsageRecord] = []
    for rec in records:
        if not window.contains(rec.timestamp):
            continue
        if harness_terms and not any(t in rec.harness.lower() for t in harness_terms):
            continue
        if model_term and model_term not in rec.model.lower():
            continue
        if ws_term:
            meta = metas.get((rec.harness, rec.session_id))
            ws = session_workspace(meta, home=home, cache=ws_cache)
            haystack = (
                f"{ws} {meta.cwd if meta else ''} {meta.project if meta else ''}".lower()
            )
            if ws_term not in haystack:
                continue
        if cloud_only and rec.local:
            continue
        if local_only and not rec.local:
            continue
        out.append(rec)
    return out


def previous_window(window: TimeWindow, *, now=None) -> TimeWindow | None:
    """Return the immediately preceding equal-length window for period-over-period deltas."""
    if window.start is None:
        return None
    match = _MONTH_RE.match(window.label)
    if match:
        year, mon = int(match.group(1)), int(match.group(2))
        py, pm = (year - 1, 12) if mon == 1 else (year, mon - 1)
        return _month_window(py, pm, window.tz)
    match = _WEEK_RE.match(window.label)
    if match:
        monday = date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        return _week_window(monday - timedelta(weeks=1), window.tz)
    end_utc = window.end or (now or datetime.now(UTC)).astimezone(UTC)
    span = end_utc - window.start
    return TimeWindow(window.start - span, window.start, window.tz, f"prior {window.label}")


def _sort_metric(tot: TokenTotals, sort_by: str) -> int:
    return {
        "total": tot.total,
        "fresh": tot.input_fresh,
        "output": tot.output,
        "calls": tot.calls,
    }[sort_by]


def summarize_by_harness(records, *, sort_by="total"):
    """Aggregate records by harness, sorted by sort_by descending."""
    buckets: dict[str, TokenTotals] = defaultdict(TokenTotals)
    grand = TokenTotals()
    for rec in records:
        buckets[rec.harness].add(rec)
        grand.add(rec)
    rows = sorted(
        buckets.items(), key=lambda kv: (-_sort_metric(kv[1], sort_by), -kv[1].total, kv[0])
    )
    return rows, grand


def period_key(ts: datetime, granularity: str, tz: tzinfo) -> str:
    """Bucket a UTC timestamp into YYYY-MM, YYYY-Www, or YYYY-MM-DD in tz."""
    local_dt = ts.astimezone(tz)
    if granularity == "month":
        return local_dt.strftime("%Y-%m")
    if granularity == "week":
        iso = local_dt.isocalendar()
        return f"{iso.year:04d}-W{iso.week:02d}"
    return local_dt.strftime("%Y-%m-%d")


def summarize_by_period(records, granularity, tz):
    """Time-first grouping: period -> [(harness, totals)] + period subtotal + grand total."""
    by_period: dict[str, dict[str, TokenTotals]] = defaultdict(
        lambda: defaultdict(TokenTotals)
    )
    period_totals: dict[str, TokenTotals] = defaultdict(TokenTotals)
    grand = TokenTotals()
    for rec in records:
        key = period_key(rec.timestamp, granularity, tz) if rec.timestamp else "unknown"
        by_period[key][rec.harness].add(rec)
        period_totals[key].add(rec)
        grand.add(rec)
    result = []
    for key in sorted(by_period):
        harnesses = sorted(by_period[key].items(), key=lambda kv: (-kv[1].total, kv[0]))
        result.append((key, harnesses, period_totals[key]))
    return result, grand


def summarize_by_model(records, *, sort_by="total"):
    """Aggregate records by (model, local), sorted by sort_by descending."""
    buckets: dict[tuple[str, bool], TokenTotals] = defaultdict(TokenTotals)
    harnesses: dict[tuple[str, bool], set[str]] = defaultdict(set)
    grand = TokenTotals()
    for rec in records:
        if rec.total == 0:
            continue
        key = (rec.model or "unknown", rec.local)
        buckets[key].add(rec)
        harnesses[key].add(rec.harness)
        grand.add(rec)
    rows = [
        {
            "model": model,
            "scope": "local" if is_local else "cloud",
            "harnesses": sorted(harnesses[(model, is_local)]),
            "totals": tot,
        }
        for (model, is_local), tot in sorted(
            buckets.items(),
            key=lambda kv: (-_sort_metric(kv[1], sort_by), -kv[1].total, kv[0][0]),
        )
    ]
    return rows, grand


def summarize_by_workspace(records, sessions_meta, *, sort_by="total", top=None, home=None):
    """Aggregate records by normalized workspace (repo root), sorted by sort_by descending."""
    buckets: dict[str, TokenTotals] = defaultdict(TokenTotals)
    harnesses: dict[str, set[str]] = defaultdict(set)
    ws_cache: dict[str, str] = {}
    grand = TokenTotals()
    for rec in records:
        if rec.total == 0:
            continue
        meta = sessions_meta.get((rec.harness, rec.session_id))
        ws = session_workspace(meta, home=home, cache=ws_cache)
        buckets[ws].add(rec)
        harnesses[ws].add(rec.harness)
        grand.add(rec)

    ordered = sorted(
        buckets.items(),
        key=lambda kv: (-_sort_metric(kv[1], sort_by), -kv[1].total, kv[0]),
    )
    shown = ordered[:top] if top is not None else ordered
    rows = [
        {"workspace": ws, "harnesses": sorted(harnesses[ws]), "totals": tot}
        for ws, tot in shown
    ]
    other = None
    if top is not None and len(ordered) > top:
        other_tot = TokenTotals()
        other_harnesses: set[str] = set()
        for ws, tot in ordered[top:]:
            other_tot.merge(tot)
            other_harnesses.update(harnesses[ws])
        other = {
            "workspace": f"Other ({len(ordered) - top} workspaces)",
            "count": len(ordered) - top,
            "harnesses": sorted(other_harnesses),
            "totals": other_tot,
        }
    return rows, other, grand, len(ordered)


def summarize_sessions(records, sessions_meta, *, sort_by="total", top=10):
    """Aggregate records by root user-facing session and return top N rows."""
    buckets: dict[tuple[str, str], TokenTotals] = defaultdict(TokenTotals)
    grand = TokenTotals()
    for rec in records:
        if rec.total == 0:
            continue
        key = (rec.harness, rec.session_id)
        buckets[key].add(rec)
        grand.add(rec)

    ordered = sorted(
        buckets.items(),
        key=lambda kv: (-_sort_metric(kv[1], sort_by), -kv[1].total, kv[0]),
    )
    rows = []
    for (harness, sid), tot in ordered[:top]:
        meta = sessions_meta.get((harness, sid))
        models = tot.models
        primary_model = max(models, key=lambda m: (models[m], m)) if models else "unknown"
        rows.append(
            {
                "harness": harness,
                "session_id": sid,
                "project": meta.project if meta else "",
                "title": meta.title if meta else "",
                "cwd": meta.cwd if meta else "",
                "subagent_count": meta.subagent_count if meta else 0,
                "model": primary_model,
                "totals": tot,
            }
        )
    return rows, grand, len(ordered)


def detect_efficiency_callouts(records, sessions_meta):
    """Identify high-leverage billing and context efficiency anomalies from records."""
    callouts: list[str] = []

    hm_buckets: dict[tuple[str, str], TokenTotals] = defaultdict(TokenTotals)
    h_buckets: dict[str, TokenTotals] = defaultdict(TokenTotals)
    for rec in records:
        hm_buckets[(rec.harness, rec.model)].add(rec)
        h_buckets[rec.harness].add(rec)

    low_cache = [
        (h, m, tot)
        for (h, m), tot in hm_buckets.items()
        if tot.input_total >= 500_000
        and tot.cache_hit_rate is not None
        and tot.cache_hit_rate < 0.50
    ]
    for h, m, tot in sorted(low_cache, key=lambda x: -x[2].input_fresh)[:3]:
        callouts.append(
            f"Low cache reuse: {h} ({m}) hit {100 * tot.cache_hit_rate:.1f}% "
            f"({tot.input_fresh:,} fresh input tokens)"
        )

    for h, tot in sorted(h_buckets.items(), key=lambda kv: -kv[1].cache_write_1h):
        if tot.cache_write >= 1_000_000 and tot.cache_write_1h / tot.cache_write >= 0.70:
            pct = 100.0 * tot.cache_write_1h / tot.cache_write
            callouts.append(
                f"1h cache-write tier: {h} wrote {pct:.0f}% of cache writes at 1h TTL "
                f"({tot.cache_write_1h:,} / {tot.cache_write:,})"
            )

    for h, tot in sorted(h_buckets.items(), key=lambda kv: -kv[1].reasoning):
        if (
            tot.output >= 250_000
            and tot.thinking_rate is not None
            and tot.thinking_rate >= 0.60
        ):
            callouts.append(
                f"Heavy reasoning share: {h} spent {100 * tot.thinking_rate:.1f}% of output "
                f"on thinking ({tot.reasoning:,} / {tot.output:,})"
            )

    sess_rows, _grand, _total_s = summarize_sessions(
        records, sessions_meta, sort_by="calls", top=5000
    )
    marathons = [r for r in sess_rows if r["totals"].calls >= 300]
    if marathons:
        top = marathons[0]
        t = top["totals"]
        label = top["title"] or top["project"] or top["session_id"][:12]
        callouts.append(
            f"Marathon sessions: {len(marathons)} session(s) exceeded 300 calls "
            f"(peak: {top['harness']} · {label}, {t.calls:,} calls, "
            f"{t.ctx_per_call / 1000:.0f}k ctx/call)"
        )

    return callouts

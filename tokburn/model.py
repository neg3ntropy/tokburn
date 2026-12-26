"""Canonical token usage model and billing invariants for tokburn.

Every adapter normalizes raw harness logs into disjoint billing buckets:
  input_fresh + cache_read + cache_write + output == total
Reasoning/thinking is a subset of output; cache_write_5m/1h are subsets of cache_write.
"""

from dataclasses import dataclass, field
from datetime import datetime

LOCAL_PROVIDERS = frozenset({"ollama", "lmstudio", "llamacpp", "llama.cpp", "vllm", "local"})
CLOUD_TAG_SUFFIXES = frozenset({"free", "thinking", "extended", "nitro", "floor", "online"})
CLOUD_PREFIXES = ("anthropic.", "amazon.", "meta.", "us.", "eu.", "apac.")


def is_local_model(model: str, provider: str = "") -> bool:
    """Return True when a model/provider represents local zero-cost inference."""
    if provider.strip().lower() in LOCAL_PROVIDERS:
        return True
    lower = model.strip().lower()
    if ":" not in lower or lower.startswith(CLOUD_PREFIXES):
        return False
    tag = lower.rsplit(":", 1)[1]
    return bool(tag) and tag not in CLOUD_TAG_SUFFIXES


@dataclass(frozen=True, slots=True)
class UsageRecord:
    """One normalized, deduplicated unit of LLM token consumption."""

    harness: str
    session_id: str
    model: str
    timestamp: datetime | None
    input_fresh: int
    cache_read: int
    cache_write: int
    output: int
    reasoning: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    calls: int = 1
    subagent: bool = False
    local: bool = False
    provider: str = ""
    account: str = ""
    billing_mode: str = ""
    native_cost_usd: float | None = None
    dedup_key: str = ""

    @property
    def input_total(self) -> int:
        return self.input_fresh + self.cache_read + self.cache_write

    @property
    def total(self) -> int:
        return self.input_total + self.output


@dataclass(slots=True)
class SessionMeta:
    """Human-readable metadata for a root user-facing session."""

    harness: str
    session_id: str
    title: str = ""
    project: str = ""
    cwd: str = ""
    subagent_count: int = 0


@dataclass(slots=True)
class HarnessStatus:
    """Discovery and health summary for one harness source."""

    harness: str
    root: str
    present: bool
    kind: str = "supported"
    files: int = 0
    warnings: list[str] = field(default_factory=list)
    note: str = ""


@dataclass(slots=True)
class AdapterResult:
    """Output returned by one harness adapter."""

    records: list[UsageRecord] = field(default_factory=list)
    sessions: dict[tuple[str, str], SessionMeta] = field(default_factory=dict)
    statuses: list[HarnessStatus] = field(default_factory=list)


@dataclass(slots=True)
class TokenTotals:
    """Additive rollup across any slice of UsageRecord items."""

    input_fresh: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    output: int = 0
    reasoning: int = 0
    calls: int = 0
    subagent_calls: int = 0
    native_cost_usd: float | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    sessions: set[tuple[str, str]] = field(default_factory=set)
    models: dict[str, int] = field(default_factory=dict)

    def add(self, rec: UsageRecord) -> None:
        self.input_fresh += rec.input_fresh
        self.cache_read += rec.cache_read
        self.cache_write += rec.cache_write
        self.cache_write_5m += rec.cache_write_5m
        self.cache_write_1h += rec.cache_write_1h
        self.output += rec.output
        self.reasoning += rec.reasoning
        self.calls += rec.calls
        if rec.subagent:
            self.subagent_calls += rec.calls
        if rec.native_cost_usd is not None:
            self.native_cost_usd = (self.native_cost_usd or 0.0) + rec.native_cost_usd
        if rec.timestamp is not None:
            if self.first_ts is None or rec.timestamp < self.first_ts:
                self.first_ts = rec.timestamp
            if self.last_ts is None or rec.timestamp > self.last_ts:
                self.last_ts = rec.timestamp
        if rec.session_id:
            self.sessions.add((rec.harness, rec.session_id))
        if rec.model and rec.total > 0:
            self.models[rec.model] = self.models.get(rec.model, 0) + rec.total

    def merge(self, other: "TokenTotals") -> None:
        self.input_fresh += other.input_fresh
        self.cache_read += other.cache_read
        self.cache_write += other.cache_write
        self.cache_write_5m += other.cache_write_5m
        self.cache_write_1h += other.cache_write_1h
        self.output += other.output
        self.reasoning += other.reasoning
        self.calls += other.calls
        self.subagent_calls += other.subagent_calls
        if other.native_cost_usd is not None:
            self.native_cost_usd = (self.native_cost_usd or 0.0) + other.native_cost_usd
        if other.first_ts is not None and (
            self.first_ts is None or other.first_ts < self.first_ts
        ):
            self.first_ts = other.first_ts
        if other.last_ts is not None and (
            self.last_ts is None or other.last_ts > self.last_ts
        ):
            self.last_ts = other.last_ts
        self.sessions.update(other.sessions)
        for model, tokens in other.models.items():
            self.models[model] = self.models.get(model, 0) + tokens

    @property
    def input_total(self) -> int:
        return self.input_fresh + self.cache_read + self.cache_write

    @property
    def total(self) -> int:
        return self.input_total + self.output

    @property
    def cache_hit_rate(self) -> float | None:
        if self.input_total <= 0:
            return None
        return self.cache_read / self.input_total

    @property
    def thinking_rate(self) -> float | None:
        if self.output <= 0:
            return None
        return self.reasoning / self.output

    @property
    def ctx_per_call(self) -> float:
        return self.input_total / self.calls if self.calls > 0 else 0.0

    @property
    def span_days(self) -> int:
        if self.first_ts is None or self.last_ts is None:
            return 0
        delta = (self.last_ts - self.first_ts).total_seconds()
        return max(1, int(delta // 86400) + 1)

    @property
    def tokens_per_day(self) -> float:
        days = self.span_days
        return self.total / days if days > 0 else 0.0

    def to_dict(self) -> dict:
        return {
            "sessions": len(self.sessions),
            "calls": self.calls,
            "subagent_calls": self.subagent_calls,
            "input_fresh": self.input_fresh,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
            "cache_write_5m": self.cache_write_5m,
            "cache_write_1h": self.cache_write_1h,
            "input_total": self.input_total,
            "output": self.output,
            "reasoning": self.reasoning,
            "total": self.total,
            "cache_hit_rate": (
                None if self.cache_hit_rate is None else round(self.cache_hit_rate, 4)
            ),
            "thinking_rate": (
                None if self.thinking_rate is None else round(self.thinking_rate, 4)
            ),
            "ctx_per_call": round(self.ctx_per_call, 1),
            "span_days": self.span_days,
            "tokens_per_day": round(self.tokens_per_day, 1),
            "first_timestamp": self.first_ts.isoformat() if self.first_ts else None,
            "last_timestamp": self.last_ts.isoformat() if self.last_ts else None,
            "native_cost_usd": (
                None if self.native_cost_usd is None else round(self.native_cost_usd, 6)
            ),
        }

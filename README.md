# tokburn

Accurate, zero-dependency token burn audit across local AI coding agent harnesses.

`tokburn` reads the local logs and SQLite stores already written by your AI agents, normalizes
every harness's incompatible token schema into **disjoint billing buckets**, deduplicates
streaming/multi-block and forked-session copies, and rolls subagents into their **root
user-facing sessions**.

## Billing Model

Every row sums horizontally and every column sums vertically:

```text
Fresh In + Cache Read + Cache Write + Output == Total
```

- **Fresh In**: uncached input tokens (1× input rate)
- **Cache Read**: prompt cache hits (discounted input rate)
- **Cache Write**: prompt cache creation (surcharged input rate; `models` shows `5m`/`1h` TTL
  splits when logged)
- **Output**: total generated tokens (highest rate)
- **Think**: reasoning/thinking tokens — a *subset* of Output, shown for visibility and never
  double-counted
- **Volume & intensity indicators**: user-facing `Sessions`, API `Calls`, `Cache%`, `Think%`,
  `Ctx/call` (average context size per call), `Share%`, period-over-period `Δ%`, observed
  retention `Span`, and `Tok/day` burn rate

Models are tagged `cloud` or `local` (e.g. Ollama), and `--json` preserves timestamps,
provider/account/billing metadata, and any harness-logged native cost so future per-token or
per-cycle costing layers can build on top without re-parsing logs.

## Supported Harnesses

| Harness | Data source | Verified semantics & deduplication |
| --- | --- | --- |
| **Claude Code** | `~/.claude/projects/**/*.jsonl` (incl. `subagents/`) | Global dedup on `(message.id, requestId)` keeping max per counter and resolving cross-file fork ownership by provenance; disjoint Anthropic buckets + `5m`/`1h` cache writes; subagents rolled into parent session |
| **Antigravity CLI** | `~/.gemini/antigravity-cli/` | `transcript.jsonl` + `conversations/*.db` protobuf step metadata (`thinking_tokens` & `response_id` dedup); child conversations rolled into root via `conversation_summaries.db` |
| **Antigravity App** | `~/.gemini/antigravity/` | Separate row from CLI; same schema, globally deduped by `response_id` |
| **Grok CLI** | `~/.grok/sessions/*/*/usage.json` | Per-turn `turns[]` with global dedup removing forked pre-fork turns; `inputTokens` includes cached reads |
| **GitHub Copilot** | `~/.copilot/session-store.db` | `assistant_usage_events` deduped on `event_id`; `input_tokens` includes `cache_read` + `cache_write` |
| **Codex** | `~/.codex/sessions/**/*.jsonl` + `state_5.sqlite` | `token_usage_record` deduped on `response_id`, reconciled per call with legacy `token_count` deltas (cross-file fingerprinted); child threads rolled into root via `thread_spawn_edges` |
| **Hermes Agent** | `~/.hermes/state.db` + `~/.hermes/profiles/*/state.db` | Separate row per profile; cumulative `session_model_usage` (main + auxiliary tasks, disjoint `CanonicalUsage` buckets) attributed to `last_seen` (no per-call timestamps; multi-day sessions emit warnings in `doctor` / `--warnings`) |
| **Cline** | `~/.cline/data/db/hub-events-hub-production.db` + `sessions.db` | `usage.updated` deltas deduped on `eventId`; subagents rolled into parent session |
| **Pi** | `~/.pi/agent/sessions/**/*.jsonl` | Assistant `message.usage` deduped on entry `id` |
| **Cursor** | `~/.cursor/` | Reported by `tokburn doctor` as `no-telemetry` (local transcripts do not log tokens) |

Additional Claude, Codex, and Grok accounts registered under Omarchy's
`$XDG_STATE_HOME/omarchy/agents/accounts/*.json` are discovered automatically.

## Install

Needs `git` and Python 3.12 or newer — **standard library only, zero PyPI dependencies** (for
both running and testing). The installer also needs bash 4.4+ and `curl`:

```sh
bash <(curl -fsSL https://raw.githubusercontent.com/neg3ntropy/tokburn/main/install.sh)
```

It clones into `$XDG_DATA_HOME/tokburn` (`~/.local/share/tokburn`), writes a launcher to
`~/.local/bin/tokburn`, optionally installs bash completion and the agent skill, and never
edits `~/.bashrc`. Run `~/.local/share/tokburn/install.sh --uninstall` to remove what it
installed.

Or run directly from a checkout:

```sh
git clone https://github.com/neg3ntropy/tokburn.git ~/.local/share/tokburn
export PATH="$HOME/.local/share/tokburn/bin:$PATH"
```

## Usage

```sh
tokburn                              # this week's billing + volume summary (from Monday)
tokburn --last-week                  # the previous Monday-to-Sunday week
tokburn --all                        # everything still retained in the logs
tokburn report --human               # 7-day executive digest with prior-period Δ% & callouts
tokburn report --last 30d --cloud    # 30-day cloud-only briefing
tokburn --last 7d                    # apples-to-apples 7-day rolling window
tokburn --this-month --cloud         # current month, cloud-billed models only
tokburn monthly                      # time-first monthly breakdown with period Δ%
tokburn weekly --human               # ISO-week velocity with compact units & Δ%
tokburn daily                        # last 14 days (use --all for full history)
tokburn models --sort output         # model breakdown (cloud/local, Think%, 5m/1h TTL)
tokburn workspaces                   # breakdown by normalized workspace / git repo root
tokburn workspaces --top 10 --human  # top 10 workspaces with "Other" rollup
tokburn sessions --top 15            # top 15 user-facing sessions (subagents rolled up)
tokburn sessions --sort fresh        # heaviest sessions by uncached input
tokburn doctor                       # discovered harnesses, retention spans, warnings
tokburn summary --json               # single-line JSON (also JSON=1)
```

### Shared Filters & Modes

| Option | Effect |
| --- | --- |
| `--today`, `--last <Nd\|Nh>` | Rolling window (`7d`, `30d`, `24h`) or today |
| `--this-week`, `--last-week` | Monday-to-Sunday week; `--this-week` is the default for `summary`, `models`, `workspaces`, and `sessions` |
| `--month YYYY-MM`, `--this-month`, `--last-month` | Calendar month window |
| `--since YYYY-MM-DD`, `--until YYYY-MM-DD` | Inclusive date bounds |
| `--all` | All retained logs instead of the default window (this week; `daily` 14d, `report` 7d; `monthly`/`weekly` already show all) |
| `--utc` | Interpret date boundaries and print times in UTC (default: local time) |
| `--harness <name>` | Substring filter, repeatable or comma-separated (e.g. `--harness claude,agy`) |
| `--model <substr>` | Model substring filter |
| `--workspace <substr>` | Workspace / repo path substring filter |
| `--cloud` / `--local` | Restrict to cloud APIs or local models (e.g. Ollama) |
| `--top <N>`, `--sort <key>` | Rank by `total`, `fresh`, `output`, or `calls` (`summary`/`models`/`workspaces`/`sessions`); `--top` caps `sessions`/`workspaces` |
| `--human` | Compact SI suffixes (`3.16B`, `102.1M`) instead of exact integers |
| `--json` (`JSON=1`) | Single-line JSON output |
| `--warnings` | Print skipped/malformed file warnings to stderr |

## Tests

```sh
tests/run -v
```

Runs every test in parallel and enforces 100% line coverage across `tokburn/` using Python
3.12's `sys.monitoring` — zero external test dependencies.

## License

Licensed under the [GNU Lesser General Public License v3.0 or later](COPYING.LESSER)
(LGPL-3.0-or-later; see also [COPYING](COPYING)).

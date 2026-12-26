---
name: tokburn
description: >-
  Audit AI coding agent token burn across local harnesses (Claude Code,
  Antigravity CLI/App, Grok CLI, GitHub Copilot, Codex, Hermes Agent, Cline,
  Pi) with billing-aligned disjoint buckets, time windows, model breakdowns,
  and top user-facing sessions.
---

# tokburn

Use `tokburn` to inspect local token usage accurately across installed AI agent harnesses.

## Core Commands

- `tokburn` / `tokburn summary` — current week (from Monday) by default; per-harness billing buckets (`Fresh In`, `Cache Read`, `Cache Write`, `Output`, `Think`, `Total`) plus volume & intensity (`Sessions`, `Calls`, `Cache%`, `Ctx/call`, `Share%`, `Span`, `Tok/day`)
- `tokburn report [--last 7d|30d|--all]` — executive digest with prior-period `Δ%`, harness/workspace/model/session rollups, Pareto share, and automatic efficiency callouts
- `tokburn monthly` / `weekly` / `daily` — time-first period breakdown with `Δ%` (`daily` defaults to `--last 14d`; pass `--all` for full history)
- `tokburn models [--sort total|fresh|output|calls]` — model-level billing table tagged `cloud` vs `local`, showing `Think%` and `5m`/`1h` cache-write tiers when present
- `tokburn workspaces [--top N] [--sort total|fresh|output|calls]` — workspace/git-repo grouped stats (normalizing `file://`, symlinks, and subdirectories)
- `tokburn sessions [--top N] [--sort total|fresh|output|calls]` — top user-facing sessions with `Ctx/call` (subagents always rolled into their root session)
- `tokburn doctor` — discovered harnesses, retention spans, warnings, and tools lacking local telemetry (e.g. Cursor)

## Filters & Modes

All reporting commands compose the same filters:
- Time: `--today`, `--this-week`, `--last-week`, `--last 7d` / `30d` / `24h`, `--month YYYY-MM`, `--this-month`, `--last-month`, `--since YYYY-MM-DD`, `--until YYYY-MM-DD`, `--all`, `--utc`
- Default window with no time flag: the current week from Monday (`summary`, `models`, `workspaces`, `sessions`), last 14d (`daily`), last 7d (`report`), all retained (`monthly`, `weekly`); pass `--all` for full history
- Scope: `--harness <name>`, `--model <substr>`, `--workspace <substr>`, `--cloud`, `--local`
- Output: `--human` (compact units), `--json` (`JSON=1`), `--warnings`

## Accounting Rules

- `Fresh In + Cache Read + Cache Write + Output == Total` (strictly disjoint)
- `Think` (reasoning) is a subset of `Output` and is never double-counted
- Subagents roll up into their root user-facing session

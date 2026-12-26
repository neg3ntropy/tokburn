# Changelog

All notable changes to `tokburn` are documented here.

## Unreleased

### Added
- Zero-dependency Python 3.12+ token audit tool (`tokburn`) under LGPL-3.0-or-later.
- Disjoint 4-bucket billing model (`Fresh In`, `Cache Read`, `Cache Write`, `Output`) plus
  `Think` / `Think%` subset, `5m`/`1h` cache-write tier tracking, `cloud`/`local` tagging,
  and volume/intensity indicators (`Sessions`, `Calls`, `Cache%`, `Ctx/call`, `Share%`,
  `Span`, `Tok/day`, period-over-period `Δ%`).
- Adapters for Claude Code, Antigravity CLI, Antigravity App, Grok CLI, GitHub Copilot,
  Codex, Hermes Agent (default + named profiles), Cline, Pi, Omarchy multi-account discovery,
  and Cursor no-telemetry detection.
- Root user-facing session roll-up for subagents across every harness.
- Commands: `summary` (default), `report` (executive digest with prior-period `Δ%` and
  automatic efficiency callouts), `monthly`, `weekly`, `daily`, `models`, `workspaces`,
  `sessions`, `doctor`, `completion bash`, `help`, and `--version`.
- Orthogonal time (`--today`, `--last`, `--month`, `--this-month`, `--last-month`, `--since`,
  `--until`, `--all`, `--utc`) and scope (`--harness`, `--model`, `--workspace`, `--cloud`,
  `--local`) filters with `--human`, `--json` (`JSON=1`), and `--warnings`.
- `install.sh` installer/uninstaller, agent skill (`skills/tokburn/SKILL.md`), and parallel test
  runner with 100% line coverage gate (`tests/run`).

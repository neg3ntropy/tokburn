# Contributing

Pull requests are welcome. `main` is a linear history of commits, each passing the test and
coverage gate.

## Guidelines

- **Zero runtime and test dependencies**: keep `tokburn/` and `tests/` on the Python 3.12+
  standard library alone.
- **One change per commit**: complete with tests and docs, making sense on its own to a reader
  of `main`.
- **Commit subjects**: one imperative sentence-case line with no type prefix and no trailing
  period. If contributing with `wl`, [`hooks/commit-msg`](hooks/commit-msg) adds the workline
  tag when `git config core.hooksPath hooks` is configured.
- **Tests and 100% coverage**: run `tests/run -v` before pushing. Every test must pass and
  every executable line of `tokburn/` must run.
- **Formatting**: Ruff with `line-length = 95` (see [`pyproject.toml`](pyproject.toml)).

## Adding a Harness Adapter

1. Add a module under `tokburn/adapters/<name>.py` returning an `AdapterResult`.
2. Verify each bucket's exact semantics against raw logs (whether `input` includes cached
   tokens, whether `reasoning`/`thinking` is nested inside `output`, and how multi-block or
   forked records deduplicate).
3. Always roll subagent/child records up to their root user-facing session (`resolve_root`).
4. Preserve native splits (distinct apps, profiles, or accounts) and tag local models via
   `is_local_model`.
5. Register the adapter in `tokburn/adapters/__init__.py` and cover its normal and fault paths
   under `tests/`.

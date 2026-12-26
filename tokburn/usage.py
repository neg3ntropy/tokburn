"""Help text for tokburn, derived from each command's docstring and OPTS."""

from .commands import COMMANDS, GROUPS

# option: (value, environment form, effect)
OPTIONS = {
    "--today": ("", "", "restrict to today in local time (or UTC with --utc)"),
    "--this-week": ("", "", "restrict to the current week from Monday (the usual default)"),
    "--last-week": ("", "", "restrict to the previous Monday-to-Sunday week"),
    "--last": ("<Nd|Nh>", "", "rolling window, e.g. 7d, 30d, 24h"),
    "--month": ("YYYY-MM", "", "restrict to one calendar month"),
    "--this-month": ("", "", "restrict to the current calendar month"),
    "--last-month": ("", "", "restrict to the previous calendar month"),
    "--since": ("YYYY-MM-DD", "", "start date, inclusive"),
    "--until": ("YYYY-MM-DD", "", "end date, inclusive"),
    "--all": ("", "", "include all retained logs instead of the default window"),
    "--utc": ("", "", "interpret date boundaries and display times in UTC"),
    "--harness": ("<name>", "", "filter by harness substring (repeatable or comma-separated)"),
    "--model": ("<substr>", "", "filter by model substring"),
    "--workspace": ("<substr>", "", "filter by workspace/project path substring"),
    "--cloud": ("", "", "only cloud-billed models"),
    "--local": ("", "", "only local models (e.g. Ollama)"),
    "--top": ("<N>", "", "limit rows (sessions default 10; workspaces all unless set)"),
    "--sort": ("<key>", "", "rank rows by total, fresh, output, or calls"),
    "--human": ("", "", "format token counts with compact SI suffixes (M/B)"),
    "--json": ("", "JSON=1", "print one JSON object on a single line"),
    "--warnings": ("", "", "print skipped/malformed file warnings to stderr"),
}


def _summary(handler) -> str:
    return handler.__doc__.splitlines()[0].split(": ", 1)[1].rstrip(".")


def overview() -> str:
    lines = ["usage: tokburn [command] [options]"]
    for title, commands in GROUPS.items():
        lines += ["", f"{title}:"]
        lines += [f"  {name:<10} {_summary(h)}" for name, h in commands.items()]
    lines += [
        "",
        "Shell:",
        "  completion bash   print the bash completion script",
        "",
        "Running `tokburn` with no command runs `summary`. `tokburn <command> --help`",
        "lists its options. Token buckets are disjoint (Fresh In + Cache Read +",
        "Cache Write + Output = Total); Think is a subset of Output. Subagents roll",
        "into their root user-facing session.",
        "",
        "With no time flag, reports cover the current week from Monday; daily",
        "covers the last 14d, report the last 7d, monthly and weekly all logs.",
    ]
    return "\n".join(lines)


def command(name: str) -> str:
    handler = COMMANDS[name]
    lines = [
        f"usage: tokburn {name} [options]",
        "",
        _summary(handler),
    ]
    rows = []
    for option, (value, env, effect) in OPTIONS.items():
        if option not in handler.OPTS:
            continue
        flag = f"{option} {value}".rstrip()
        rows.append((flag, effect + (f" [{env}]" if env else "")))
    if rows:
        width = max(len(flag) for flag, _ in rows)
        lines += ["", *(f"  {flag:<{width}}  {effect}" for flag, effect in rows)]
    return "\n".join(lines)


def completion() -> str:
    return (
        "usage: tokburn completion <shell>\n\nprint the completion script for a shell (bash)"
    )

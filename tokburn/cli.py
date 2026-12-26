"""CLI argument parsing, environment mode resolution, and dispatch for tokburn."""

import os
import signal
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import completion, usage
from .commands import COMMANDS
from .version import read_version

HELP = {"-h", "--help"}
SIGNALS = (signal.SIGINT, signal.SIGTERM)

BOOL_FLAGS = {
    "--today": ("today", True),
    "--this-week": ("this_week", True),
    "--last-week": ("last_week", True),
    "--this-month": ("this_month", True),
    "--last-month": ("last_month", True),
    "--all": ("all_time", True),
    "--utc": ("utc", True),
    "--cloud": ("cloud", True),
    "--local": ("local", True),
    "--human": ("human", True),
    "--json": ("json", True),
    "--warnings": ("warnings", True),
}

# option: (attribute of Options, allowed choices or None)
VALUE_FLAGS = {
    "--last": ("last", None),
    "--month": ("month", None),
    "--since": ("since", None),
    "--until": ("until", None),
    "--harness": ("harnesses", None),
    "--model": ("model", None),
    "--workspace": ("workspace", None),
    "--top": ("top", None),
    "--sort": ("sort", ("total", "fresh", "output", "calls")),
}


@dataclass
class Options:
    """Resolved CLI and environment options for a command."""

    today: bool = False
    this_week: bool = False
    last_week: bool = False
    last: str = ""
    month: str = ""
    this_month: bool = False
    last_month: bool = False
    since: str = ""
    until: str = ""
    all_time: bool = False
    utc: bool = False
    harnesses: list[str] = field(default_factory=list)
    model: str = ""
    workspace: str = ""
    cloud: bool = False
    local: bool = False
    top: int = 10
    top_explicit: int | None = None
    sort: str = "total"
    human: bool = False
    json: bool = False
    warnings: bool = False


class UsageError(Exception):
    """A command line tokburn cannot run: prints reason to stderr and exits 2."""


class Interrupted(Exception):  # pragma: no cover
    """Raised when SIGINT or SIGTERM interrupts execution."""

    def __init__(self, signum: int) -> None:
        self.signum = signum


def _on_signal(signum, _frame):  # pragma: no cover
    raise Interrupted(signum)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    prev = {}
    for sig in SIGNALS:
        if signal.getsignal(sig) != signal.SIG_IGN:
            prev[sig] = signal.signal(sig, _on_signal)
    try:
        if not argv:
            return _dispatch("summary", [])
        if argv[0] in HELP or argv[0] == "--version":
            return _dispatch(argv[0], argv[1:])
        if argv[0].startswith("-"):
            return _dispatch("summary", argv)
        return _dispatch(argv[0], argv[1:])
    except UsageError as exc:
        print(f"tokburn: {exc}", file=sys.stderr)
        return 2
    except Interrupted as exc:  # pragma: no cover
        return 128 + exc.signum
    finally:
        for sig, handler in prev.items():
            signal.signal(sig, handler)


def _dispatch(cmd: str, args: list[str]) -> int:
    if cmd == "--version":
        if args:
            raise UsageError("--version takes no arguments")
        ver = read_version(Path(__file__).resolve().parent)
        print(f"tokburn {ver}" if ver else "tokburn")
        return 0
    if cmd == "help" or cmd in HELP:
        return _help(args[0] if args else None)
    if HELP & set(args):
        return _help(cmd)
    if cmd == "completion":
        if len(args) != 1:
            raise UsageError("completion requires a shell (bash)")
        if args[0] != "bash":
            raise UsageError(f"unknown shell {args[0]}, expected bash")
        print(completion.bash(VALUE_FLAGS, HELP))
        return 0
    if cmd not in COMMANDS:
        raise UsageError(f"unknown command {cmd}, see tokburn --help")

    handler = COMMANDS[cmd]
    opts = _parse_options(cmd, handler, args)
    try:
        return handler.run(opts)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc


def _help(cmd: str | None) -> int:
    if cmd is None:
        print(usage.overview())
    elif cmd == "completion":
        print(usage.completion())
    elif cmd in COMMANDS:
        print(usage.command(cmd))
    else:
        raise UsageError(f"unknown command {cmd}, see tokburn --help")
    return 0


def _parse_options(cmd: str, handler, args: list[str]) -> Options:
    opts = Options()
    it = iter(args)
    for arg in it:
        if arg not in handler.OPTS:
            raise UsageError(f"unexpected {arg}, see tokburn {cmd} --help")
        if arg in BOOL_FLAGS:
            setattr(opts, *BOOL_FLAGS[arg])
        else:
            value = next(it, None)
            if value is None:
                raise UsageError(f"{arg} needs a value")
            _set_value(opts, arg, value)

    if os.environ.get("JSON") == "1" and "--json" in handler.OPTS:
        opts.json = True
    return opts


def _set_value(opts: Options, option: str, value: str) -> None:
    attr, choices = VALUE_FLAGS[option]
    if option == "--harness":
        for part in value.split(","):
            if part.strip():
                opts.harnesses.append(part.strip())
        return
    if option == "--top":
        try:
            n = int(value)
        except ValueError as exc:
            raise UsageError(f"--top requires a positive integer, got {value!r}") from exc
        if n <= 0:
            raise UsageError(f"--top requires a positive integer, got {value!r}")
        opts.top = n
        opts.top_explicit = n
        return
    if choices and value not in choices:
        raise UsageError(f"{option} takes one of {', '.join(choices)}, got {value!r}")
    setattr(opts, attr, value)

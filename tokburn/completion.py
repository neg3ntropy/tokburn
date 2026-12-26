"""Bash completion script generation, derived from tokburn's commands and options."""

from .commands import COMMANDS


def bash(value_flags: dict, help_flags: set[str]) -> str:
    all_cmds = " ".join(sorted([*COMMANDS, "completion", "help"]))
    help_targets = " ".join(sorted([*COMMANDS, "completion"]))
    value_patterns = []
    value_cases = []
    cmd_cases = []

    for name in sorted(COMMANDS):
        handler = COMMANDS[name]
        opts = " ".join(sorted(handler.OPTS | help_flags))
        for opt in sorted(handler.OPTS & value_flags.keys()):
            value_patterns.append(f"{name}:{opt}")
            _, choices = value_flags[opt]
            if choices:
                value_cases.append(
                    f'      {name}:{opt}) _tokburn_reply -W "{" ".join(choices)}" -- "$cur" ;;'
                )
            else:
                value_cases.append(f"      {name}:{opt}) COMPREPLY=() ;;")
        cmd_cases.append(f'    {name})\n      _tokburn_reply -W "{opts}" -- "$cur"\n      ;;')

    help_opts = " ".join(sorted(help_flags))
    top_opts = " ".join(sorted(COMMANDS["summary"].OPTS | help_flags | {"--version"}))
    return "\n".join(
        [
            "# bash completion for tokburn",
            "",
            "_tokburn_reply() {",
            "  local line",
            "  COMPREPLY=()",
            "  while IFS= read -r line; do",
            '    COMPREPLY+=("$line")',
            '  done < <(compgen "$@")',
            "}",
            "",
            "_tokburn() {",
            "  COMPREPLY=()",
            '  local cur="${COMP_WORDS[COMP_CWORD]}"',
            '  local cword="$COMP_CWORD"',
            "",
            "  if ((cword == 1)); then",
            '    if [[ "$cur" == -* ]]; then',
            f'      _tokburn_reply -W "{top_opts}" -- "$cur"',
            "    else",
            f'      _tokburn_reply -W "{all_cmds}" -- "$cur"',
            "    fi",
            "    return",
            "  fi",
            "",
            '  local cmd="${COMP_WORDS[1]}"',
            "  local start=2",
            '  if [[ "$cmd" == -* ]]; then',
            '    cmd="summary"',
            "    start=1",
            "  fi",
            "",
            '  local i w expect_val="" has_pos=0',
            "  for ((i = start; i < cword; i++)); do",
            '    w="${COMP_WORDS[i]}"',
            '    if [[ -n "$expect_val" ]]; then',
            '      expect_val=""',
            "      continue",
            "    fi",
            '    case "$cmd:$w" in',
            f"      {' | '.join(value_patterns)})",
            '        expect_val="$w"',
            "        ;;",
            "      *:*)",
            '        [[ "$w" != -* ]] && has_pos=1',
            "        ;;",
            "    esac",
            "  done",
            "",
            '  if [[ -n "$expect_val" ]]; then',
            '    case "$cmd:$expect_val" in',
            *value_cases,
            "    esac",
            "    return",
            "  fi",
            "",
            '  case "$cmd" in',
            "    help)",
            '      if [[ "$cur" == -* ]]; then',
            f'        _tokburn_reply -W "{help_opts}" -- "$cur"',
            "      elif ((!has_pos)); then",
            f'        _tokburn_reply -W "{help_targets}" -- "$cur"',
            "      fi",
            "      ;;",
            "    completion)",
            '      if [[ "$cur" == -* ]]; then',
            f'        _tokburn_reply -W "{help_opts}" -- "$cur"',
            "      elif ((!has_pos)); then",
            '        _tokburn_reply -W "bash" -- "$cur"',
            "      fi",
            "      ;;",
            *cmd_cases,
            "  esac",
            "}",
            "",
            "complete -F _tokburn tokburn",
        ]
    )

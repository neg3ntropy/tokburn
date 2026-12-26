"""Command registry and help groupings for tokburn."""

from . import doctor, models, period, report, sessions, summary, workspaces

GROUPS = {
    "Reports": {
        "summary": summary,
        "report": report,
        "monthly": period.Monthly,
        "weekly": period.Weekly,
        "daily": period.Daily,
        "models": models,
        "workspaces": workspaces,
        "sessions": sessions,
    },
    "Diagnostics": {
        "doctor": doctor,
    },
}

COMMANDS = {name: handler for group in GROUPS.values() for name, handler in group.items()}

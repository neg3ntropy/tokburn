"""The version `tokburn --version` prints.

Derived from `git describe` of the checkout (annotated tags only), dropping any
caller GIT_DIR or GIT_WORK_TREE so git inspects tokburn's own repository.
"""

import os
import subprocess
from pathlib import Path


def read_version(directory: Path) -> str:
    """Return `git describe` of directory, or empty string when untagged."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE")}
    try:
        proc = subprocess.run(
            ["git", "-C", str(directory), "describe"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
    except OSError:  # pragma: no cover
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""

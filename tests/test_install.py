"""Tests for install.sh (--uninstall, bash completions, agent skill)."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import fixture


class TestInstall(unittest.TestCase):
    def test_install_and_uninstall_from_local_repo(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            origin = root / "origin.git"
            work = root / "work"
            home = root / "home"
            home.mkdir()

            # Build a tiny local bare repo containing tokburn checkout
            shutil.copytree(
                fixture.ROOT,
                work,
                ignore=shutil.ignore_patterns(".git", "build", "__pycache__", "*.pyc"),
            )
            env = {
                **os.environ,
                "HOME": str(home),
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "t@example.com",
            }
            subprocess.run(
                ["git", "-C", str(work), "init", "-b", "main"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(["git", "-C", str(work), "add", "."], check=True, env=env)
            subprocess.run(
                ["git", "-C", str(work), "commit", "-m", "Init"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                ["git", "clone", "--bare", str(work), str(origin)],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            install_sh = str(fixture.ROOT / "install.sh")
            env["TOKBURN_REPO"] = str(origin)
            env["XDG_DATA_HOME"] = str(home / ".local" / "share")

            p = subprocess.run(
                ["bash", install_sh],
                input="main\nbash\nyes\n",
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            launcher = home / ".local" / "bin" / "tokburn"
            comp = home / ".local" / "share" / "bash-completion" / "completions" / "tokburn"
            skill = home / ".agents" / "skills" / "tokburn"
            self.assertTrue(launcher.is_file())
            self.assertTrue(comp.is_file())
            self.assertTrue(skill.is_symlink())

            # Launcher executes cleanly
            run_p = subprocess.run(
                [str(launcher), "--version"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(run_p.returncode, 0, run_p.stderr)
            self.assertTrue(run_p.stdout.startswith("tokburn"))

            # Uninstall cleans up launcher, completion, and skills
            u = subprocess.run(
                ["bash", install_sh, "--uninstall"],
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(u.returncode, 0, u.stderr)
            self.assertFalse(launcher.exists())
            self.assertFalse(comp.exists())
            self.assertFalse(skill.is_symlink())

    def test_update_lists_refs_from_existing_origin(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            origin = root / "origin.git"
            other = root / "other.git"
            work = root / "work"
            home = root / "home"
            home.mkdir()

            shutil.copytree(
                fixture.ROOT,
                work,
                ignore=shutil.ignore_patterns(".git", "build", "__pycache__", "*.pyc"),
            )
            env = {
                **os.environ,
                "HOME": str(home),
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "t@example.com",
            }
            subprocess.run(
                ["git", "-C", str(work), "init", "-b", "main"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(["git", "-C", str(work), "add", "."], check=True, env=env)
            subprocess.run(
                ["git", "-C", str(work), "commit", "-m", "Init"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # Bare "other" repo only has main (and upstream-only branch)
            subprocess.run(
                ["git", "clone", "--bare", str(work), str(other)],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # Add an origin-only branch to work, then clone bare origin
            subprocess.run(
                ["git", "-C", str(work), "checkout", "-b", "origin-only"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            (work / "ORIGIN_MARKER").write_text("ok\n", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(work), "add", "ORIGIN_MARKER"], check=True, env=env
            )
            subprocess.run(
                ["git", "-C", str(work), "commit", "-m", "Origin branch"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                ["git", "clone", "--bare", str(work), str(origin)],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            install_sh = str(fixture.ROOT / "install.sh")
            env["XDG_DATA_HOME"] = str(home / ".local" / "share")

            # Initial install from origin on main
            env["TOKBURN_REPO"] = str(origin)
            p1 = subprocess.run(
                ["bash", install_sh],
                input="main\nnone\nno\n",
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)

            # Update with TOKBURN_REPO pointing elsewhere still lists/selects origin-only
            env["TOKBURN_REPO"] = str(other)
            p2 = subprocess.run(
                ["bash", install_sh],
                input="origin-only\nnone\nno\n",
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(p2.returncode, 0, p2.stderr)
            installed_dir = home / ".local" / "share" / "tokburn"
            self.assertTrue((installed_dir / "ORIGIN_MARKER").is_file())
            branch = subprocess.run(
                ["git", "-C", str(installed_dir), "branch", "--show-current"],
                text=True,
                capture_output=True,
                env=env,
                check=True,
            ).stdout.strip()
            self.assertEqual(branch, "origin-only")

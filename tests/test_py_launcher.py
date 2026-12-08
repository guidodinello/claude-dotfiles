"""Tests for .claude/scripts/py, the launcher the hooks run Python through.
Run: python3 -m unittest discover -s tests

Each test puts stub interpreters in a throwaway dir and runs the launcher with PATH set
to that dir alone, so the machine's real Pythons never take part. A stub answers the
launcher's version probe with its configured exit code and otherwise prints its name and
arguments, which shows which one the launcher exec'd."""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parent.parent / ".claude" / "scripts" / "py"
_min = re.search(r"^MIN_MINOR=(\d+)$", LAUNCHER.read_text(), re.M)
if _min is None:
    raise RuntimeError(f"no MIN_MINOR= line in {LAUNCHER}")
MIN_MINOR = int(_min.group(1))

GOOD = 0  # probe passes: new enough
OLD = 1  # probe fails: too old
SHIM = 127  # every call fails, like a pyenv shim in a folder pinned to another version


class LauncherTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def stub(self, name: str, probe_exit: int) -> None:
        run = "exit 127" if probe_exit == SHIM else f'echo "{name} $*"'
        path = self.bin / name
        path.write_text(
            "#!/bin/sh\n"
            f'case "$*" in *version_info*) exit {probe_exit} ;; esac\n'
            f"{run}\n"
        )
        path.chmod(0o755)

    def run_launcher(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["/bin/sh", str(LAUNCHER), "-I", "script.py", "arg"],
            capture_output=True,
            text=True,
            env={"PATH": str(self.bin)},
        )

    def test_picks_the_minimum_version_before_plain_python3(self) -> None:
        self.stub(f"python3.{MIN_MINOR}", GOOD)
        self.stub("python3", GOOD)
        result = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"python3.{MIN_MINOR} -I script.py arg\n")

    def test_skips_a_versioned_command_that_fails_like_a_pyenv_shim(self) -> None:
        self.stub(f"python3.{MIN_MINOR}", SHIM)
        self.stub(f"python3.{MIN_MINOR + 1}", GOOD)
        result = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"python3.{MIN_MINOR + 1} -I script.py arg\n")

    def test_falls_back_to_python3_when_it_is_new_enough(self) -> None:
        self.stub("python3", GOOD)
        result = self.run_launcher()
        self.assertEqual(result.stdout, "python3 -I script.py arg\n")

    def test_exits_1_not_2_and_says_how_to_fix_when_nothing_works(self) -> None:
        # Exit 2 from a UserPromptSubmit hook would block and erase the prompt.
        self.stub("python3", OLD)
        self.stub(f"python3.{MIN_MINOR}", SHIM)
        result = self.run_launcher()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(f"uv python install 3.{MIN_MINOR}", result.stderr)


if __name__ == "__main__":
    unittest.main()

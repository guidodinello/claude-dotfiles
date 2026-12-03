"""Tests for .githooks/pre-push, the local copy of CI's Lint Skills gate.
Each test pushes for real from a throwaway clone to a throwaway bare remote, with
a fake `npx` first on PATH that records the files it was asked to lint.
Run: python3 -m unittest discover -s tests"""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

TABLE = "| Skill | Purpose |\n|---|---|\n| `/alpha` | first |\n"
FAKE_NPX = """#!/bin/sh
printf '%s\\n' "$@" > "$NPX_LOG"
exit "${NPX_EXIT:-0}"
"""


def frontmatter_check_can_run() -> bool:
    return importlib.util.find_spec("yaml") is not None or shutil.which("uv") is not None


class PrePushCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.remote = self.tmp / "remote.git"
        self.work = self.tmp / "work"
        self.bin = self.tmp / "bin"
        self.npx_log = self.tmp / "npx.log"

        self.bin.mkdir()
        (self.bin / "npx").write_text(FAKE_NPX)
        (self.bin / "npx").chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "NPX_LOG": str(self.npx_log),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }

        self.git_in(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git_in(self.tmp, "init", "-q", "-b", "main", str(self.work))
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "core.hooksPath", ".githooks")
        self.git("remote", "add", "origin", str(self.remote))

        for rel in (
            ".githooks/pre-push",
            ".github/scripts/check-skill-docs.py",
            ".github/scripts/check-skill-frontmatter.py",
            ".github/workflows/lint-skills.yml",
        ):
            dst = self.work / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, dst)
        self.write(".claude/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: 'first'\n---\n")
        self.write("docs/skills.md", TABLE)
        self.write("README.md", "Run `/alpha`.\n")
        self.write("CLAUDE.md", "No skill references here.\n")
        self.commit("base")
        self.git("push", "-q", "--no-verify", "origin", "main")
        self.git("checkout", "-q", "-b", "feature")

    def git_in(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, check=True
        )

    def git(self, *args: str) -> subprocess.CompletedProcess:
        return self.git_in(self.work, *args)

    def write(self, rel: str, text: str) -> None:
        path = self.work / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def push(self, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "push", "origin", "feature"],
            cwd=self.work,
            env={**self.env, **env},
            capture_output=True,
            text=True,
        )

    def linted(self) -> list[str]:
        """Files the fake npx got, without the package argument; None if it never ran."""
        if not self.npx_log.exists():
            return None
        args = self.npx_log.read_text().split()
        self.assertEqual(args[:2], ["--yes", "markdownlint-cli@0.49.0"], "version comes from the workflow")
        return args[2:]

    def test_new_branch_lints_only_the_changed_markdown(self):
        self.write("docs/notes.md", "# Notes\n")
        self.commit("notes")
        result = self.push()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.linted(), ["docs/notes.md"])

    def test_second_push_lints_only_the_new_commits(self):
        self.write("docs/notes.md", "# Notes\n")
        self.commit("notes")
        self.assertEqual(self.push().returncode, 0)
        self.npx_log.unlink()
        self.write("docs/more.md", "# More\n")
        self.commit("more")
        result = self.push()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.linted(), ["docs/more.md"])

    def test_push_without_markdown_changes_skips_markdownlint(self):
        self.write("script.sh", "echo hi\n")
        self.commit("script")
        result = self.push()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.linted())

    def test_markdownlint_failure_blocks_the_push(self):
        self.write("docs/notes.md", "# Notes\n")
        self.commit("notes")
        result = self.push(NPX_EXIT="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pre-push: blocked", result.stderr)
        self.assertEqual(self.git_in(self.tmp, "--git-dir", str(self.remote), "branch", "--list", "feature").stdout, "")

    def test_skill_without_docs_row_blocks_the_push(self):
        self.write(".claude/skills/beta/SKILL.md", "---\nname: beta\ndescription: 'second'\n---\n")
        self.commit("beta")
        result = self.push()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("skill `beta` has no table row", result.stderr)

    @unittest.skipUnless(frontmatter_check_can_run(), "needs pyyaml or uv")
    def test_broken_frontmatter_blocks_the_push(self):
        self.write(".claude/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Trigger: x. Does y.\n---\n")
        self.commit("break alpha")
        result = self.push()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".claude/skills/alpha/SKILL.md:", result.stderr)

    def test_no_verify_skips_the_hook(self):
        self.write(".claude/skills/beta/SKILL.md", "---\nname: beta\ndescription: 'second'\n---\n")
        self.commit("beta")
        result = subprocess.run(
            ["git", "push", "--no-verify", "origin", "feature"],
            cwd=self.work, env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

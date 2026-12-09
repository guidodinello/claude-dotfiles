"""Tests for .claude/hooks/herdr-work-resume.sh. Run: python3 -m unittest discover -s tests"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / ".claude" / "hooks" / "herdr-work-resume.sh"


class HerdrWorkResumeTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.calls = self.dir / "calls"
        self.herdr = self.dir / "herdr"
        self.fake_herdr(exit_code=0)

    def fake_herdr(self, exit_code: int):
        """A herdr stand-in that appends its arguments, one per line, then a blank line."""
        self.herdr.write_text(
            f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" >> "{self.calls}"\necho >> "{self.calls}"\nexit {exit_code}\n'
        )
        self.herdr.chmod(0o755)

    def run_hook(self, payload: dict, **env_overrides) -> subprocess.CompletedProcess:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.dir),
            "HERDR_ENV": "1",
            "HERDR_PANE_ID": "p7",
            "HERDR_BIN_PATH": str(self.herdr),
        }
        env.update(env_overrides)
        env = {k: v for k, v in env.items() if v is not None}
        return subprocess.run(
            ["bash", str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=20
        )

    def reports(self) -> list[list[str]]:
        if not self.calls.exists():
            return []
        return [block.split("\n") for block in self.calls.read_text().strip("\n").split("\n\n") if block]

    def test_reports_resume_command_with_work_config_dir(self):
        result = self.run_hook(
            {"hook_event_name": "SessionStart", "session_id": "s1", "transcript_path": "/t.jsonl", "source": "startup"}
        )
        self.assertEqual(result.returncode, 0)
        [args] = self.reports()
        self.assertEqual(args[:3], ["pane", "report-agent-session", "p7"])
        self.assertIn("--agent-session-id", args)
        self.assertEqual(args[args.index("--agent-session-id") + 1], "s1")
        self.assertEqual(args[args.index("--agent-session-path") + 1], "/t.jsonl")
        self.assertEqual(args[args.index("--session-start-source") + 1], "startup")
        tail = args[args.index("--") + 1 :]
        self.assertEqual(tail, ["env", f"CLAUDE_CONFIG_DIR={self.dir}/.claude-work", "claude", "--resume", "s1"])

    def test_user_prompt_submit_also_reports(self):
        self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": "s1"})
        self.assertEqual(len(self.reports()), 1)

    def test_retries_while_herdr_rejects_then_exits_zero(self):
        self.fake_herdr(exit_code=1)
        result = self.run_hook({"hook_event_name": "SessionStart", "session_id": "s1"})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(self.reports()), 8)

    def test_does_nothing_when_not_applicable(self):
        cases = {
            "outside herdr": ({"hook_event_name": "SessionStart", "session_id": "s1"}, {"HERDR_ENV": None}),
            "no pane id": ({"hook_event_name": "SessionStart", "session_id": "s1"}, {"HERDR_PANE_ID": None}),
            "other event": ({"hook_event_name": "Stop", "session_id": "s1"}, {}),
            "subagent": ({"hook_event_name": "SessionStart", "session_id": "s1", "agent_id": "a1"}, {}),
            "no session id": ({"hook_event_name": "SessionStart"}, {}),
            "herdr path not executable": (
                {"hook_event_name": "SessionStart", "session_id": "s1"},
                {"HERDR_BIN_PATH": str(Path("/nonexistent/herdr"))},
            ),
        }
        for name, (payload, env) in cases.items():
            with self.subTest(name):
                result = self.run_hook(payload, **env)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(self.reports(), [])


if __name__ == "__main__":
    unittest.main()

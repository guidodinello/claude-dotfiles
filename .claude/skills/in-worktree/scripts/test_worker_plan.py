"""Unit tests for worker_plan.py. Run: python3 -I test_worker_plan.py."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import worker_plan as wp  # ty: ignore[unresolved-import]

# Captured from a real worker (Claude Code, plan mode) on 2026-12-14.
FIRST_MENU = """\
   Steps
   1. Create hello.txt at the worktree root.
   2. Stop. No git add, commit, push or PR.
  ─────────────────────────────────────────
   Would you like to proceed?
   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this feedback
   ctrl+g to edit in Nvim · ~/.claude-work/plans/x.md · esc to cancel
"""
# After feedback the menu has no option 2.
REVISED_MENU = """\
   Would you like to proceed?
   ❯ 1. Yes, and use auto mode
     3. Tell Claude what to change
        shift+tab to approve with this feedback
   ctrl+g to edit in Nvim · esc to cancel
"""
QUESTION = """\
 Which database should the cache use?
 ❯ 1. Redis
   2. Postgres
"""
# A live prompt. Under a quoted plan menu, a "1" sent for that menu answers this one.
PERMISSION = """\
 Bash command
   rm -rf build
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
QUOTED_SCREENS = {
    "quote with its footer": FIRST_MENU + PERMISSION,
    "quote without its footer": FIRST_MENU.split("   ctrl+g")[0] + PERMISSION,
}


class ParseMenuTest(unittest.TestCase):
    def test_reads_the_options_of_the_plan_menu_not_the_plan_steps(self):
        menu = wp.parse_menu(FIRST_MENU)
        self.assertEqual(
            {"Yes, and use auto mode": "1", "Yes, manually approve edits": "2",
             "Tell Claude what to change": "3"},
            menu,
        )

    def test_options_are_found_by_text_when_numbers_shift(self):
        menu = wp.parse_menu(REVISED_MENU)
        assert menu is not None
        self.assertEqual("1", wp.option_number(menu, wp.APPROVE_LABEL))
        self.assertEqual("3", wp.option_number(menu, wp.REVISE_LABEL))

    def test_another_prompt_is_not_a_plan_menu(self):
        self.assertIsNone(wp.parse_menu(QUESTION))

    def test_a_missing_option_is_refused(self):
        with self.assertRaises(wp.GateError) as ctx:
            wp.option_number({"Yes, manually approve edits": "2"}, wp.APPROVE_LABEL)
        self.assertEqual(wp.EXIT_REFUSED, ctx.exception.code)


class ShaTest(unittest.TestCase):
    def test_a_changed_plan_is_refused(self):
        with self.assertRaises(wp.GateError) as ctx:
            wp.check_sha("plan v2", wp.plan_sha("plan v1"))
        self.assertEqual(wp.EXIT_REFUSED, ctx.exception.code)
        # The pending sha in the message could be pasted back without reading the plan.
        self.assertIn(wp.plan_sha("plan v1"), str(ctx.exception))
        self.assertNotIn(wp.plan_sha("plan v2"), str(ctx.exception))

    def test_the_plan_that_was_read_passes(self):
        wp.check_sha("plan v1", wp.plan_sha("plan v1"))


class CurrentPlanTest(unittest.TestCase):
    def test_a_plan_file_outside_the_plans_folder_is_a_refusal(self):
        block = {"type": "tool_use", "id": "p", "name": "ExitPlanMode",
                 "input": {"plan": "old plan", "planFilePath": "/project/plans/p.md"}}
        with tempfile.TemporaryDirectory() as config, mock.patch.dict(os.environ):
            os.environ["CLAUDE_CONFIG_DIR"] = config
            project = wp.load_orca_helpers("_transcript").resolve("/wt/x")
            os.makedirs(project)
            with open(os.path.join(project, "s.jsonl"), "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"message": {"role": "assistant", "content": [block]}}))
            with self.assertRaisesRegex(wp.GateError, "plansDirectory") as ctx:
                wp.current_plan("/wt/x", config)
        self.assertEqual(wp.EXIT_REFUSED, ctx.exception.code)


class FeedbackRouteTest(unittest.TestCase):
    def test_one_short_line_is_typed(self):
        self.assertEqual("inline", wp.feedback_route("Use the content: hi\n"))

    def test_several_lines_go_to_a_file(self):
        self.assertEqual("file", wp.feedback_route("one\ntwo"))

    def test_a_long_line_goes_to_a_file(self):
        self.assertEqual("file", wp.feedback_route("x" * (wp.MAX_INLINE + 1)))


class GateTest(unittest.TestCase):
    def test_a_working_agent_is_refused(self):
        with mock.patch.object(wp, "agent", return_value={"agent_status": "working"}):
            with self.assertRaises(wp.GateError) as ctx:
                wp.gate("w", None)
        self.assertEqual(wp.EXIT_REFUSED, ctx.exception.code)

    def test_blocked_on_a_question_is_refused(self):
        with mock.patch.object(wp, "agent", return_value={"agent_status": "blocked"}), \
             mock.patch.object(wp, "screen", return_value=QUESTION):
            with self.assertRaises(wp.GateError) as ctx:
                wp.gate("w", None)
        self.assertIn("not at the plan menu", str(ctx.exception))

    def test_show_prints_the_plan_then_its_sha(self):
        out = io.StringIO()
        with mock.patch.object(wp, "gate", return_value=({}, {}, "the plan")), \
             contextlib.redirect_stdout(out):
            self.assertEqual(0, wp.cmd_show(mock.Mock(slug="w", config_dir=None)))
        self.assertEqual("the plan\n\nplan-sha: aab8f06fecd1\n", out.getvalue())

    def test_approve_sends_the_auto_mode_option_for_the_plan_that_was_read(self):
        info = {"agent_status": "blocked", "cwd": "/wt", "pane_id": "p"}
        sent = []
        args = mock.Mock(slug="w", sha=wp.plan_sha("the plan"), config_dir=None)
        with mock.patch.object(wp, "gate", return_value=(info, wp.parse_menu(REVISED_MENU), "the plan")), \
             mock.patch.object(wp, "run", side_effect=lambda cmd: sent.append(cmd) or ""), \
             mock.patch.object(wp, "wait_unblocked", return_value="working"):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, wp.cmd_approve(args))
        self.assertEqual([["herdr", "agent", "send-keys", "w", "1"]], sent)


class LiveMenuTest(unittest.TestCase):
    """The whole command against a fake herdr. The sha is the right one, so only the screen
    can get a command refused."""

    PLAN = "the plan"

    def command(self, screen, *argv):
        """(exit code, stdout, stderr, the herdr calls that are not reads)."""
        info = {"agent_status": "blocked", "cwd": "/wt", "pane_id": "p"}
        sent = []

        def herdr(cmd):
            if cmd[:3] == ["herdr", "agent", "get"]:
                return json.dumps({"result": {"agent": info}})
            if cmd[:3] == ["herdr", "agent", "read"]:
                return screen
            sent.append(cmd[1:])
            return ""

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(wp, "run", side_effect=herdr), \
             mock.patch.object(wp, "current_plan", return_value=self.PLAN), \
             mock.patch.object(wp, "wait_unblocked", return_value="working"), \
             mock.patch.object(wp.time, "sleep"), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wp.main(list(argv))
        return code, out.getvalue(), err.getvalue(), sent

    def test_a_quoted_menu_above_a_live_prompt_is_refused(self):
        sha = wp.plan_sha(self.PLAN)
        commands = (["show", "w"], ["approve", "w", "--sha", sha],
                    ["revise", "w", "--sha", sha, "use sqlite"])
        for name, screen in QUOTED_SCREENS.items():
            for argv in commands:
                with self.subTest(screen=name, command=argv[0]):
                    code, out, err, sent = self.command(screen, *argv)
                    self.assertEqual([], sent)
                    self.assertEqual(wp.EXIT_REFUSED, code)
                    self.assertEqual("", out)
                    self.assertIn("herdr agent read w --source visible", err)
                    self.assertIn("herdr agent attach w", err)

    def test_approve_acts_on_a_real_live_menu(self):
        for screen in (FIRST_MENU, REVISED_MENU):
            code, _out, _err, sent = self.command(
                screen, "approve", "w", "--sha", wp.plan_sha(self.PLAN)
            )
            self.assertEqual(0, code)
            self.assertEqual([["agent", "send-keys", "w", "1"]], sent)

    def test_revise_acts_on_a_real_live_menu(self):
        for screen in (FIRST_MENU, REVISED_MENU):
            code, _out, _err, sent = self.command(
                screen, "revise", "w", "--sha", wp.plan_sha(self.PLAN), "use sqlite"
            )
            self.assertEqual(0, code)
            self.assertEqual(
                [["agent", "send-keys", "w", "3"], ["pane", "send-text", "p", "use sqlite"],
                 ["agent", "send-keys", "w", "enter"]],
                sent,
            )


if __name__ == "__main__":
    unittest.main()

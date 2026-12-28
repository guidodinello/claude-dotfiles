"""Tests for wlaunch.py. Run: python3 -m unittest discover -p 'test_*.py' (from this directory)."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("WSEND_SETTLE_SECS", "0")
os.environ.setdefault("WLAUNCH_PLAN_WAIT_SECS", "0.2")
os.environ.setdefault("WLAUNCH_PLAN_POLL_SECS", "0.02")
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_orca  # noqa: E402
import wlaunch  # noqa: E402

TYPED = "$ " + wlaunch.DEFAULT_COMMAND
PLAN = "plan mode on (shift+tab to cycle)"
AUTO = "auto mode on (shift+tab to cycle)"
PROMPT = "Read .task-brief.md and plan."
WPLAN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wplan.py")
# For refusals that come before the sha is compared.
ANY_SHA = "0" * 12


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = wlaunch.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def sends(fake):
    return [c for c in fake.calls() if c[:2] == ["terminal", "send"]]


class Create(unittest.TestCase):
    def test_creates_the_worktree_with_the_final_branch_and_no_parent(self):
        with fake_orca.FakeOrca() as fake:
            code, out, _ = run(
                "create", "--repo", "id:r1", "--name", "t1", "--base", "origin/main",
                "--branch", "feat/t1", "--comment", "t1 planning",
            )
            self.assertEqual(0, code)
            self.assertEqual({"worktree": "/wt/x", "branch": "feat/t1"}, json.loads(out))
            self.assertEqual(
                [[
                    "worktree", "create", "--repo", "id:r1", "--name", "t1", "--no-parent",
                    "--base-branch", "origin/main", "--branch", "feat/t1", "--comment", "t1 planning",
                ]],
                fake.calls(),
            )


    def test_no_comment_flag_when_the_comment_is_empty(self):
        with fake_orca.FakeOrca() as fake:
            run("create", "--repo", "id:r1", "--name", "t1", "--base", "origin/main", "--branch", "feat/t1")
            self.assertNotIn("--comment", fake.calls()[0])


class Start(unittest.TestCase):
    def setUp(self):
        self.wt = tempfile.TemporaryDirectory()
        self.addCleanup(self.wt.cleanup)
        self.path = os.path.realpath(self.wt.name)

    def brief(self):
        with open(os.path.join(self.path, ".task-brief.md"), "w", encoding="utf-8") as fh:
            fh.write("brief")

    def start(self):
        return run("start", self.path, "--title", "t1-claude", "--prompt", PROMPT)

    def test_missing_brief_aborts_before_any_terminal_exists(self):
        with fake_orca.FakeOrca() as fake:
            code, _, err = self.start()
            self.assertEqual(1, code)
            self.assertIn("make-brief.py", err)
            self.assertEqual([], fake.calls())

    def test_happy_path_waits_for_plan_mode_then_types_the_prompt_and_presses_enter(self):
        self.brief()
        with fake_orca.FakeOrca(previews=(PLAN, PLAN)) as fake:
            code, out, _ = self.start()
            self.assertEqual(0, code)
            self.assertEqual({"worktree": self.path, "handle": "term_x"}, json.loads(out))
            calls = fake.calls()
            self.assertEqual(
                [
                    ["terminal", "create", "--worktree", f"path:{self.path}", "--title", "t1-claude",
                     "--command", wlaunch.DEFAULT_COMMAND],
                    ["terminal", "wait", "--terminal", "term_x", "--for", "tui-idle", "--timeout-ms", "120000"],
                    ["terminal", "show", "--terminal", "term_x"],
                ],
                calls[:3],
            )
            self.assertEqual(
                [
                    ["terminal", "send", "--terminal", "term_x", "--text", PROMPT],
                    ["terminal", "send", "--terminal", "term_x", "--enter"],
                ],
                sends(fake),
            )

    def test_command_left_typed_at_the_prompt_gets_one_enter_then_the_prompt(self):
        self.brief()
        with fake_orca.FakeOrca(previews=(TYPED, PLAN)) as fake:
            code, _, _ = self.start()
            self.assertEqual(0, code)
            self.assertEqual(
                [
                    ["terminal", "send", "--terminal", "term_x", "--enter"],
                    ["terminal", "send", "--terminal", "term_x", "--text", PROMPT],
                    ["terminal", "send", "--terminal", "term_x", "--enter"],
                ],
                sends(fake),
            )

    def test_still_typed_after_the_enter_fails_without_sending_the_prompt(self):
        self.brief()
        with fake_orca.FakeOrca(previews=(TYPED, TYPED)) as fake:
            code, _, err = self.start()
            self.assertEqual(1, code)
            self.assertIn("after pressing Enter", err)
            self.assertEqual(1, len(sends(fake)))

    def test_command_only_in_scrollback_is_not_at_the_prompt(self):
        # the command already ran and something else (a dialog) is on screen: no blind Enter
        self.brief()
        scrollback = f"{TYPED}\nDo you trust the files in this folder? (y/n)"
        with fake_orca.FakeOrca(previews=(scrollback, scrollback)) as fake:
            code, _, err = self.start()
            self.assertEqual(1, code)
            self.assertIn("not at the prompt", err)
            self.assertEqual([], sends(fake))

    def test_command_at_prompt_looks_only_at_the_last_non_empty_line(self):
        cmd = wlaunch.DEFAULT_COMMAND
        self.assertTrue(wlaunch.command_at_prompt(f"banner\n❯ {cmd}\n\n", cmd))
        self.assertFalse(wlaunch.command_at_prompt(f"❯ {cmd}\nplan mode on", cmd))
        self.assertFalse(wlaunch.command_at_prompt("", cmd))

    def test_no_plan_mode_and_no_command_at_the_prompt_fails_without_sending_anything(self):
        self.brief()
        with fake_orca.FakeOrca(previews=("$ ", "$ ")) as fake:
            code, _, err = self.start()
            self.assertEqual(1, code)
            self.assertIn("not at the prompt", err)
            self.assertEqual([], sends(fake))

    def test_every_terminal_call_names_the_handle_with_the_flag(self):
        self.brief()
        with fake_orca.FakeOrca(previews=(TYPED, PLAN)) as fake:
            self.start()
            for call in fake.calls():
                if call[:2] in (["terminal", "wait"], ["terminal", "show"], ["terminal", "send"]):
                    self.assertEqual("term_x", call[call.index("--terminal") + 1])
                    self.assertEqual(1, sum(a.startswith("term_") for a in call))

    def test_multiline_prompt_is_refused_before_anything_runs(self):
        self.brief()
        with fake_orca.FakeOrca() as fake:
            code, _, err = run("start", self.path, "--title", "t", "--prompt", "a\nb")
            self.assertEqual(1, code)
            self.assertIn(".orchestrator-answers.md", err)
            self.assertEqual([], fake.calls())

    def test_deep_launches_the_stronger_planner(self):
        self.brief()
        with fake_orca.FakeOrca(previews=(PLAN, PLAN)) as fake:
            code, _, _ = run("start", self.path, "--title", "t", "--deep")
            self.assertEqual(0, code)
            self.assertEqual(wlaunch.DEEP_PLAN_COMMAND, fake.calls()[0][-1])

    def test_deep_and_command_together_are_refused(self):
        self.brief()
        with fake_orca.FakeOrca() as fake:
            with self.assertRaises(SystemExit):
                run("start", self.path, "--title", "t", "--deep", "--command", "claude")
            self.assertEqual([], fake.calls())

    def test_default_prompt_fits_the_send_limit(self):
        wlaunch._orca.refuse_unsendable(wlaunch.DEFAULT_PROMPT)


class Code(unittest.TestCase):
    def setUp(self):
        self.wt = tempfile.TemporaryDirectory()
        self.cfg = tempfile.TemporaryDirectory()
        self.addCleanup(self.wt.cleanup)
        self.addCleanup(self.cfg.cleanup)
        self.path = os.path.realpath(self.wt.name)
        patch = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.cfg.name})
        patch.start()
        self.addCleanup(patch.stop)

    def transcript(self, *rows):
        project = wlaunch._tx.resolve(self.path)
        os.makedirs(project, exist_ok=True)
        with open(os.path.join(project, "s1.jsonl"), "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

    def plan_row(self, plan, tool_id="t1", **extra):
        given = {**({"plan": plan} if plan is not None else {}), **extra}
        block = {"type": "tool_use", "id": tool_id, "name": "ExitPlanMode", "input": given}
        return {"message": {"role": "assistant", "content": [block]}}

    def plan_file(self, text):
        path = os.path.join(self.cfg.name, "plans", "p.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def saved_plan(self):
        with open(os.path.join(self.path, ".task-plan.md"), encoding="utf-8") as fh:
            return fh.read()

    def write_saved_plan(self, text):
        with open(os.path.join(self.path, ".task-plan.md"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def read_plan(self):
        """What the orchestrator gets from wplan.py: (stdout, plan-sha)."""
        proc = subprocess.run(
            [sys.executable, "-I", WPLAN, self.path], capture_output=True, text=True, check=True
        )
        return proc.stdout, proc.stderr.splitlines()[-1].removeprefix("plan-sha: ")

    def code(self, sha):
        return run("code", self.path, "--title", "t1-code", "--planner", "term_plan", "--sha", sha)

    def answered(self, tool_id):
        return {"message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id}]}}

    def assert_refused_until_read_again(self, read_sha, new_plan):
        """`code` with the sha of the plan that was read, while new_plan is pending."""
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
            code, _, err = self.code(read_sha)
            self.assertEqual(1, code)
            self.assertEqual([], fake.calls())
        self.assertFalse(os.path.exists(os.path.join(self.path, ".task-plan.md")))
        self.assertIn("not the one you read", err)
        self.assertIn(f"wplan.py {self.path}", err)
        printed, new_sha = self.read_plan()
        self.assertEqual(new_plan + "\n", printed)
        self.assertNotIn(new_sha, err)
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)):
            self.assertEqual(0, self.code(new_sha)[0])
        self.assertEqual(new_plan, self.saved_plan())

    def test_a_plan_file_changed_after_it_was_read_is_refused(self):
        path = self.plan_file("plan v1")
        self.transcript(self.plan_row(None, planFilePath=path))
        _, read_sha = self.read_plan()
        self.plan_file("plan v2")
        self.assert_refused_until_read_again(read_sha, "plan v2")

    def test_a_plan_presented_again_after_it_was_read_is_refused(self):
        first = self.plan_row("plan v1", "t1")
        self.transcript(first)
        _, read_sha = self.read_plan()
        self.transcript(first, self.answered("t1"), self.plan_row("plan v2", "t2"))
        self.assert_refused_until_read_again(read_sha, "plan v2")

    def test_refusing_a_changed_plan_keeps_an_earlier_saved_plan(self):
        self.write_saved_plan("earlier plan")
        self.transcript(self.plan_row("plan v2"))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
            code, _, err = self.code(wlaunch._tx.plan_sha("plan v1"))
            self.assertEqual(1, code)
            self.assertIn("not the one you read", err)
            self.assertEqual([], fake.calls())
        self.assertEqual("earlier plan", self.saved_plan())

    def test_a_missing_sha_is_refused_and_says_where_to_get_it(self):
        self.transcript(self.plan_row("p"))
        for name, flag in (("no flag", []), ("empty", ["--sha", ""])):
            with self.subTest(name), fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
                code, _, err = run("code", self.path, "--title", "t", "--planner", "term_plan", *flag)
                self.assertEqual(1, code)
                self.assertIn("--sha is missing", err)
                self.assertIn(f"wplan.py {self.path}", err)
                self.assertEqual([], fake.calls())
                self.assertFalse(os.path.exists(os.path.join(self.path, ".task-plan.md")))

    def test_the_text_that_was_checked_is_the_text_that_is_saved(self):
        self.transcript(self.plan_row("read"))
        with mock.patch.object(wlaunch._tx, "latest_plan", side_effect=["read", "other"]), \
             fake_orca.FakeOrca(previews=(AUTO, AUTO)):
            self.assertEqual(0, self.code(wlaunch._tx.plan_sha("read"))[0])
        self.assertEqual("read", self.saved_plan())

    def test_saves_the_pending_plan_starts_the_coder_in_auto_mode_then_closes_the_planner(self):
        self.transcript(self.plan_row("old plan", "t0"), self.answered("t0"), self.plan_row("final plan"))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
            code, out, _ = self.code(wlaunch._tx.plan_sha("final plan"))
            self.assertEqual(0, code)
            self.assertEqual({"worktree": self.path, "handle": "term_x"}, json.loads(out))
            with open(os.path.join(self.path, ".task-plan.md"), encoding="utf-8") as fh:
                self.assertEqual("final plan", fh.read())
            calls = fake.calls()
            self.assertEqual(
                ["terminal", "create", "--worktree", f"path:{self.path}", "--title", "t1-code", "--command", wlaunch.CODE_COMMAND],
                calls[0],
            )
            self.assertEqual(["terminal", "close", "--terminal", "term_plan"], calls[-1])
            self.assertEqual(wlaunch.CODE_PROMPT, sends(fake)[0][sends(fake)[0].index("--text") + 1])

    def test_the_plan_file_is_saved_when_the_plan_field_is_older(self):
        path = self.plan_file("revised plan")
        self.transcript(self.plan_row("first plan", planFilePath=path))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)):
            self.assertEqual(0, self.code(wlaunch._tx.plan_sha("revised plan"))[0])
        self.assertEqual("revised plan", self.saved_plan())

    def test_the_plan_file_is_saved_when_the_pending_call_has_an_empty_input(self):
        path = self.plan_file("the plan")
        write = {"message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "w", "name": "Write", "input": {"file_path": path}}]}}
        self.transcript(write, self.plan_row(None))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)):
            self.assertEqual(0, self.code(wlaunch._tx.plan_sha("the plan"))[0])
        self.assertEqual("the plan", self.saved_plan())

    def test_the_coder_gets_exactly_what_wplan_prints(self):
        plan = "# Plan\n\n1. step — ñ\n"
        path = self.plan_file(plan)
        self.transcript(self.plan_row("stale", planFilePath=path))
        printed, sha = self.read_plan()
        self.assertEqual(plan + "\n", printed)  # the plan alone: the sha is not on stdout
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)):
            self.assertEqual(0, self.code(sha)[0])
        self.assertEqual(plan, self.saved_plan())

    def test_refuses_without_plan_text_before_starting_anything(self):
        for name, plan in (("empty input", None), ("blank plan", "  \n")):
            self.write_saved_plan("earlier plan")
            self.transcript(self.plan_row(plan))
            with self.subTest(name), fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
                code, _, err = self.code(ANY_SHA)
                self.assertEqual(1, code)
                self.assertIn("no plan text", err)
                self.assertEqual([], fake.calls())
                self.assertEqual("earlier plan", self.saved_plan())

    def test_a_plan_file_outside_the_plans_folder_is_refused_and_not_replaced(self):
        self.write_saved_plan("earlier plan")
        self.transcript(self.plan_row("old plan", planFilePath="/project/plans/p.md"))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
            code, _, err = self.code(ANY_SHA)
            self.assertEqual(1, code)
            self.assertIn("plansDirectory", err)
            self.assertEqual([], fake.calls())
        self.assertEqual("earlier plan", self.saved_plan())
        proc = subprocess.run(
            [sys.executable, "-I", WPLAN, self.path], capture_output=True, text=True, check=False
        )
        self.assertEqual(2, proc.returncode)
        self.assertEqual("", proc.stdout)
        self.assertIn("plansDirectory", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_deep_launches_the_stronger_coder(self):
        self.transcript(self.plan_row("p"))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
            code, _, _ = run("code", self.path, "--title", "t", "--deep", "--sha", wlaunch._tx.plan_sha("p"))
            self.assertEqual(0, code)
            self.assertEqual(wlaunch.DEEP_CODE_COMMAND, fake.calls()[0][-1])

    def test_refuses_when_no_plan_is_pending(self):
        self.transcript(self.plan_row("p", "t0"), self.answered("t0"))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)) as fake:
            code, _, err = self.code(ANY_SHA)
            self.assertEqual(1, code)
            self.assertIn("no plan is pending", err)
            self.assertEqual([], fake.calls())
            self.assertFalse(os.path.exists(os.path.join(self.path, ".task-plan.md")))

    def test_refuses_to_write_through_a_planted_symlink(self):
        self.transcript(self.plan_row("p"))
        target = os.path.join(self.cfg.name, "outside.txt")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("keep")
        os.symlink(target, os.path.join(self.path, ".task-plan.md"))
        with fake_orca.FakeOrca(previews=(AUTO, AUTO)):
            code, _, err = self.code(wlaunch._tx.plan_sha("p"))
        self.assertNotEqual(0, code)
        self.assertNotIn("--sha", err)  # refused for the symlink, not for the sha
        with open(target, encoding="utf-8") as fh:
            self.assertEqual("keep", fh.read())

    def test_coder_that_never_reaches_auto_mode_fails_and_keeps_the_planner(self):
        self.transcript(self.plan_row("p"))
        with fake_orca.FakeOrca(previews=(PLAN, PLAN)) as fake:
            code, _, err = self.code(wlaunch._tx.plan_sha("p"))
            self.assertEqual(1, code)
            self.assertIn("auto mode on", err)
            self.assertNotIn(["terminal", "close", "--terminal", "term_plan"], fake.calls())

    def test_adds_the_plan_file_to_the_git_exclude_once(self):
        subprocess.run(["git", "init", "-q", self.path], check=True)
        self.transcript(self.plan_row("p"))
        for _ in range(2):
            with fake_orca.FakeOrca(previews=(AUTO, AUTO)):
                self.assertEqual(0, self.code(wlaunch._tx.plan_sha("p"))[0])
        with open(os.path.join(self.path, ".git", "info", "exclude"), encoding="utf-8") as fh:
            self.assertEqual(1, fh.read().splitlines().count(".task-plan.md"))


if __name__ == "__main__":
    unittest.main()

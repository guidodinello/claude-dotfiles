"""Tests for fb.sh. Run: python3 -m unittest discover -p 'test_*.py' (from this directory)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_orca  # noqa: E402

# The plan menus as Claude Code draws them (captured for in-worktree's worker_plan.py).
FIRST_MENU = (
    "   Would you like to proceed?",
    "   ❯ 1. Yes, and use auto mode",
    "     2. Yes, manually approve edits",
    "     3. Tell Claude what to change",
    "        shift+tab to approve with this feedback",
    "   ctrl+g to edit in Nvim · esc to cancel",
)
# After feedback the menu has no option 2.
REVISED_MENU = tuple(line for line in FIRST_MENU if "manually" not in line)
RENUMBERED_MENU = (
    "   Would you like to proceed?",
    "   ❯ 1. Yes, and use auto mode",
    "     2. Tell Claude what to change",
)
PERMISSION = (
    "   Bash command",
    "   Do you want to proceed?",
    "   ❯ 1. Yes",
    "     2. Yes, and don't ask again",
    "     3. No, and tell Claude what to do differently (esc)",
)
QUESTION = (
    " Which database should the cache use?",
    " ❯ 1. Redis",
    "   2. Postgres",
    "   3. Tell Claude what to change",
)
NO_OPTION = (
    "   Would you like to proceed?",
    "   ❯ 1. Yes, and use auto mode",
)
# What the screen may hold under the options: the menu's footer, whole, cut short or wrapped.
FOOTERS = (
    ("   ctrl+g to edit in VS Code · ~/.claude/plans/some-plan.md",),
    ("", "   ctrl+g to edit in Nvim · ~/.claude/plans/a-long-name.md ·", "   esc to cancel"),
    ("   esc to cancel",),
    ("   ctrl+g to edit in Nvim · ~/.claude/plans/p.md · esc to", "   cancel"),
    ("   ctrl+g to edit in Nvim · ~/.claude/plans/p.md · esc", "   to cancel"),
)


def on_screen(lines, **kwargs):
    terminal = fake_orca.Terminal(alternate=True, screen=lines, **kwargs)
    return fake_orca.FakeOrca(terminal=terminal)


def fb(*argv, script=os.path.join(HERE, "fb.sh")):
    env = {**os.environ, "WSEND_SETTLE_SECS": "0"}
    return subprocess.run(["/bin/bash", script, *argv], capture_output=True, text=True, env=env)


def sends(fake):
    return [c[4:] for c in fake.calls() if c[:2] == ["terminal", "send"]]


class Feedback(unittest.TestCase):
    def test_the_option_is_picked_then_the_text_typed_and_submitted_with_a_bare_enter(self):
        with on_screen(FIRST_MENU) as fake:
            proc = fb("term_x", "keep it small")
            self.assertEqual(0, proc.returncode, proc.stderr)
            self.assertEqual(
                [["--text", "3"], ["--text", "keep it small"], ["--enter"]], sends(fake)
            )
            self.assertEqual(
                ["terminal", "read", "--terminal", "term_x", "--screen"], fake.calls()[0]
            )

    def test_the_revised_menu_without_option_2_still_takes_3(self):
        with on_screen(REVISED_MENU) as fake:
            self.assertEqual(0, fb("term_x", "again").returncode)
            self.assertEqual(["--text", "3"], sends(fake)[0])

    def test_the_number_is_the_one_the_menu_shows_for_that_text(self):
        with on_screen(RENUMBERED_MENU) as fake:
            self.assertEqual(0, fb("term_x", "again").returncode)
            self.assertEqual(["--text", "2"], sends(fake)[0])

    def test_nothing_is_typed_unless_the_plan_menu_is_on_screen(self):
        cases = (
            (PERMISSION, "no plan menu"),
            (QUESTION, "no plan menu"),
            (("$ ",), "no plan menu"),
            (NO_OPTION, "has no option"),
        )
        for screen, message in cases:
            with self.subTest(screen=screen[0]), on_screen(screen) as fake:
                proc = fb("term_x", "keep it small")
                self.assertEqual(2, proc.returncode)
                self.assertIn(message, proc.stderr)
                self.assertEqual([], sends(fake))

    def test_a_quoted_plan_menu_above_the_live_prompt_is_not_the_menu(self):
        # A session that reads a file or a log can have a whole plan menu on screen as
        # text, and the digit would answer whatever prompt is really open under it.
        cases = {
            "permission prompt": FIRST_MENU + PERMISSION,
            "permission prompt, quote without a footer": FIRST_MENU[:-1] + PERMISSION,
            "question": FIRST_MENU + QUESTION,
            "indented text then a prompt": FIRST_MENU[:-1] + ("        rm -r build", " ❯ 1. Yes"),
            "quote without a cursor, then a prompt": tuple(
                line.replace("❯", " ") for line in FIRST_MENU[:-1]
            ) + (" ❯ 1. Yes",),
            "input box": FIRST_MENU + ("────", "❯ ", "────"),
            "shell prompt": FIRST_MENU + ("Continue? [y/N]",),
            "shell prompt under a footer cut short": FIRST_MENU[:-1]
            + ("   ctrl+g to edit in Nvim · p.md", "Continue? [y/N]"),
            "no cursor on the options": tuple(line.replace("❯", " ") for line in FIRST_MENU),
        }
        for name, screen in cases.items():
            with self.subTest(name), on_screen(screen) as fake:
                proc = fb("term_x", "keep it small")
                self.assertEqual(2, proc.returncode, proc.stderr)
                self.assertIn("not the last thing on screen", proc.stderr)
                self.assertEqual([], sends(fake))

    def test_the_menu_footer_under_the_options_does_not_refuse(self):
        header = (" Claude has written up a plan.", "", "   Would you like to proceed?", "")
        options = FIRST_MENU[1:-1]
        for footer in FOOTERS:
            with self.subTest(footer=footer[-1]), on_screen(header + options + footer) as fake:
                proc = fb("term_x", "keep it small")
                self.assertEqual(0, proc.returncode, proc.stderr)
                self.assertEqual(["--text", "3"], sends(fake)[0])

    def test_nothing_is_typed_when_the_screen_cannot_be_rendered(self):
        with on_screen(FIRST_MENU, no_screen=True, output=FIRST_MENU) as fake:
            proc = fb("term_x", "keep it small")
            self.assertEqual(2, proc.returncode)
            self.assertIn("no rendered screen", proc.stderr)
            self.assertEqual([], sends(fake))

    def test_text_that_cannot_be_delivered_is_refused_before_orca_is_called(self):
        cases = (
            ("two\nlines", "one line"),
            ("x" * 401, "one line"),
            ("   ", "empty text"),
            ("", "empty text"),
            ("--not-a-flag", "starting with --"),
        )
        for text, message in cases:
            with self.subTest(text=text[:20]), on_screen(FIRST_MENU) as fake:
                proc = fb("term_x", text)
                self.assertEqual(2, proc.returncode)
                self.assertIn(message, proc.stderr)
                self.assertEqual([], fake.calls())

    def test_a_failed_send_stops_and_says_how_far_it_got(self):
        cases = (
            (1, "nothing was sent"),
            (2, "the text was not typed"),
            (3, "typed but not submitted"),
        )
        for number, reached in cases:
            terminal = fake_orca.Terminal(alternate=True, screen=FIRST_MENU)
            with self.subTest(send=number), fake_orca.FakeOrca(
                terminal=terminal, fail_send=number
            ) as fake:
                proc = fb("term_x", "keep it small")
                self.assertEqual(1, proc.returncode)
                self.assertIn("boom", proc.stderr)
                self.assertIn(reached, proc.stderr)
                self.assertEqual(number, len(sends(fake)))
                self.assertEqual("", proc.stdout)

    def test_a_failed_read_sends_nothing(self):
        with fake_orca.FakeOrca(fail="terminal read") as fake:
            proc = fb("term_x", "keep it small")
            self.assertEqual(1, proc.returncode)
            self.assertEqual([], sends(fake))

    def test_a_missing_orca_is_a_message_not_a_traceback(self):
        with mock.patch.dict(os.environ, {"ORCA_BIN": "/nonexistent/orca"}):
            proc = fb("term_x", "keep it small")
        self.assertEqual(1, proc.returncode)
        self.assertIn("cannot run", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_wrong_arguments_print_the_usage(self):
        for argv in ((), ("term_x",), ("term_x", "a", "b")):
            with self.subTest(argv=argv), on_screen(FIRST_MENU) as fake:
                proc = fb(*argv)
                self.assertEqual(2, proc.returncode)
                self.assertIn("usage: fb.sh", proc.stderr)
                self.assertEqual([], fake.calls())

    def test_it_runs_from_the_installed_layout_of_one_symlink_per_file(self):
        claude = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
        with tempfile.TemporaryDirectory() as home:
            root = os.path.join(home, ".claude")
            scripts = os.path.join(root, "skills", "orca-orchestration", "scripts")
            os.makedirs(scripts)
            os.makedirs(os.path.join(root, "scripts"))
            for name in ("fb.sh", "_orca.py"):
                os.symlink(os.path.join(HERE, name), os.path.join(scripts, name))
            shutil.copy(os.path.join(claude, "scripts", "py"), os.path.join(root, "scripts", "py"))
            with on_screen(FIRST_MENU) as fake:
                proc = fb("term_x", "hi", script=os.path.join(scripts, "fb.sh"))
                self.assertEqual(0, proc.returncode, proc.stderr)
                self.assertEqual(3, len(sends(fake)))


if __name__ == "__main__":
    unittest.main()

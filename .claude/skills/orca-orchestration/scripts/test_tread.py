"""Tests for tread.sh. Run: python3 -m unittest discover -p 'test_*.py' (from this directory)."""

import os
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_orca  # noqa: E402

SPINNER = "✻ Cogitating… (12s)"
CLAUDE = fake_orca.Terminal(
    alternate=True,
    screen=("● Reading the plan", "", SPINNER, "❯ ", "  plan mode on"),
    output=("$ claude --permission-mode plan",),
)


def shell(lines, **kwargs):
    """A shell that printed `lines` numbered lines, more than its screen holds."""
    output = tuple(str(n) for n in range(1, lines + 1))
    return fake_orca.Terminal(screen=output[-20:], output=output, **kwargs)


def tread(*argv):
    return subprocess.run(
        ["/bin/bash", os.path.join(HERE, "tread.sh"), *argv], capture_output=True, text=True
    )


class Tail(unittest.TestCase):
    def test_a_program_that_draws_its_own_screen_shows_that_screen_with_its_spinner(self):
        with fake_orca.FakeOrca(terminal=CLAUDE):
            proc = tread("term_x", "3")
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual([SPINNER, "❯", "  plan mode on"], proc.stdout.splitlines())
        self.assertEqual("", proc.stderr)

    def test_a_shell_shows_more_than_its_screen_holds(self):
        with fake_orca.FakeOrca(terminal=shell(300)):
            proc = tread("term_x", "50")
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual([str(n) for n in range(251, 301)], proc.stdout.splitlines())
        self.assertEqual("", proc.stderr)

    def test_a_shell_shows_the_unfinished_line_it_is_waiting_on(self):
        with fake_orca.FakeOrca(terminal=shell(300, pending="Continue? [y/N] ")):
            proc = tread("term_x", "2")
        self.assertEqual(["300", "Continue? [y/N]"], proc.stdout.splitlines())

    def test_spinner_frames_left_in_accumulated_output_are_dropped(self):
        terminal = fake_orca.Terminal(output=("before", SPINNER, "", "after"))
        with fake_orca.FakeOrca(terminal=terminal):
            proc = tread("term_x")
        self.assertEqual(["before", "after"], proc.stdout.splitlines())

    def test_a_large_request_still_ends_with_the_newest_line(self):
        with fake_orca.FakeOrca(terminal=shell(5000)) as fake:
            proc = tread("term_x", "3000")
            self.assertEqual("2000", fake.calls()[0][-1])
        self.assertEqual("5000", proc.stdout.splitlines()[-1])

    def test_without_a_rendered_screen_the_output_still_shows_with_a_note(self):
        cases = {"screen-unavailable": {"no_screen": True}, "old host": {"old_host": True}}
        for name, kwargs in cases.items():
            terminal = fake_orca.Terminal(alternate=True, output=("$ claude",), **kwargs)
            with self.subTest(name), fake_orca.FakeOrca(terminal=terminal):
                proc = tread("term_x")
                self.assertEqual(0, proc.returncode, proc.stderr)
                self.assertEqual(["$ claude"], proc.stdout.splitlines())
                self.assertIn("no rendered screen", proc.stderr)

    def test_a_failed_read_is_a_message_and_a_non_zero_exit(self):
        with fake_orca.FakeOrca(fail="terminal read"):
            proc = tread("term_x")
        self.assertEqual(1, proc.returncode)
        self.assertIn("boom", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_lines_must_be_a_positive_integer(self):
        for lines in ("0", "-1", "ten"):
            with self.subTest(lines), fake_orca.FakeOrca(terminal=CLAUDE) as fake:
                proc = tread("term_x", lines)
                self.assertEqual(2, proc.returncode)
                self.assertIn("positive integer", proc.stderr)
                self.assertEqual([], fake.calls())


if __name__ == "__main__":
    unittest.main()

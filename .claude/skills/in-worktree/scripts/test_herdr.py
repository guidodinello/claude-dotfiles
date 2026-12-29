"""Unit tests for herdr.py against a fake herdr binary. Run: python3 -I test_herdr.py."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import herdr  # ty: ignore[unresolved-import]
from fake_herdr import FakeHerdr  # ty: ignore[unresolved-import]


class CallTest(unittest.TestCase):
    def test_an_error_carries_herdrs_code_from_either_stream(self) -> None:
        for stream in ("stderr", "stdout"):
            with self.subTest(stream=stream), FakeHerdr(error_stream=stream):
                with self.assertRaises(herdr.HerdrError) as caught:
                    herdr.agent("nobody")
                self.assertEqual("agent_not_found", caught.exception.code)
                self.assertIn("fake agent_not_found", str(caught.exception))

    def test_a_missing_binary_is_its_own_error(self) -> None:
        with tempfile.TemporaryDirectory() as empty, mock.patch.dict(os.environ, {"PATH": empty}):
            with self.assertRaises(herdr.HerdrMissing):
                herdr.workspaces()

    def test_an_answer_that_is_not_the_expected_json_is_an_error(self) -> None:
        for out in ("not json", "[]", '{"result": []}', '{"result": {}}'):
            with self.subTest(out=out), mock.patch.object(herdr, "run", return_value=out):
                with self.assertRaisesRegex(herdr.HerdrError, "unexpected `herdr agent list`"):
                    herdr.agents()


class StartTest(unittest.TestCase):
    def start(self) -> None:
        with mock.patch.object(herdr.time, "sleep") as self.sleep:
            herdr.start_claude("fix-1", "w1:p1", ["--model", "opus"], "do `this` $NOW\nplease")

    def test_starts_waits_for_idle_and_sends_the_brief_as_one_argument(self) -> None:
        with FakeHerdr() as fake:
            self.start()
            self.assertEqual(
                [
                    ["agent", "start", "fix-1", "--kind", "claude", "--pane", "w1:p1", "--", "--model", "opus"],
                    ["agent", "wait", "fix-1", "--until", "idle", "--timeout", "60000"],
                    ["agent", "prompt", "fix-1", "do `this` $NOW\nplease"],
                ],
                fake.calls,
            )

    def test_the_start_race_is_retried(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_pane_busy", "agent_name_not_found"]}) as fake:
            self.start()
            self.assertEqual(3, len(fake.named("agent start")))
            self.assertEqual(1, len(fake.named("agent prompt")))
        self.assertEqual([mock.call(2.0)] * 2, self.sleep.call_args_list)

    def test_a_race_that_does_not_end_fails(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_pane_busy"] * 20}) as fake:
            with self.assertRaises(herdr.HerdrError) as caught:
                self.start()
            self.assertEqual("agent_pane_busy", caught.exception.code)
            self.assertEqual(herdr.START_ATTEMPTS, len(fake.calls))

    def test_another_start_error_fails_at_once(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_pane_not_found"]}) as fake:
            with self.assertRaises(herdr.HerdrError):
                self.start()
            self.assertEqual(1, len(fake.calls))

    def test_a_blocked_startup_points_at_the_trust_dialog(self) -> None:
        for command in ("agent start", "agent wait", "agent prompt"):
            with self.subTest(command=command), FakeHerdr(errors={command: ["agent_not_ready"]}):
                with self.assertRaisesRegex(herdr.HerdrError, "folder-trust") as caught:
                    self.start()
                self.assertEqual("agent_not_ready", caught.exception.code)


class WorkspaceTest(unittest.TestCase):
    def test_open_sets_the_config_dir_and_returns_both_ids(self) -> None:
        with FakeHerdr() as fake:
            self.assertEqual(("w1", "w1:p1"), herdr.open_workspace("fix-1", "/wt", "/h/.claude-work"))
            self.assertIn("CLAUDE_CONFIG_DIR=/h/.claude-work", fake.calls[0])
            self.assertEqual(["fix-1"], fake.open_labels)

    def test_close_removes_only_that_workspace(self) -> None:
        mine, other = {"workspace_id": "w1", "label": "a"}, {"workspace_id": "w2", "label": "b"}
        with FakeHerdr(workspaces=[mine, other]) as fake:
            herdr.close_workspace("w1")
            self.assertEqual(["b"], fake.open_labels)

    def test_a_close_that_does_nothing_is_an_error(self) -> None:
        with FakeHerdr(workspaces=[{"workspace_id": "w1", "label": "a"}], close_is_noop=True):
            with self.assertRaisesRegex(herdr.HerdrError, "still listed after close"):
                herdr.close_workspace("w1")

    def test_a_workspace_that_is_already_gone_counts_as_closed(self) -> None:
        with FakeHerdr():
            herdr.close_workspace("w1")

    def test_another_close_error_is_raised(self) -> None:
        with FakeHerdr(errors={"workspace close": ["server_unavailable"]}):
            with self.assertRaises(herdr.HerdrError) as caught:
                herdr.close_workspace("w1")
        self.assertEqual("server_unavailable", caught.exception.code)


if __name__ == "__main__":
    unittest.main()

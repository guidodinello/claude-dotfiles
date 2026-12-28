"""Unit tests for _transcript.py. Run: python3 -I test_transcript.py."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
import unittest.mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("_transcript", os.path.join(HERE, "_transcript.py"))
tx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tx)


def plan_row(plan_input):
    return {"message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "p", "name": "ExitPlanMode", "input": plan_input}]}}


class LatestPlanTest(unittest.TestCase):
    def latest(self, rows):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))
        try:
            return tx.latest_plan(fh.name)
        finally:
            os.unlink(fh.name)

    def test_an_empty_exit_plan_mode_row_does_not_erase_the_plan(self):
        # Claude Code writes ExitPlanMode rows with an empty input after the real one.
        rows = [plan_row({"plan": "first"}), plan_row({}), plan_row({"plan": "second"}), plan_row({})]
        self.assertEqual("second", self.latest(rows))

    def test_no_plan_is_none(self):
        self.assertIsNone(self.latest([plan_row({})]))

    def test_the_plan_file_wins_over_a_stale_plan_field(self):
        # After a revision the pending ExitPlanMode can still carry the previous plan.
        with tempfile.TemporaryDirectory() as config, \
             unittest.mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": config}):
            plans = os.path.join(config, "plans")
            os.makedirs(plans)
            plan_file = os.path.join(plans, "p.md")
            with open(plan_file, "w", encoding="utf-8") as fh:
                fh.write("revised plan")
            rows = [plan_row({"plan": "old plan", "planFilePath": plan_file})]
            self.assertEqual("revised plan", self.latest(rows))

    def test_a_pending_plan_is_read_from_the_file_the_session_wrote(self):
        with tempfile.TemporaryDirectory() as config, \
             unittest.mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": config}):
            plan_file = os.path.join(config, "plans", "p.md")
            os.makedirs(os.path.dirname(plan_file))
            with open(plan_file, "w", encoding="utf-8") as fh:
                fh.write("pending plan")
            write = {"message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "w", "name": "Write",
                 "input": {"file_path": plan_file, "content": "pending plan"}}]}}
            self.assertEqual("pending plan", self.latest([write, plan_row({})]))

    def plans(self):
        """A config dir with plans/p.md in it: (config, plan file, patch of the env)."""
        config = tempfile.TemporaryDirectory()
        self.addCleanup(config.cleanup)
        plan_file = os.path.join(config.name, "plans", "p.md")
        os.makedirs(os.path.dirname(plan_file))
        with open(plan_file, "w", encoding="utf-8") as fh:
            fh.write("the file")
        env = unittest.mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": config.name})
        env.start()
        self.addCleanup(env.stop)
        return config.name, plan_file

    def test_a_plan_file_path_outside_the_plans_folder_refuses_the_plan(self):
        # Not read, since the text goes into a worktree. And not replaced by the `plan`
        # field, which can still hold the previous plan.
        config, plan_file = self.plans()
        outside = os.path.join(config, "secret.md")
        with open(outside, "w", encoding="utf-8") as fh:
            fh.write("not a plan")
        link = os.path.join(os.path.dirname(plan_file), "link.md")
        os.symlink(outside, link)
        dot_dot = os.path.join(os.path.dirname(plan_file), "..", "secret.md")
        for name, path in (("outside", outside), ("symlink", link), ("dot-dot", dot_dot)):
            with self.subTest(name), self.assertRaisesRegex(tx.PlanRefused, "plansDirectory"):
                self.latest([plan_row({"plan": "old plan", "planFilePath": path})])

    def test_a_rejected_path_is_not_covered_up_by_what_came_before_or_after_it(self):
        _, plan_file = self.plans()
        rejected = plan_row({"plan": "old plan", "planFilePath": "/project/plans/p.md"})
        cases = {
            "an older plan file": [plan_row({"planFilePath": plan_file}), rejected],
            "the pending call, with its empty input": [rejected, plan_row({})],
        }
        for name, rows in cases.items():
            with self.subTest(name), self.assertRaises(tx.PlanRefused):
                self.latest(rows)

    def test_a_later_plan_file_in_the_plans_folder_replaces_a_rejected_one(self):
        _, plan_file = self.plans()
        rows = [plan_row({"planFilePath": "/project/plans/p.md"}),
                plan_row({"planFilePath": plan_file})]
        self.assertEqual("the file", self.latest(rows))

    def test_writing_a_file_outside_the_plans_folder_names_no_plan(self):
        write = {"message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "w", "name": "Write",
             "input": {"file_path": "/project/notes.md"}}]}}
        self.assertEqual("the field", self.latest([write, plan_row({"plan": "the field"})]))


class PlanShaTest(unittest.TestCase):
    def test_the_sha_is_the_first_12_hex_digits_of_the_sha256(self):
        self.assertEqual("aab8f06fecd1", tx.plan_sha("the plan"))


if __name__ == "__main__":
    unittest.main()

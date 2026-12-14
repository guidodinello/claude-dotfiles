"""Unit tests for _transcript.py. Run: python3 -I test_transcript.py."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()

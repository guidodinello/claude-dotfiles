"""Unit tests for the Figma MCP call ledger in figma_snapshot.py. Run: python3 -m unittest test_mcp_ledger"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import figma_snapshot as fs  # ty: ignore[unresolved-import]

SCRIPT = os.path.join(HERE, "figma_snapshot.py")


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", SCRIPT, "--dir", str(root), "mcp", *args],
                          capture_output=True, text=True)


def stamp(days_ago: float) -> str:
    return (fs.dt.datetime.now(fs.dt.UTC) - fs.dt.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%MZ")


def seed(root: Path, entries: list[dict]) -> None:
    data: dict = {}
    for e in entries:
        data.setdefault(e["at"][:7], []).append(e)
    (root / "mcp-ledger.json").write_text(json.dumps(data))


class McpLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def ledger(self) -> list[dict]:
        return [e for es in json.loads((self.root / "mcp-ledger.json").read_text()).values() for e in es]

    def test_logs_tool_file_and_node(self):
        r = run(self.root, "--tool", "get_variable_defs", "--file", "8zu7tm2zEspUHv7km3cBSJ", "--node", "70-926")
        self.assertEqual(r.returncode, 0, r.stderr)
        [e] = self.ledger()
        self.assertEqual((e["tool"], e["file"], e["node"]), ("get_variable_defs", "8zu7tm2zEspUHv7km3cBSJ", "70:926"))
        self.assertNotIn("helper", e)
        self.assertIn("MCP budget: 1/15", r.stdout)

    def test_refuses_at_the_cap_and_logs_nothing(self):
        seed(self.root, [{"at": stamp(1), "tool": "get_variable_defs"}] * 15)
        r = run(self.root, "--tool", "get_variable_defs")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("MCP budget used up: 15/15", r.stderr)
        self.assertEqual(len(self.ledger()), 15)

    def test_over_budget_allows_the_call(self):
        seed(self.root, [{"at": stamp(1), "tool": "get_variable_defs"}] * 15)
        self.assertEqual(run(self.root, "--tool", "get_variable_defs", "--over-budget").returncode, 0)
        self.assertEqual(len(self.ledger()), 16)

    def test_cap_is_configurable(self):
        (self.root / "targets.json").write_text(json.dumps({"mcp_monthly_budget": 1, "targets": []}))
        self.assertEqual(run(self.root, "--tool", "get_metadata").returncode, 0)
        self.assertNotEqual(run(self.root, "--tool", "get_metadata").returncode, 0)

    def test_window_is_rolling_30_days_not_the_calendar_month(self):
        seed(self.root, [{"at": stamp(29), "tool": "get_variable_defs"}] * 15
             + [{"at": stamp(31), "tool": "get_variable_defs"}] * 15)
        r = run(self.root, "--tool", "get_variable_defs")
        self.assertNotEqual(r.returncode, 0, "calls 29 days ago still count, whatever month they fell in")
        seed(self.root, [{"at": stamp(31), "tool": "get_variable_defs"}] * 15)
        self.assertEqual(run(self.root, "--tool", "get_variable_defs").returncode, 0)

    def test_whoami_is_exempt(self):
        r = run(self.root, "--tool", "whoami")
        self.assertEqual(r.returncode, 0)
        self.assertFalse((self.root / "mcp-ledger.json").exists())

    def test_helpers_are_logged_marked_and_counted(self):
        run(self.root, "--tool", "create_session", "--file", "8zu7tm2zEspUHv7km3cBSJ")
        [e] = self.ledger()
        self.assertTrue(e["helper"])
        self.assertIn("MCP budget: 1/15", run(self.root).stdout)

    def test_refused_call_keeps_the_error_and_stops_counting(self):
        run(self.root, "--tool", "get_variable_defs", "--node", "70:926")
        r = run(self.root, "--tool", "get_variable_defs", "--node", "70:926",
                "--refused", "monthly tool call limit reached", "--retry-after", "3600")
        self.assertEqual(r.returncode, 0, r.stderr)
        [e] = self.ledger()
        self.assertEqual((e["refused"], e["error"], e["retry_after"]),
                         (True, "monthly tool call limit reached", 3600))
        self.assertIn("MCP budget: 0/15", r.stdout)

    def test_refused_call_with_no_logged_call_is_still_recorded(self):
        run(self.root, "--tool", "get_screenshot", "--refused", "limit")
        [e] = self.ledger()
        self.assertTrue(e["refused"])

    def test_rejects_a_malformed_node_id(self):
        self.assertNotEqual(run(self.root, "--tool", "get_metadata", "--node", "abc").returncode, 0)


if __name__ == "__main__":
    unittest.main()

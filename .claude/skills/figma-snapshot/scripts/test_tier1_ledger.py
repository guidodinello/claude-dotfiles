"""Unit tests for the REST Tier 1 ledger in figma_snapshot.py. Run: python3 -m unittest test_tier1_ledger"""

import email.message
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figma_snapshot as fs  # ty: ignore[unresolved-import]

dt = fs.dt


def at(stamp: str) -> dt.datetime:
    return fs.parse_stamp(stamp)


def stamp(days_ago: float = 0, seconds_ago: float = 0) -> str:
    t = dt.datetime.now(dt.UTC) - dt.timedelta(days=days_ago, seconds=seconds_ago)
    return t.strftime("%Y-%m-%dT%H:%MZ")


class Tier1LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "tier1-ledger.json"

    def tearDown(self):
        self.tmp.cleanup()

    def seed(self, entries: list[dict]) -> None:
        data: dict = {}
        for e in entries:
            data.setdefault(e["at"][:7], []).append(e)
        self.path.write_text(json.dumps(data))

    def ledger(self, budget: int = 15, allow_over: bool = False) -> fs.Ledger:
        return fs.Ledger(path=self.path, budget=budget, allow_over=allow_over)

    def test_on_1_december_the_429_blocks_not_the_month_count(self):
        """The 1 Dec 2026 case: 15 calls in November, then a 429 on 1 Dec whose Retry-After ends 2 Dec."""
        self.seed([{"at": "2026-11-30T14:53Z", "call": "/images/x"}] * 15
                  + [{"at": "2026-12-01T14:12Z", "call": "/files/x/nodes", "refused": True,
                      "retry_after": 92649, "limit_type": "low"}])
        ledger = self.ledger()
        self.assertEqual(ledger.used(now=at("2026-12-01T14:13Z")), 0, "November's calls are not December's")
        self.assertEqual(ledger.blocked_until(now=at("2026-12-01T14:13Z")),
                         at("2026-12-01T14:12Z") + dt.timedelta(seconds=92649))
        self.assertIsNone(ledger.blocked_until(now=at("2026-12-02T15:57Z")), "the pull may go once it expires")

    def test_the_cap_counts_the_calendar_month(self):
        self.seed([{"at": "2026-11-30T23:59Z", "call": "/files/x"}])
        self.assertEqual(self.ledger().used(now=at("2026-11-30T23:59Z")), 1)
        self.assertEqual(self.ledger().used(now=at("2026-12-01T00:00Z")), 0)

    def test_cap_refuses_unless_over_budget(self):
        self.seed([{"at": stamp(), "call": "/files/x"}] * 15)
        with self.assertRaisesRegex(fs.SnapshotError, "15/15 this month"):
            self.ledger().ensure_room("/files/x")
        self.ledger(allow_over=True).ensure_room("/files/x")

    def test_refused_calls_do_not_count(self):
        self.seed([{"at": stamp(), "call": "/files/x", "refused": True, "retry_after": 1}])
        self.assertEqual(self.ledger().used(), 0)

    def test_429_blocks_until_retry_after_even_with_over_budget(self):
        self.seed([{"at": stamp(seconds_ago=60), "call": "/files/x", "refused": True, "retry_after": 92649}])
        with self.assertRaisesRegex(fs.SnapshotError, "Retry-After that ends"):
            self.ledger(allow_over=True).ensure_room("/files/x")
        self.assertIn("blocked by a 429 until", self.ledger().summary())

    def test_429_stops_blocking_once_retry_after_has_passed(self):
        self.seed([{"at": stamp(days_ago=2), "call": "/files/x", "refused": True, "retry_after": 92649}])
        self.assertIsNone(self.ledger().blocked_until())
        self.ledger().ensure_room("/files/x")

    def test_a_tier1_429_is_recorded_with_retry_after_and_limit_type(self):
        headers = email.message.Message()
        headers["Retry-After"] = "92649"
        headers["X-Figma-Rate-Limit-Type"] = "low"
        err = urllib.error.HTTPError(fs.API + "/files/x/nodes", 429, "Too Many Requests", headers, None)
        client = fs.Client(op_ref=None, ledger=self.ledger(), _token="t")
        with mock.patch.object(fs.urllib.request, "urlopen", side_effect=err):
            with self.assertRaisesRegex(fs.SnapshotError, "429 on a Tier 1 call"):
                client.get("/files/x/nodes?ids=1:1", tier=1)
        [e] = [e for es in json.loads(self.path.read_text()).values() for e in es]
        self.assertEqual((e["call"], e["refused"], e["retry_after"], e["limit_type"]),
                         ("/files/x/nodes", True, 92649, "low"))
        with self.assertRaisesRegex(fs.SnapshotError, "Retry-After that ends"):
            client.get("/files/x/nodes?ids=1:1", tier=1)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for the Figma comments in figma_snapshot.py. Run: python3 -m unittest test_comments"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figma_snapshot as fs  # ty: ignore[unresolved-import]


def frame(fid: str, name: str, x: float, children: list | None = None) -> dict:
    return {"id": fid, "name": name, "type": "FRAME", "absoluteBoundingBox": {"x": x, "y": 0, "width": 100, "height": 200},
            "children": children or []}


PAGE = {"id": "0:1", "name": "Flows", "type": "CANVAS", "children": [
    frame("1:1", "Welcome", 0, [{"id": "1:2", "name": "Title", "type": "TEXT", "characters": "Hi",
                                 "absoluteBoundingBox": {"x": 10, "y": 10, "width": 50, "height": 20}}]),
    frame("2:1", "Done", 300),
]}


def comment(cid: str, message: str, created: str, **extra) -> dict:
    return {"id": cid, "message": message, "created_at": created, "resolved_at": None, "parent_id": "",
            "user": {"handle": "marta", "email": "marta@example.com", "img_url": "x"}, "reactions": [], **extra}


COMMENTS = {"comments": [
    comment("10", "Make the title bigger", "2026-12-01T10:00:00Z", order_id=1,
            client_meta={"node_id": "1:2", "node_offset": {"x": 1, "y": 2}}),
    comment("11", "Agreed, 24px", "2026-12-01T11:00:00Z", parent_id="10"),
    comment("12", "Region on Done", "2026-12-02T10:00:00Z", order_id=2,
            client_meta={"node_id": "2:1", "node_offset": {"x": 0, "y": 0}, "region_height": 10, "region_width": 10}),
    comment("13", "Old note\nsecond line", "2026-11-20T10:00:00Z", order_id=3, resolved_at="2026-11-25T10:00:00Z",
            client_meta={"node_id": "I1:1;5:6", "node_offset": {"x": 0, "y": 0}}),
    comment("14", "Floating on the canvas", "2026-12-03T10:00:00Z", order_id=4, client_meta={"x": 5, "y": 5}),
    comment("15", "On another page", "2026-12-03T11:00:00Z", order_id=5,
            client_meta={"node_id": "99:1", "node_offset": {"x": 0, "y": 0}}),
]}


class FakeClient:
    def __init__(self, body: dict):
        self.body, self.calls = body, []

    def get(self, path: str, tier: int) -> dict:
        self.calls.append((path, tier))
        return self.body


class CommentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.target = {"name": "t", "file_key": "abc", "nodes": ["0:1"]}
        (self.root / "t").mkdir()
        (self.root / "t" / "nodes.json").write_text(json.dumps({"nodes": {"0:1": {"document": PAGE}}}))
        self.client = FakeClient(COMMENTS)
        fs.cmd_comments(self.client, self.root, [self.target])  # ty: ignore[invalid-argument-type]
        self.readme = (self.root / "t" / "flows" / "README.md").read_text()
        self.index = (self.root / "t" / "COMMENTS.md").read_text()

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_tier_2_call_with_markdown(self):
        self.assertEqual(self.client.calls, [("/files/abc/comments?as_md=true", 2)])

    def test_frame_and_region_comments_land_on_their_screens(self):
        self.assertIn("on 01-welcome", self.readme)
        self.assertIn("> Make the title bigger", self.readme)
        self.assertIn("on 02-done", self.readme)
        self.assertIn("> Region on Done", self.readme)

    def test_reply_is_nested_under_its_thread(self):
        top = self.readme.index("Make the title bigger")
        reply = self.readme.index("reply by **marta**")
        self.assertLess(top, reply)
        self.assertIn("    > Agreed, 24px", self.readme)

    def test_resolved_thread_comes_after_open_ones_with_its_date(self):
        self.assertIn("resolved 2026-11-25", self.readme)
        self.assertLess(self.readme.index("### Open (2)"), self.readme.index("### Resolved (1"))
        self.assertIn("  > Old note\n", self.readme)
        self.assertNotIn("second line", self.readme)

    def test_unanchored_and_other_page_comments_go_to_the_index(self):
        self.assertIn("## Unanchored or on other pages", self.index)
        self.assertIn("> Floating on the canvas", self.index)
        self.assertIn("node `99:1`", self.index)
        self.assertNotIn("Floating on the canvas", self.readme)

    def test_counts_threads_not_replies(self):
        self.assertIn("5 threads, 4 open", self.index)

    def test_no_email_is_written(self):
        saved = (self.root / "t" / "comments.json").read_text()
        for text in (saved, self.readme, self.index):
            self.assertNotIn("@example.com", text)

    def test_comment_text_is_quoted_as_data(self):
        self.assertIn(fs.COMMENTS_NOTE, self.readme)
        self.assertIn(fs.UNTRUSTED_BANNER, self.index)

    def test_refetch_counts_only_new_comments(self):
        _, new = fs.fetch_comments(self.client, self.target, self.root / "t")  # ty: ignore[invalid-argument-type]
        self.assertEqual(new, 0)


class RefusingClient:
    def __init__(self, error: Exception):
        self.error, self.calls = error, 0

    def get(self, path: str, tier: int) -> dict:
        self.calls += 1
        if "/files/no/" in path:
            raise self.error
        return {"comments": []}


class FailureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.targets = [{"name": "a", "file_key": "no", "nodes": []}, {"name": "b", "file_key": "ok", "nodes": []}]

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_refused_file_is_reported_and_the_rest_still_run(self):
        client = RefusingClient(fs.SnapshotError("HTTP 403"))
        self.assertEqual(fs.cmd_comments(client, self.root, self.targets), 1)  # ty: ignore[invalid-argument-type]
        self.assertEqual(client.calls, 2)
        self.assertTrue((self.root / "b" / "COMMENTS.md").exists())

    def test_a_429_stops_the_run(self):
        client = RefusingClient(fs.RateLimited("429"))
        with self.assertRaises(fs.RateLimited):
            fs.cmd_comments(client, self.root, self.targets)  # ty: ignore[invalid-argument-type]
        self.assertEqual(client.calls, 1)


class StaleNodesTest(unittest.TestCase):
    def test_a_node_added_since_the_last_pull_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "t").mkdir()
            (root / "t" / "nodes.json").write_text(json.dumps({"nodes": {"0:1": {"document": PAGE}}}))
            target = {"name": "t", "file_key": "abc", "nodes": ["0:1", "8:8"]}
            self.assertEqual(fs.cmd_comments(FakeClient(COMMENTS), root, [target]), 0)  # ty: ignore[invalid-argument-type]
            self.assertIn("> Make the title bigger", (root / "t" / "flows" / "README.md").read_text())


class PullRefreshTest(unittest.TestCase):
    def test_an_up_to_date_pull_still_refreshes_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "t").mkdir()
            (root / "t" / "state.json").write_text(json.dumps({"version": "v1", "screens": {}}))
            client = MetaClient(root)
            fs.cmd_pull(client, root, [{"name": "t", "file_key": "abc", "nodes": ["0:1"]}],  # ty: ignore[invalid-argument-type]
                        force=False, nodes_json=None, render=False)
            self.assertIn(("/files/abc/comments?as_md=true", 2), client.calls)
            self.assertTrue((root / "t" / "COMMENTS.md").exists())


class MetaClient(FakeClient):
    def __init__(self, root: Path):
        super().__init__(COMMENTS)
        self.ledger = fs.Ledger(path=root / "tier1-ledger.json", budget=15, allow_over=False)

    def get(self, path: str, tier: int) -> dict:
        self.calls.append((path, tier))
        return {"file": {"version": "v1", "last_touched_at": "x"}} if path.endswith("/meta") else self.body


if __name__ == "__main__":
    unittest.main()

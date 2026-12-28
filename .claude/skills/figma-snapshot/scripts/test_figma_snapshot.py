"""Unit tests for figma_snapshot.py. Run: python3 -m unittest test_figma_snapshot (from this directory)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figma_snapshot as fs  # ty: ignore[unresolved-import]


def drift(var_name: str, figma_px: float, css: str = ":root { --spacing: 4px; }") -> str:
    """DRIFT.md text for one auto-layout gap bound to a variable named `var_name`."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        frame = {"id": "1:1", "type": "FRAME", "itemSpacing": figma_px, "children": [],
                 "boundVariables": {"itemSpacing": {"type": "VARIABLE_ALIAS", "id": "VariableID:1:1"}}}
        (root / "nodes.json").write_text(json.dumps({"nodes": {"1:1": {"document": frame}}}))
        (root / "variables.json").write_text(json.dumps({"VariableID:1:1": var_name}))
        (root / "styles.css").write_text(css)
        target = {"name": "t", "nodes": ["1:1"],
                  "code_tokens": {"css": "styles.css", "scales": {"Space/": "--spacing"}}}
        _, text = fs.drift_report(target, root, root)
        return text


class ScaleStepTest(unittest.TestCase):
    def test_whole_step_matches(self):
        self.assertIn("drift: 1 match, 0 differ", drift("Space/3", 12))

    def test_decimal_comma_step_is_a_fraction(self):
        self.assertIn("drift: 1 match, 0 differ", drift("Space/1,25", 5))

    def test_decimal_point_step_is_a_fraction(self):
        self.assertIn("drift: 1 match, 0 differ", drift("Space/1.5", 6))

    def test_decimal_comma_mismatch_reports_the_real_multiplier(self):
        text = drift("Space/1,25", 6)
        self.assertIn("`--spacing` × 1.25 | `5px`", text)
        self.assertNotIn("× 25", text)


if __name__ == "__main__":
    unittest.main()


class FakeImagesClient:
    def __init__(self, fail_on_call: int | None = None):
        self.calls: list[tuple[list[str], int]] = []
        self.fail_on_call = fail_on_call

    def get(self, path: str, tier: int, timeout: int = 300) -> dict:
        ids = path.split("ids=")[1].split("&")[0].split(",")
        self.calls.append((ids, timeout))
        if len(self.calls) == self.fail_on_call:
            raise TimeoutError("The read operation timed out")
        return {"images": {i: f"https://render/{i}" for i in ids}}


class RenderInBatchesTest(unittest.TestCase):
    def setUp(self):
        self.downloaded: list[Path] = []
        original = fs.download_all
        fs.download_all = lambda url_to_path: self.downloaded.extend(url_to_path.values())
        self.addCleanup(setattr, fs, "download_all", original)

    def render(self, client: FakeImagesClient, count: int) -> None:
        ids = [f"1:{n}" for n in range(count)]
        list(fs.render_in_batches(client, "key", ids, {i: Path(f"{i}.png") for i in ids}))

    def test_171_frames_go_out_in_4_calls_of_at_most_50(self):
        client = FakeImagesClient()
        self.render(client, 171)
        self.assertEqual([len(ids) for ids, _ in client.calls], [50, 50, 50, 21])
        self.assertEqual(len(self.downloaded), 171)

    def test_each_call_uses_the_long_images_timeout(self):
        client = FakeImagesClient()
        self.render(client, 60)
        self.assertEqual({timeout for _, timeout in client.calls}, {fs.IMAGES_TIMEOUT_S})

    def test_a_failed_batch_keeps_the_pngs_of_the_batches_before_it(self):
        client = FakeImagesClient(fail_on_call=2)
        with self.assertRaises(TimeoutError):
            self.render(client, 120)
        self.assertEqual(len(self.downloaded), 50)

    def test_images_calls_rounds_up(self):
        self.assertEqual([fs.images_calls(n) for n in (0, 1, 50, 51, 171)], [0, 1, 1, 2, 4])

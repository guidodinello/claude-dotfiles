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

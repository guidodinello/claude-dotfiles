"""Unit tests for the Layout, Component instances and extra Styles lines. Run: python3 -m unittest test_layout"""

import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figma_snapshot as fs  # ty: ignore[unresolved-import]


def bbox(w: float, h: float) -> dict:
    return {"x": 0, "y": 0, "width": w, "height": h}


def row(name: str) -> dict:
    return {"id": f"r-{name}", "name": "Row", "type": "FRAME", "layoutMode": "HORIZONTAL", "itemSpacing": 8,
            "layoutSizingHorizontal": "FILL", "layoutSizingVertical": "HUG", "absoluteBoundingBox": bbox(300, 40),
            "children": [{"id": f"t-{name}", "name": "Label", "type": "TEXT", "characters": name}]}


BUTTON = {"id": "5:1", "name": "Button", "type": "INSTANCE", "componentId": "c:1", "absoluteBoundingBox": bbox(80, 32),
          "componentProperties": {"Size": {"type": "VARIANT", "value": "sm"},
                                  "Disabled#1:0": {"type": "BOOLEAN", "value": False},
                                  "Label#2:0": {"type": "TEXT", "value": "Save"},
                                  "Icon#3:0": {"type": "INSTANCE_SWAP", "value": "c:2"}},
          "children": [{"id": "5:2", "name": "Inner", "type": "FRAME", "children": []}]}

SCREEN = {"id": "1:1", "name": "Card", "type": "FRAME", "layoutMode": "VERTICAL", "itemSpacing": 16,
          "paddingTop": 24, "paddingRight": 24, "paddingBottom": 24, "paddingLeft": 24, "clipsContent": True,
          "primaryAxisAlignItems": "CENTER", "layoutSizingHorizontal": "FIXED", "layoutSizingVertical": "HUG",
          "minWidth": 320, "absoluteBoundingBox": bbox(360, 400),
          "boundVariables": {"itemSpacing": {"type": "VARIABLE_ALIAS", "id": "VariableID:9:9"}},
          "effects": [{"type": "DROP_SHADOW", "visible": True, "color": {"r": 0, "g": 0, "b": 0, "a": 0.25},
                       "offset": {"x": 0, "y": 2}, "radius": 8, "spread": 1},
                      {"type": "BACKGROUND_BLUR", "visible": True, "radius": 12}],
          "children": [row("a"), row("b"), row("c"), BUTTON,
                       {"id": "6:1", "name": "Badge", "type": "FRAME", "layoutPositioning": "ABSOLUTE",
                        "opacity": 0.5, "absoluteBoundingBox": bbox(20, 20), "children": []},
                       {"id": "7:1", "name": "Body", "type": "TEXT", "characters": "Long text",
                        "style": {"fontFamily": "Inter", "fontWeight": 400, "fontSize": 14, "lineHeightPx": 20,
                                  "textDecoration": "UNDERLINE", "textAlignHorizontal": "CENTER",
                                  "textAutoResize": "TRUNCATE", "textTruncation": "ENDING", "maxLines": 2,
                                  "paragraphSpacing": 8}, "fills": []}]}

LIB = fs.Library(tokens=fs.Tokens(names={"VariableID:9:9": "Space/4"}),
                 components={"c:1": ("Size=sm", "Button"), "c:2": ("Icons/Plus", None)})


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.lines = fs.screen_layout(SCREEN, LIB)
        self.text = "\n".join(self.lines)

    def test_root_line_reads_like_css(self):
        self.assertEqual(self.lines[1], "Card (column, 360 × hug, gap 16(Space/4), pad 24, justify center, "
                                        "min-w 320, clip)")

    def test_identical_siblings_collapse(self):
        self.assertIn("  3 × Row (row, fill × hug, gap 8)", self.text)
        self.assertEqual(self.text.count("Row ("), 1)

    def test_text_leaves_are_skipped(self):
        self.assertNotIn("Label (", self.text)
        self.assertNotIn("Body", self.text)

    def test_instance_is_a_leaf_with_its_props(self):
        self.assertIn('[Button: Size=sm, Disabled=false, Label="Save", Icon=Icons/Plus]\n', self.text)
        self.assertNotIn("Inner", self.text)

    def test_absolute_child_is_marked(self):
        self.assertIn("Badge (absolute)", self.text)

    def test_depth_cap(self):
        deep = {"id": "d0", "name": "L0", "type": "FRAME", "children": []}
        node = deep
        for i in range(1, 10):
            child = {"id": f"d{i}", "name": f"L{i}", "type": "FRAME", "children": []}
            node["children"].append(child)
            node = child
        text = "\n".join(fs.screen_layout(deep, LIB))
        self.assertIn(f"L{fs.LAYOUT_DEPTH_MAX}", text)
        self.assertNotIn(f"L{fs.LAYOUT_DEPTH_MAX + 1}", text)
        self.assertIn("children not shown (depth cap)", text)


class GridAndEdgeCasesTest(unittest.TestCase):
    def test_grid_shows_tracks_and_gaps(self):
        grid = {"id": "g", "name": "Grid", "type": "FRAME", "layoutMode": "GRID", "gridColumnCount": 3,
                "gridRowCount": 2, "gridColumnGap": 16, "gridRowGap": 8, "itemSpacing": 0, "children": []}
        self.assertEqual(fs.screen_layout(grid, LIB)[1], "Grid (grid, 3 cols, 2 rows, col-gap 16, row-gap 8)")

    def test_shadow_without_color_does_not_crash(self):
        node = {"id": "s", "name": "S", "type": "FRAME",
                "effects": [{"type": "DROP_SHADOW", "offset": {"x": 0, "y": 1}, "radius": 2}]}
        self.assertIn("`?`", fs.effect_lines(node, LIB.tokens)[0])

    def test_fixed_box_text_is_the_unmarked_default(self):
        self.assertEqual(fs.text_details({"textAutoResize": "NONE"}), "")
        self.assertEqual(fs.text_details({"textAutoResize": "HEIGHT"}), " fixed-width")


class InstancesTest(unittest.TestCase):
    def test_distinct_instances_with_counts(self):
        twice = {**SCREEN, "children": [BUTTON, BUTTON]}
        self.assertEqual(fs.screen_instances(twice, LIB),
                         ['- `Button: Size=sm, Disabled=false, Label="Save", Icon=Icons/Plus` × 2'])


class StylesTest(unittest.TestCase):
    def setUp(self):
        self.text = "\n".join(fs.screen_styles(SCREEN, LIB.tokens))

    def test_text_details(self):
        self.assertIn("Inter 400 14px/20 underline align-center truncate 2 lines paragraph-gap 8", self.text)

    def test_shadow_blur_and_opacity(self):
        self.assertIn("Drop shadow x 0 y 2 blur 8 spread 1 `#000000 25%` (raw): Card", self.text)
        self.assertIn("Background blur 12 (raw): Card", self.text)
        self.assertIn("Opacity 50% (raw): Badge", self.text)

    def test_effect_style_is_marked(self):
        styled = {**SCREEN, "styles": {"effect": "S:1"}}
        self.assertIn("(style `S:1`)", "\n".join(fs.screen_styles(styled, LIB.tokens)))

    def test_auto_layout_is_only_in_the_layout_section(self):
        self.assertNotIn("Auto-layout", self.text)


if __name__ == "__main__":
    unittest.main()

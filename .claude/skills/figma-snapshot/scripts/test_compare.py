"""Unit tests for `compare` and its stdlib PNG codec in figma_snapshot.py. Run: python3 -m unittest test_compare"""

import json
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figma_snapshot as fs  # ty: ignore[unresolved-import]

WHITE, BLACK, RED = (255, 255, 255), (0, 0, 0), (255, 0, 0)


def image(width: int, height: int, color: tuple[int, int, int] = WHITE) -> fs.Image:
    return fs.Image(width, height, bytearray(bytes(color) * (width * height)))


def paint(img: fs.Image, x0: int, y0: int, w: int, h: int, color: tuple[int, int, int]) -> fs.Image:
    for y in range(y0, y0 + h):
        for x in range(x0, x0 + w):
            img.rgb[(y * img.width + x) * 3:(y * img.width + x) * 3 + 3] = bytes(color)
    return img


def encode(rows: list[bytes], width: int, color_type: int, filters: list[int], depth: int = 8) -> bytes:
    """A PNG whose rows use the given filter types, to exercise every branch of the reader."""
    bpp = fs.PNG_CHANNELS[color_type]
    out, prev = b"", bytes(len(rows[0]))
    for row, kind in zip(rows, filters):
        enc = bytearray()
        for x, value in enumerate(row):
            a = row[x - bpp] if x >= bpp else 0
            b, c = prev[x], (prev[x - bpp] if x >= bpp else 0)
            guess = a + b - c
            paeth = a if abs(guess - a) <= abs(guess - b) and abs(guess - a) <= abs(guess - c) \
                else b if abs(guess - b) <= abs(guess - c) else c
            enc.append((value - (0, a, b, (a + b) // 2, paeth)[kind]) & 255)
        out += bytes([kind]) + bytes(enc)
        prev = row

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    header = struct.pack(">IIBBBBB", width, len(rows), depth, color_type, 0, 0, 0)
    return fs.PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(out)) + chunk(b"IEND", b"")


class PngTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_row_filter_decodes(self):
        rows = [bytes([10, 20, 30, 40, 50, 60, 70, 80, 90]) for _ in range(5)]
        rows = [bytes((v + 7 * y) % 256 for v in r) for y, r in enumerate(rows)]
        (self.dir / "f.png").write_bytes(encode(rows, 3, 2, [0, 1, 2, 3, 4]))
        self.assertEqual(bytes(fs.read_png(self.dir / "f.png").rgb), b"".join(rows))

    def test_alpha_is_flattened_onto_white(self):
        (self.dir / "a.png").write_bytes(encode([bytes([0, 0, 0, 0, 0, 0, 0, 255])], 2, 6, [0]))
        self.assertEqual(bytes(fs.read_png(self.dir / "a.png").rgb), bytes([255, 255, 255, 0, 0, 0]))

    def test_gray_becomes_rgb(self):
        (self.dir / "g.png").write_bytes(encode([bytes([7, 200])], 2, 0, [1]))
        self.assertEqual(bytes(fs.read_png(self.dir / "g.png").rgb), bytes([7, 7, 7, 200, 200, 200]))

    def test_unsupported_depth_fails_loudly(self):
        (self.dir / "d.png").write_bytes(encode([bytes(6)], 1, 2, [0], depth=16))
        with self.assertRaises(fs.SnapshotError):
            fs.read_png(self.dir / "d.png")

    def test_write_then_read_round_trips(self):
        img = paint(image(4, 3), 1, 1, 2, 1, RED)
        fs.write_png(self.dir / "w.png", img)
        self.assertEqual(fs.read_png(self.dir / "w.png").rgb, img.rgb)


class CompareTest(unittest.TestCase):
    def test_identical_images_have_no_regions(self):
        cmp = fs.compare_images(image(40, 40), image(40, 40))
        self.assertEqual((cmp.different, cmp.regions), (0, []))

    def test_a_changed_block_is_one_boxed_region(self):
        cmp = fs.compare_images(image(64, 64), paint(image(64, 64), 20, 20, 8, 8, RED))
        self.assertEqual(cmp.different, 64)
        self.assertEqual([(r.x, r.y, r.w, r.h) for r in cmp.regions], [(16, 16, 16, 16)])

    def test_a_one_pixel_shift_counts_as_anti_aliasing_unless_strict(self):
        design = paint(image(32, 32), 10, 0, 4, 32, BLACK)
        shot = paint(image(32, 32), 11, 0, 4, 32, BLACK)
        loose = fs.compare_images(design, shot)
        self.assertEqual((loose.different, loose.regions), (0, []))
        self.assertGreater(loose.aa, 0)
        self.assertTrue(fs.compare_images(design, shot, aa=False).regions)

    def test_a_small_color_change_is_under_the_threshold(self):
        self.assertEqual(fs.compare_images(image(8, 8), image(8, 8, (250, 250, 250))).different, 0)

    def test_ignored_box_is_skipped(self):
        shot = paint(image(64, 64), 20, 20, 8, 8, RED)
        cmp = fs.compare_images(image(64, 64), shot, ignore=[(16, 16, 20, 20)])
        self.assertEqual((cmp.different, cmp.regions), (0, []))
        self.assertEqual(cmp.compared, 64 * 64 - 400)

    def test_a_size_difference_counts_as_mismatch_not_scaling(self):
        cmp = fs.compare_images(image(10, 10), image(10, 20))
        self.assertEqual((cmp.width, cmp.height, cmp.different), (10, 20, 100))

    def test_offset_aligns_a_shifted_screenshot(self):
        design = paint(image(40, 40), 10, 10, 10, 10, BLACK)
        shot = paint(image(45, 43), 15, 13, 10, 10, BLACK)
        cmp = fs.compare_images(design, shot, offset=(-5, -3))
        self.assertEqual((cmp.width, cmp.height, cmp.regions), (40, 40, []))


def node(nid: str, name: str, x: float, y: float, w: float, h: float, children: list | None = None, **extra) -> dict:
    return {"id": nid, "name": name, "type": "FRAME", "absoluteBoundingBox": {"x": x, "y": y, "width": w, "height": h},
            "children": children or [], **extra}


# A 100x100 screen at (1000, 2000): its PNG is 200x200. A full-screen overlay with no children, a 50-wide panel on
# the right holding a card, and a hidden layer that must never name anything.
SCREEN = node("1:2", "Home", 1000, 2000, 100, 100, [
    node("1:3", "Overlay", 1000, 2000, 100, 100),
    node("1:4", "Panel", 1050, 2000, 50, 100, [node("I1:5;7:8", "Card", 1055, 2005, 30, 30)]),
    node("1:9", "Hidden", 1000, 2000, 10, 10, visible=False),
])


class RegionTest(unittest.TestCase):
    def setUp(self):
        self.limit = fs.COMPARE_REGION_MAX_PX
        fs.COMPARE_REGION_MAX_PX = 64

    def tearDown(self):
        fs.COMPARE_REGION_MAX_PX = self.limit

    def test_a_sparse_ring_is_split_into_tiles_not_one_screen_sized_box(self):
        shot = image(200, 200)
        for box in ((0, 0, 200, 2), (0, 198, 200, 2), (0, 0, 2, 200), (198, 0, 2, 200)):
            paint(shot, *box, BLACK)
        regions = fs.compare_images(image(200, 200), shot).regions
        self.assertEqual(len(regions), 12)
        self.assertTrue(all(r.w <= 64 and r.h <= 64 for r in regions))

    def test_differ_counts_only_the_regions_own_cells(self):
        shot = paint(paint(image(200, 200), 0, 0, 200, 2, BLACK), 0, 0, 2, 200, BLACK)
        for r in fs.compare_images(image(200, 200), shot).regions:
            self.assertLessEqual(r.share, 0.25)

    def test_layers_name_regions_and_screen_sized_layers_never_do(self):
        layers = fs.screen_layers(SCREEN)
        self.assertNotIn("1:3", [la.id for la in layers])
        self.assertNotIn("1:9", [la.id for la in layers])
        shot = paint(paint(image(200, 200), 114, 14, 8, 8, BLACK), 40, 150, 100, 4, BLACK)
        names = {(r.x, r.y): r.layer for r in fs.compare_images(image(200, 200), shot, layers=layers).regions}
        self.assertEqual(names[(112, 0)], "Panel / Card")
        self.assertEqual(names[(32, 144)], "Home")

    def test_a_large_region_is_split_by_the_layers_that_fit(self):
        shot = paint(image(200, 200), 0, 40, 200, 4, BLACK)
        regions = fs.compare_images(image(200, 200), shot, layers=fs.screen_layers(SCREEN)).regions
        card = [r for r in regions if r.layer == "Panel / Card"]
        self.assertEqual([(r.x, r.w) for r in card], [(112, 64)])
        self.assertTrue(all(r.w <= 64 for r in regions))

    def test_a_layer_painted_on_top_names_the_region_not_the_one_behind_it(self):
        screen = node("1:2", "Home", 0, 0, 100, 100, [
            node("2:1", "Page", 0, 0, 100, 90, [node("2:2", "Row", 50, 10, 40, 10, [node("2:3", "Cell", 55, 10, 10, 10)])]),
            node("3:1", "Drawer", 50, 0, 50, 100),
        ])
        shot = paint(image(200, 200), 114, 24, 8, 8, BLACK)
        regions = fs.compare_images(image(200, 200), shot, layers=fs.screen_layers(screen)).regions
        self.assertEqual([r.layer for r in regions], ["Drawer"])

    def test_a_split_never_hands_cells_to_a_layer_behind_another(self):
        screen = node("1:2", "Home", 0, 0, 100, 100, [
            node("2:1", "Page", 0, 0, 100, 100, [node("2:2", "Cell", 60, 10, 20, 20)]),
            node("3:1", "Drawer", 50, 0, 50, 100),
        ])
        shot = paint(image(200, 200), 0, 40, 200, 4, BLACK)
        regions = fs.compare_images(image(200, 200), shot, layers=fs.screen_layers(screen)).regions
        self.assertNotIn("Page / Cell", [r.layer for r in regions])

    def test_a_layer_exactly_at_the_limit_never_gives_a_wider_box(self):
        screen = node("1:2", "Home", 0, 0, 100, 100, [node("2:1", "Row", 4, 0, 32, 8)])
        shot = paint(image(200, 200), 0, 4, 200, 4, BLACK)
        regions = fs.compare_images(image(200, 200), shot, layers=fs.screen_layers(screen)).regions
        self.assertTrue(all(r.w <= 64 for r in regions), [(r.x, r.w) for r in regions])

    def test_a_clipping_frame_cuts_its_childrens_boxes(self):
        screen = node("1:2", "Home", 0, 0, 100, 100, [
            node("2:1", "Scroll", 0, 0, 100, 50, [node("2:2", "Body", 0, 0, 100, 100)], clipsContent=True),
        ])
        shot = paint(paint(image(200, 200), 20, 20, 8, 8, BLACK), 20, 150, 8, 8, BLACK)
        names = {r.y: r.layer for r in fs.compare_images(image(200, 200), shot, layers=fs.screen_layers(screen)).regions}
        self.assertEqual(names, {16: "Scroll / Body", 144: "Home"})


class DiffImageTest(unittest.TestCase):
    def test_red_marks_design_content_and_green_marks_screenshot_content(self):
        design, shot = paint(image(32, 32), 0, 0, 4, 4, BLACK), paint(image(32, 32), 20, 20, 4, 4, BLACK)
        out = fs.diff_image(design, shot, fs.compare_images(design, shot))
        self.assertEqual((out.at(2, 2), out.at(21, 21)), (fs.DIFF_RED, fs.DIFF_GREEN))


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "t" / "g").mkdir(parents=True)
        fs.write_png(self.root / "t" / "g" / "01-home.png", image(32, 32))
        (self.root / "t" / "state.json").write_text(json.dumps({"screens": {"1:2": {"file": "g/01-home.png"}}}))
        self.shot = self.root / "shot.png"

    def tearDown(self):
        self.tmp.cleanup()

    def run_compare(self, **kw) -> int:
        args = {"out": None, "threshold": fs.COMPARE_THRESHOLD, "ignore": [], "crop_arg": None, "offset_arg": None,
                "aa": True} | kw
        return fs.cmd_compare(self.root, str(self.shot), "t:1:2", **args)

    def test_a_match_exits_0_and_writes_four_files(self):
        fs.write_png(self.shot, image(32, 32))
        self.assertEqual(self.run_compare(), 0)
        names = sorted(p.name for p in self.root.glob("shot.compare*"))
        self.assertEqual(names, ["shot.compare-diff.png", "shot.compare-overlay.png", "shot.compare-side.png",
                                 "shot.compare.md"])
        self.assertEqual(fs.read_png(self.root / "shot.compare-side.png").width, 32 + fs.COMPARE_GAP_PX + 32)

    def test_a_difference_exits_10_and_reports_the_region(self):
        fs.write_png(self.shot, paint(image(32, 32), 0, 0, 8, 8, RED))
        self.assertEqual(self.run_compare(), fs.EXIT_CHANGED)
        report = (self.root / "shot.compare.md").read_text()
        self.assertIn("| 1 | 0, 0 | 16 x 16 | 0, 0, 8 x 8 | 25% | - |", report)
        self.assertIn("Mismatch % is not the verdict", report)

    def test_size_warning_and_crop(self):
        fs.write_png(self.shot, image(32, 40))
        self.assertEqual(self.run_compare(), fs.EXIT_CHANGED)
        self.assertIn("**Sizes differ.**", (self.root / "shot.compare.md").read_text())
        self.assertEqual(self.run_compare(crop_arg="0,0,32,32"), 0)

    def test_unknown_screen_fails(self):
        fs.write_png(self.shot, image(32, 32))
        with self.assertRaises(fs.SnapshotError):
            fs.cmd_compare(self.root, str(self.shot), "t:9:9", None, 0.1, [], None, None, True)

    def test_missing_or_corrupt_pngs_fail_with_a_message(self):
        with self.assertRaisesRegex(fs.SnapshotError, "no PNG at"):
            self.run_compare()
        fs.write_png(self.shot, image(32, 32))
        data = self.shot.read_bytes()
        self.shot.write_bytes(data[:len(data) // 2])
        with self.assertRaisesRegex(fs.SnapshotError, "truncated or corrupt|truncated PNG"):
            self.run_compare()
        (self.root / "t" / "g" / "01-home.png").unlink()
        with self.assertRaisesRegex(fs.SnapshotError, "without --no-render"):
            self.run_compare()

    def test_a_negative_crop_or_ignore_origin_is_refused(self):
        fs.write_png(self.shot, image(32, 32))
        with self.assertRaises(fs.SnapshotError):
            self.run_compare(crop_arg="-1,0,10,10")
        with self.assertRaises(fs.SnapshotError):
            self.run_compare(ignore=["0,-2,4,4"])

    def test_a_negative_offset_notes_the_strip_left_out(self):
        fs.write_png(self.shot, image(32, 32))
        self.run_compare(offset_arg="-5,-3")
        self.assertIn("first 5 columns and 3 rows fall outside", (self.root / "shot.compare.md").read_text())

    def test_region_reports_full_design_coordinates_in_its_own_files(self):
        fs.write_png(self.shot, paint(image(32, 32), 20, 20, 4, 4, RED))
        self.assertEqual(self.run_compare(region_arg="16,16,16,16"), fs.EXIT_CHANGED)
        report = (self.root / "shot.region-16-16-16-16.compare.md").read_text()
        self.assertIn("| 1 | 16, 16 | 16 x 16 |", report)
        self.assertEqual(fs.read_png(self.root / "shot.region-16-16-16-16.compare-diff.png").width, 16)
        self.assertFalse((self.root / "shot.compare.md").exists())

    def test_region_finds_the_screenshot_part_through_the_offset(self):
        fs.write_png(self.root / "t" / "g" / "01-home.png", paint(image(32, 32), 20, 20, 4, 4, BLACK))
        fs.write_png(self.shot, paint(image(40, 40), 25, 23, 4, 4, BLACK))
        self.assertEqual(self.run_compare(region_arg="16,16,16,16", offset_arg="-5,-3"), 0)
        self.assertEqual(self.run_compare(region_arg="16,16,16,16"), fs.EXIT_CHANGED)

    def test_region_keeps_the_negative_offset_note(self):
        fs.write_png(self.shot, image(40, 40))
        self.run_compare(region_arg="16,16,16,16", offset_arg="-5,-3")
        report = (self.root / "shot.region-16-16-16-16.compare.md").read_text()
        self.assertIn("first 5 columns and 3 rows fall outside", report)

    def test_a_broken_nodes_json_only_drops_the_layer_names(self):
        fs.write_png(self.shot, image(32, 32))
        (self.root / "t" / "nodes.json").write_text('{"nodes": {"1:2": {"docu')
        self.assertEqual(self.run_compare(), 0)
        (self.root / "t" / "nodes.json").write_text('{"nodes": {"1:2": {}}}')
        self.assertEqual(self.run_compare(), 0)

    def test_node_compares_only_that_layer_and_names_it(self):
        frame = node("1:2", "Home", 0, 0, 16, 16, [node("I1:5;7:8", "Card", 8, 8, 8, 8)])
        (self.root / "t" / "nodes.json").write_text(json.dumps({"nodes": {"1:2": {"document": frame}}}))
        fs.write_png(self.shot, paint(paint(image(32, 32), 20, 20, 4, 4, RED), 0, 0, 4, 4, RED))
        self.assertEqual(self.run_compare(node_arg="I1:5;7:8"), fs.EXIT_CHANGED)
        report = (self.root / "shot.node-I1-5-7-8.compare.md").read_text()
        self.assertIn("Compared only layer Card", report)
        self.assertIn("| 1 | 16, 16 | 16 x 16 | 8, 8, 8 x 8 | 6% | Card (`I1:5;7:8`) |", report)
        with self.assertRaisesRegex(fs.SnapshotError, "not a visible layer"):
            self.run_compare(node_arg="9:9")

    def test_node_needs_the_screens_layers(self):
        fs.write_png(self.shot, image(32, 32))
        with self.assertRaisesRegex(fs.SnapshotError, "--node needs"):
            self.run_compare(node_arg="1:2")


if __name__ == "__main__":
    unittest.main()

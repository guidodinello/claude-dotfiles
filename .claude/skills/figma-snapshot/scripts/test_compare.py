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
        self.assertEqual([r[:4] for r in cmp.regions], [(16, 16, 16, 16)])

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
        self.assertIn("| 1 | 0, 0 | 16 x 16 | 0, 0, 8 x 8 | 25% |", report)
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


if __name__ == "__main__":
    unittest.main()

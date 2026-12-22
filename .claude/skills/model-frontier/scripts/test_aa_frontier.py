import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import aa_frontier


def model(slug, release, effort, level, index, cost, creator="anthropic", price_in=2.0):
    return {
        "id": slug,
        "slug": slug,
        "shortName": f"{release} ({effort})",
        "release": {"slug": release},
        "creator": {"slug": creator},
        "effort": {"slug": effort, "level": level},
        "intelligenceIndex": index,
        "intelligenceIndexCostPerTask": {"cost": {"total": cost, "output": cost / 2}},
        "price1mInputTokens": price_in,
        "price1mOutputTokens": price_in * 5,
        "cacheHitPrice": price_in / 20,
    }


def page(objects, version="5.0.1"):
    payload = json.dumps({"label": f"Artificial Analysis Intelligence Index v{version}", "models": objects})
    half = len(payload) // 2
    chunks = [payload[:half], payload[half:]]
    scripts = "".join(f'<script>self.__next_f.push([1,{json.dumps(c)}])</script>' for c in chunks)
    return f"<html><body>{scripts}</body></html>"


class ParsePageTest(unittest.TestCase):
    def test_reads_every_variant_across_chunks(self):
        html = page([model("s-med", "s", "medium", 30, 30.8, 0.78), model("s-high", "s", "high", 40, 42.1, 1.64)])
        version, models = aa_frontier.parse_page(html)
        self.assertEqual(version, "5.0.1")
        self.assertEqual({m["slug"]: (m["effort"], m["index"], m["cost_per_task"]) for m in models}, {"s-med": ("medium", 30.8, 0.78), "s-high": ("high", 42.1, 1.64)})

    def test_fails_loudly_without_rsc(self):
        with self.assertRaises(aa_frontier.ScrapeError):
            aa_frontier.parse_page("<html></html>")

    def test_fails_loudly_when_fields_renamed(self):
        obj = model("s-med", "s", "medium", 30, 30.8, 0.78)
        obj["aaIndex"] = obj.pop("intelligenceIndex")
        with self.assertRaises(aa_frontier.ScrapeError):
            aa_frontier.parse_page(page([obj]))

    def test_fails_on_two_index_versions(self):
        html = page([model("a", "s", "low", 10, 20, 0.5)]) + page([], version="4.3.2")
        with self.assertRaises(aa_frontier.ScrapeError):
            aa_frontier.parse_page(html)


class RobustnessTest(unittest.TestCase):
    def test_zero_cost_rows_are_dropped(self):
        _, models = aa_frontier.parse_page(page([model("free", "f", "low", 10, 20, 0.0), model("s-med", "s", "medium", 30, 31, 0.78)]))
        self.assertEqual([m["slug"] for m in models], ["s-med"])

    def test_network_error_becomes_a_scrape_error(self):
        def boom(*_args, **_kwargs):
            raise aa_frontier.urllib.error.URLError("offline")
        with mock.patch.object(aa_frontier.urllib.request, "urlopen", boom):
            with self.assertRaises(aa_frontier.ScrapeError):
                aa_frontier.fetch_page("claude-x")

    def test_newest_snapshot_compares_versions_as_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            snaps = Path(tmp) / "snapshots"
            snaps.mkdir()
            for name in ("2026-11-19-v5.0.9.json", "2026-11-19-v5.0.10.json", "2026-11-18-v5.1.0.json"):
                (snaps / name).write_text("{}")
            self.assertEqual(aa_frontier.latest_snapshot(Path(tmp)).name, "2026-11-19-v5.0.10.json")


class FrontierTest(unittest.TestCase):
    def setUp(self):
        _, self.models = aa_frontier.parse_page(page([
            model("s-med", "s", "medium", 30, 31, 0.78),
            model("s-high", "s", "high", 40, 42, 1.64),
            model("s-xhigh", "s", "xhigh", 50, 50, 4.09),
            model("o-high", "o", "high", 40, 52, 3.46, price_in=4.0),
        ]))

    def test_pareto_drops_dominated(self):
        self.assertEqual(aa_frontier.pareto(self.models), {"s-med", "s-high", "o-high"})

    def test_role_moves_hide_dominated_and_report_ratios(self):
        roles = {"review": {"release": "s", "effort": "medium"}, "coder": {"release": "s", "effort": "medium"}}
        text = "\n".join(aa_frontier.role_rows(self.models, roles))
        self.assertIn("### review, coder: now", text)
        self.assertIn("| s (high) | 42 | +11 | 2.1x | 1.0x |", text)
        self.assertIn("| o (high) | 52 | +21 | 4.4x | 2.0x |", text)
        self.assertNotIn("s (xhigh)", text)
        self.assertIn("1 dominated move(s) hidden", text)

    def test_summary_shows_best_value_and_biggest_gain(self):
        rows = aa_frontier.summary_rows(self.models, {"coder": {"release": "s", "effort": "medium"}})
        coder = next(r for r in rows if r.startswith("| coder |"))
        self.assertIn("| yes | none | s (high): +11 pts, 2.1x AA cost, 1.0x input price, 12.8 pts per extra $ | o (high): +21 pts, 4.4x AA cost, 2.0x input price, 7.8 pts per extra $ |", coder)

    def test_free_move_needs_no_pricier_input(self):
        _, models = aa_frontier.parse_page(page([
            model("s-xhigh", "s", "xhigh", 50, 50, 4.09),
            model("s-max", "s", "max", 60, 49, 5.0),
            model("o-high", "o", "high", 40, 52, 3.46, price_in=4.0),
        ]))
        rows = aa_frontier.summary_rows(models, {"critic": {"release": "s", "effort": "xhigh"}, "old": {"release": "s", "effort": "max"}})
        critic = next(r for r in rows if r.startswith("| critic |"))
        old = next(r for r in rows if r.startswith("| old |"))
        self.assertIn("| no | none |", critic)
        self.assertIn("| no | s (xhigh): +1 pts, 0.8x AA cost, 1.0x input price |", old)

    def test_svg_marks_roles_sharing_a_point_once(self):
        roles = {"review": {"release": "s", "effort": "medium"}, "coder": {"release": "s", "effort": "medium"}}
        svg = aa_frontier.render_svg(self.models, roles, "5.0.1", "2026-11-19")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn(">review, coder</text>", svg)
        self.assertEqual(svg.count('r="9"'), 1)

    def test_svg_draws_the_frontier_band_under_the_model_lines(self):
        svg = aa_frontier.render_svg(self.models, {}, "5.0.1", "2026-11-19")
        lines = [line for line in svg.splitlines() if line.startswith("<polyline")]
        self.assertGreater(len(lines), 1)
        self.assertIn(aa_frontier.FRONTIER_BAND, lines[0])
        self.assertFalse(any(aa_frontier.FRONTIER_BAND in line for line in lines[1:]))


if __name__ == "__main__":
    unittest.main()

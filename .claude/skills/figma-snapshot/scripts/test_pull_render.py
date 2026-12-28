"""Unit tests for what a pull renders, and for `pull --nodes-json <saved> --render`.
Run: python3 -m unittest test_pull_render"""

import json
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_figma import FakeFigma, FigmaCase, frame, page  # ty: ignore[unresolved-import]

TARGET = {"name": "app", "file_key": "KEY", "nodes": ["0:1"]}


class PullCase(FigmaCase):
    def setUp(self) -> None:
        super().setUp()
        self.configure(TARGET)
        self.figma = FakeFigma(page("0:1", "Flows", frame("1:1", "Welcome"), frame("2:1", "Done", 300)))
        self.saved = self.root / "app" / "nodes.json"

    def pngs(self, target: str = "app") -> dict[str, str]:
        return {p.name: p.read_text() for p in (self.root / target).rglob("*.png")}

    def edit(self, *frames: dict, version: str) -> None:
        self.figma.pages["0:1"] = page("0:1", "Flows", *frames)
        self.figma.version = version

    def render_saved(self, *extra: str) -> tuple[object, str, str]:
        self.figma.tier1.clear()
        return self.run_cli(self.figma, "pull", "app", "--nodes-json", str(self.saved), "--render", *extra)


class RenderSavedResponseTest(PullCase):
    def test_renders_after_a_no_render_pull_without_force(self):
        self.run_cli(self.figma, "pull", "app", "--no-render")
        self.assertEqual(self.pngs(), {})
        code, out, _ = self.render_saved()
        self.assertEqual(code, 0)
        self.assertEqual(set(self.pngs()), {"01-welcome.png", "02-done.png"})
        self.assertEqual(self.figma.tier1, ["/images/KEY?ids=1:1,2:1&scale=2&format=png"], "no /nodes call")
        self.assertIn("removed 0, rendered 2", out)

    def test_dry_run_reports_the_real_counts_and_spends_nothing(self):
        self.run_cli(self.figma, "pull", "app", "--no-render")
        _, out, _ = self.render_saved("--dry-run")
        self.assertIn("2 PNGs to render", out)
        self.assertIn("1 Tier 1 call(s)", out)
        self.assertEqual((self.figma.tier1, self.pngs()), ([], {}))

    def test_a_second_render_finds_nothing_left_to_do(self):
        self.run_cli(self.figma, "pull", "app")
        _, out, _ = self.render_saved()
        self.assertIn("rendered 0", out)
        self.assertEqual(self.figma.tier1, [])

    def test_a_replay_without_render_still_stops_at_up_to_date(self):
        self.run_cli(self.figma, "pull", "app", "--no-render")
        _, out, _ = self.run_cli(self.figma, "pull", "app", "--nodes-json", str(self.saved))
        self.assertIn("app: up to date (version v1), no Tier 1 call made", out)

    def test_a_stale_response_is_still_refused(self):
        self.run_cli(self.figma, "pull", "app", "--no-render")
        self.figma.version = "v2"
        code, _, _ = self.render_saved()
        self.assertIn("is version v1, the file is now v2", str(code))
        self.assertEqual(self.figma.tier1, [])

    def test_another_targets_response_is_refused_and_keeps_the_pngs(self):
        self.configure(TARGET, {"name": "other", "file_key": "KEY", "nodes": ["0:2"]})
        self.figma.pages["0:2"] = page("0:2", "Settings", frame("3:1", "Profile"))
        self.run_cli(self.figma, "pull")
        for extra in ([], ["--dry-run"]):
            with self.subTest(extra=extra):
                code, _, _ = self.run_cli(self.figma, "pull", "other", "--nodes-json", str(self.saved),
                                          "--render", *extra)
                self.assertIn("has no entry for 0:2", str(code))
                self.assertEqual(set(self.pngs("other")), {"01-profile.png"})

    def test_a_deleted_node_is_a_removal_not_a_refusal(self):
        self.run_cli(self.figma, "pull", "app")
        del self.figma.pages["0:1"]
        self.figma.version = "v2"
        self.run_cli(self.figma, "pull", "app", "--no-render", "--again")
        code, out, _ = self.render_saved()
        self.assertEqual(code, 0)
        self.assertIn("app: 0 screens.", out)

    def test_render_and_no_render_together_are_rejected(self):
        code, _, err = self.render_saved("--no-render")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", err)

    def test_a_screen_that_takes_over_a_removed_screens_file_keeps_its_png(self):
        self.edit(frame("1:1", "Step"), frame("2:1", "Step", 300), version="v1")
        self.run_cli(self.figma, "pull", "app")
        self.edit(frame("2:1", "Step", 300), version="v2")
        self.saved.write_text(json.dumps(self.figma.answer("/files/KEY/nodes?ids=0:1")))
        _, dry, _ = self.render_saved("--dry-run")
        self.assertIn("0 PNGs to render", dry)
        _, out, _ = self.render_saved()
        self.assertIn("rendered 0", out)
        self.assertEqual((self.figma.tier1, set(self.pngs())), ([], {"01-step.png"}))


class StalePngTest(PullCase):
    def setUp(self) -> None:
        super().setUp()
        self.run_cli(self.figma, "pull", "app")
        self.edit(frame("1:1", "Welcome", text="New copy"), frame("2:1", "Done", 300), version="v2")

    def test_a_changed_screen_skipped_by_no_render_is_rendered_later(self):
        self.run_cli(self.figma, "pull", "app", "--no-render", "--again")
        self.assertEqual(self.pngs()["01-welcome.png"], "rendered v1")
        _, dry, _ = self.render_saved("--dry-run")
        self.assertIn("1 PNGs to render", dry)
        _, out, _ = self.render_saved()
        self.assertIn("rendered 1", out)
        self.assertEqual(self.pngs(), {"01-welcome.png": "rendered v2", "02-done.png": "rendered v1"})
        _, out, _ = self.render_saved()
        self.assertIn("rendered 0", out)

    def test_a_replay_that_renders_nothing_keeps_the_screen_pending(self):
        self.run_cli(self.figma, "pull", "app", "--no-render", "--again")
        self.run_cli(self.figma, "pull", "app", "--force", "--nodes-json", str(self.saved), "--no-render")
        _, out, _ = self.render_saved()
        self.assertIn("rendered 1", out)

    def test_a_changed_screen_figma_could_not_render_is_tried_again(self):
        self.figma.images["1:1"] = None
        self.run_cli(self.figma, "pull", "app", "--again")
        self.assertEqual(self.pngs()["01-welcome.png"], "rendered v1")
        del self.figma.images["1:1"]
        self.render_saved()
        self.assertEqual(self.pngs()["01-welcome.png"], "rendered v2")


class RenderedCountTest(PullCase):
    def test_a_normal_pull_counts_the_pngs_it_wrote(self):
        _, out, _ = self.run_cli(self.figma, "pull", "app")
        self.assertIn("rendered 2/2", out)
        self.assertIn("added 2, changed 0, removed 0, rendered 2", out)

    def test_a_layer_figma_could_not_render_is_not_counted(self):
        self.figma.images["2:1"] = None
        _, out, _ = self.run_cli(self.figma, "pull", "app")
        self.assertIn("removed 0, rendered 1", out)
        self.assertEqual(set(self.pngs()), {"01-welcome.png"})

    def test_a_new_node_that_reuses_a_removed_nodes_file_is_rendered(self):
        self.run_cli(self.figma, "pull", "app")
        self.configure({**TARGET, "nodes": ["0:2"]})
        self.figma.pages["0:2"] = page("0:2", "Flows", frame("5:1", "Welcome"))
        _, out, _ = self.run_cli(self.figma, "pull", "app", "--force", "--again")
        self.assertIn("added 1, changed 0, removed 2, rendered 1", out)
        self.assertEqual(set(self.pngs()), {"01-welcome.png"})

    def test_a_no_render_pull_counts_zero(self):
        _, out, _ = self.run_cli(self.figma, "pull", "app", "--no-render")
        self.assertIn("added 2, changed 0, removed 0, rendered 0", out)
        self.assertEqual(len(json.loads((self.root / "app" / "state.json").read_text())["screens"]), 2)


if __name__ == "__main__":
    unittest.main()

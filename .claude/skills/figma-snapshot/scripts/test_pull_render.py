"""Unit tests for what a pull renders, and for `pull --nodes-json <saved> --render`.
Run: python3 -m unittest test_pull_render"""

import json
import os
import shutil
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
        replays = (["--render"], ["--render", "--dry-run"], ["--force"], ["--force", "--no-render"],
                   ["--force", "--dry-run"])
        for version, args in [("v1", a) for a in replays] + [("v2", []), ("v2", ["--no-render"])]:
            with self.subTest(version=version, args=args):
                self.figma.version = version
                code, _, _ = self.run_cli(self.figma, "pull", "other", "--nodes-json", str(self.saved), *args)
                self.assertIn("has no entry for 0:2", str(code))
                self.assertEqual(set(self.pngs("other")), {"01-profile.png"})

    def test_a_replay_of_the_same_version_does_not_restart_the_repeat_pull_guard(self):
        self.run_cli(self.figma, "pull", "app")
        state = self.root / "app" / "state.json"
        state.write_text(json.dumps(json.loads(state.read_text()) | {"pulled_at": "2026-01-01T00:00Z"}))
        self.render_saved()
        self.edit(frame("1:1", "Welcome", text="New copy"), version="v2")
        code, _, _ = self.run_cli(self.figma, "pull", "app")
        self.assertEqual(code, 0)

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
        self.figma.images["2:1"] = b"screen 2:1"
        self.run_cli(self.figma, "pull", "app")
        self.edit(frame("2:1", "Step", 300), version="v2")
        self.saved.write_text(json.dumps(self.figma.answer("/files/KEY/nodes?ids=0:1")))
        _, dry, _ = self.render_saved("--dry-run")
        self.assertIn("0 PNGs to render", dry)
        _, out, _ = self.render_saved()
        self.assertIn("rendered 0", out)
        self.assertEqual((self.figma.tier1, set(self.pngs())), ([], {"01-step.png"}))
        self.assertEqual(self.pngs(), {"01-step.png": "screen 2:1"})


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


class NoImageTest(PullCase):
    """Figma returns null for a layer it can't render, such as a hidden frame. Asking again costs a call."""

    def setUp(self) -> None:
        super().setUp()
        self.run_cli(self.figma, "pull", "app")
        self.figma.images["1:1"] = None
        self.edit(frame("1:1", "Welcome", text="New copy"), frame("2:1", "Done", 300), version="v2")
        self.pull()

    def pull(self, *extra: str) -> list[str]:
        """The /images calls one pull makes."""
        self.figma.tier1.clear()
        self.run_cli(self.figma, "pull", "app", "--again", "--over-budget", *extra)
        return [c for c in self.figma.tier1 if c.startswith("/images/")]

    def test_later_pulls_do_not_ask_for_the_same_design_again(self):
        self.assertEqual(self.pull("--force"), [])
        for version in ("v3", "v4"):
            self.figma.version = version
            self.assertEqual(self.pull(), [])
        self.assertEqual(self.figma.tier1, ["/files/KEY/nodes?ids=0:1"])

    def test_a_new_design_is_asked_for(self):
        del self.figma.images["1:1"]
        self.edit(frame("1:1", "Welcome", text="Newer copy"), frame("2:1", "Done", 300), version="v3")
        self.assertEqual(self.pull(), ["/images/KEY?ids=1:1&scale=2&format=png"])
        self.assertEqual(self.pngs()["01-welcome.png"], "rendered v3")

    def test_render_asks_for_it_even_after_other_pulls(self):
        self.figma.version = "v3"
        self.pull()
        self.render_saved()
        self.assertEqual(self.figma.tier1, ["/images/KEY?ids=1:1&scale=2&format=png"])


class InterruptedRenderTest(PullCase):
    """The /images call fails after the screens' files were already moved."""

    RETRIES = (["pull", "app"], ["pull", "app", "--nodes-json", "SAVED", "--render"])

    def interrupt(self, *frames: dict, on_call: int = 1) -> None:
        """Pull v2 with a 429 on the given /images call, then let the block it records expire."""
        self.edit(*frames, version="v2")
        self.figma.tier1.clear()
        self.figma.refuse_images_from_call = on_call
        code, _, _ = self.run_cli(self.figma, "pull", "app", "--again")
        self.assertIn("429 on a Tier 1 call", str(code))
        self.figma.refuse_images_from_call = None
        self.figma.tier1.clear()
        (self.root / "tier1-ledger.json").unlink()

    def retry(self, args: list[str]) -> str:
        saved = [str(self.saved) if a == "SAVED" else a for a in args]
        code, out, _ = self.run_cli(self.figma, *saved, *([] if "--render" in args else ["--again"]))
        self.assertEqual(code, 0)
        return out

    def images_ids(self) -> list[int]:
        """How many ids each /images call asked for."""
        return [len(c.split("ids=")[1].split("&")[0].split(",")) for c in self.figma.tier1 if c.startswith("/images/")]

    def start(self, *frames: dict) -> None:
        """A fresh v1 snapshot where each PNG names the screen it shows."""
        shutil.rmtree(self.root / "app", ignore_errors=True)
        self.figma.images = {f["id"]: f"screen {f['id']}".encode() for f in frames}
        self.edit(*frames, version="v1")
        self.run_cli(self.figma, "pull", "app")

    def test_each_png_still_shows_its_own_screen_after_the_retry(self):
        a, b, c = frame("1:1", "Step"), frame("2:1", "Step", 300), frame("3:1", "Step", 600)
        done, edited = frame("4:1", "Done", 900), frame("4:1", "Done", 900, "New copy")
        cases = {"one removed": ([a, b, c, done], [b, c, edited]),
                 "one inserted": ([b, c, done], [frame("1:1", "Step"), b, c, edited]),
                 "all edited and one removed": ([a, b, c], [frame("2:1", "Step", 300, "New"), frame("3:1", "Step", 600, "New")])}
        for name, (before, after) in cases.items():
            for args in self.RETRIES:
                with self.subTest(name, args=args):
                    self.start(*before)
                    self.figma.images |= {f["id"]: f"screen {f['id']}".encode() for f in after}
                    self.interrupt(*after)
                    self.retry(args)
                    self.assertEqual(self.pngs(), {f"{n:02}-{f['name'].lower()}.png": f"screen {f['id']}"
                                                   for n, f in enumerate(after, 1)})

    def test_the_retry_renders_only_what_the_failed_call_missed(self):
        frames = [frame(f"{n}:1", f"S{n}", n * 300) for n in range(1, 61)]
        for args in self.RETRIES:
            with self.subTest(args=args):
                shutil.rmtree(self.root / "app", ignore_errors=True)
                self.interrupt(*frames, on_call=2)
                self.assertEqual(len(self.pngs()), 50)
                out = self.retry(args)
                self.assertEqual(self.images_ids(), [10])
                self.assertIn("rendered 10", out)
                self.assertEqual(len(self.pngs()), 60)

    def test_until_the_retry_check_reports_a_change(self):
        self.start(frame("1:1", "Welcome"))
        self.interrupt(frame("1:1", "Welcome", text="New copy"))
        self.assertEqual(self.run_cli(self.figma, "check")[0], 10)
        self.retry(self.RETRIES[1])
        self.assertEqual(self.run_cli(self.figma, "check")[0], 0)

    def test_the_change_is_logged_once(self):
        self.start(frame("1:1", "Welcome"))
        self.interrupt(frame("1:1", "Welcome", text="New copy"))
        self.retry(self.RETRIES[0])
        self.assertEqual((self.root / "app" / "CHANGES.md").read_text().count("- Changed: "), 1)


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

    def test_a_changed_and_renamed_screen_leaves_no_old_png(self):
        self.run_cli(self.figma, "pull", "app")
        self.edit(frame("2:1", "Done", 300, "New copy"), version="v2")
        self.run_cli(self.figma, "pull", "app", "--again")
        self.assertEqual(self.pngs(), {"01-done.png": "rendered v2"})

    def test_a_no_render_pull_counts_zero(self):
        _, out, _ = self.run_cli(self.figma, "pull", "app", "--no-render")
        self.assertIn("added 2, changed 0, removed 0, rendered 0", out)
        self.assertEqual(len(json.loads((self.root / "app" / "state.json").read_text())["screens"]), 2)


if __name__ == "__main__":
    unittest.main()

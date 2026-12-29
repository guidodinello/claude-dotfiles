"""Unit tests for spawn_worker.py. Run: python3 -I test_spawn_worker.py."""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spawn_worker as sw  # ty: ignore[unresolved-import]
from fake_herdr import FakeHerdr  # ty: ignore[unresolved-import]


class Conflicts(unittest.TestCase):
    def check(self, **over: object) -> list[str]:
        kw: dict = {
            "slug": "fix-460",
            "labels": {"orchestrator", "rev12"},
            "worktree": Path("/nonexistent/repo-wt-fix-460"),
            "branch": "feat/fix-460",
            "local_branches": {"development", "main"},
            "remote_branches": {"development", "main"},
        }
        kw.update(over)
        return sw.conflicts(**kw)

    def test_clean_case_has_no_conflicts(self) -> None:
        self.assertEqual(self.check(), [])

    def test_bad_slugs_are_refused(self) -> None:
        for slug in ("Fix", "-x", "a/b", "a b", "", "x" * 41):
            with self.subTest(slug=slug):
                self.assertTrue(any("slug" in p for p in self.check(slug=slug)))

    def test_existing_label_is_refused(self) -> None:
        self.assertTrue(any("workspace" in p for p in self.check(labels={"fix-460"})))

    def test_existing_worktree_path_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(
                any("already exists" in p for p in self.check(worktree=Path(tmp)))
            )

    def test_existing_local_or_remote_branch_is_refused(self) -> None:
        self.assertTrue(
            any(
                "local branch" in p for p in self.check(local_branches={"feat/fix-460"})
            )
        )
        self.assertTrue(
            any("on origin" in p for p in self.check(remote_branches={"feat/fix-460"}))
        )

    def test_every_problem_is_reported_at_once(self) -> None:
        self.assertEqual(
            len(self.check(labels={"fix-460"}, local_branches={"feat/fix-460"})), 2
        )


class Paths(unittest.TestCase):
    def test_worktree_is_a_sibling_of_the_main_checkout(self) -> None:
        self.assertEqual(
            sw.worktree_path("/r/fitted", "fix-1"), Path("/r/fitted-wt-fix-1")
        )

    def test_worktree_root_puts_the_worktree_under_it(self) -> None:
        self.assertEqual(
            sw.worktree_path("/r/fitted", "fix-1", "/c/wts"), Path("/c/wts/fix-1")
        )

    def test_setup_prefers_the_worktrees_copy_then_the_main_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt, main = Path(tmp, "wt"), Path(tmp, "main")
            self.assertIsNone(sw.find_setup(wt, str(main)))
            (main / sw.SETUP_REL).parent.mkdir(parents=True)
            (main / sw.SETUP_REL).write_text("")
            self.assertEqual(sw.find_setup(wt, str(main)), main / sw.SETUP_REL)
            (wt / sw.SETUP_REL).parent.mkdir(parents=True)
            (wt / sw.SETUP_REL).write_text("")
            self.assertEqual(sw.find_setup(wt, str(main)), wt / sw.SETUP_REL)

    def test_teardown_command_names_worktree_and_label(self) -> None:
        cmd = sw.teardown_command(Path("/r/fitted-wt-fix-1"), "fix-1", with_label=True)
        self.assertIn("teardown.py /r/fitted-wt-fix-1 --label fix-1", cmd)
        self.assertIn(" -I ", cmd)

    def test_teardown_command_omits_label_before_the_workspace_exists(self) -> None:
        cmd = sw.teardown_command(Path("/r/fitted-wt-fix-1"), "fix-1", with_label=False)
        self.assertTrue(cmd.endswith("teardown.py /r/fitted-wt-fix-1"))
        self.assertNotIn("--label", cmd)

    def test_watch_command_follows_the_worker_with_babysit_prs_watch(self) -> None:
        cmd = sw.watch_command("fix-1")
        self.assertIn("babysit-prs/scripts/watch.py --agent fix-1 --exit-on-first-event", cmd)
        self.assertIn(" -I ", cmd)

    def test_watch_script_exists_next_to_this_skill(self) -> None:
        self.assertTrue(sw.WATCH.is_file(), sw.WATCH)

    def test_review_command_runs_babysit_prs_reviewer_on_the_workers_account(self) -> None:
        cmd = sw.review_command("/r/fitted", "/h/.claude-work")
        self.assertIn("babysit-prs/scripts/spawn_reviewer.py <PR> ", cmd)
        self.assertTrue(cmd.endswith("--repo-dir /r/fitted --config-dir /h/.claude-work"), cmd)
        self.assertIn(" -I ", cmd)

    def test_reviewer_script_exists_next_to_this_skill(self) -> None:
        self.assertTrue(sw.REVIEWER.is_file(), sw.REVIEWER)


class Refusals(unittest.TestCase):
    def test_outside_herdr_is_refused_before_anything_runs(self) -> None:
        with (
            mock.patch.dict(os.environ, {"HERDR_ENV": ""}),
            mock.patch.object(sw, "run") as run,
        ):
            self.assertEqual(
                sw.main(["fix-1", "--brief", "/nonexistent"]), sw.EXIT_REFUSED
            )
            run.assert_not_called()

    def test_empty_brief_is_refused_before_anything_runs(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".md") as brief:
            brief.write("  \n")
            brief.flush()
            with (
                mock.patch.dict(os.environ, {"HERDR_ENV": "1"}),
                mock.patch.object(sw.shutil, "which", return_value="/bin/x"),
                mock.patch.object(sw, "run") as run,
            ):
                self.assertEqual(
                    sw.main(["fix-1", "--brief", brief.name]), sw.EXIT_REFUSED
                )
                run.assert_not_called()


class Gotchas(unittest.TestCase):
    def write(self, root: Path, text: str) -> Path:
        path = root / sw.GOTCHAS_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_the_main_checkout_copy_wins_over_the_worktree_copy(self) -> None:
        with tempfile.TemporaryDirectory() as main, tempfile.TemporaryDirectory() as wt:
            self.write(Path(wt), "committed")
            mine = self.write(Path(main), "with an uncommitted lesson")
            self.assertEqual(mine, sw.find_gotchas(Path(wt), main))

    def test_no_gotchas_file_leaves_the_brief_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as main, tempfile.TemporaryDirectory() as wt:
            self.assertIsNone(sw.find_gotchas(Path(wt), main))
        self.assertEqual("do X", sw.with_gotchas("do X", None))

    def test_gotchas_are_appended_under_a_heading(self) -> None:
        with tempfile.TemporaryDirectory() as main:
            path = self.write(Path(main), "- yt-dlp needs --js-runtimes node\n")
            brief = sw.with_gotchas("do X", path)
        self.assertTrue(brief.startswith("do X\n\n## Project gotchas (from "))
        self.assertTrue(brief.endswith("- yt-dlp needs --js-runtimes node"))


class SpawnTest(unittest.TestCase):
    """The whole command: a real git repo with an origin, and a fake herdr."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        env = {
            "HERDR_ENV": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            **{f"GIT_{who}_{what}": "t" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
        }
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.repo, self.worktree = root / "repo", root / "repo-wt-fix-1"
        origin = root / "origin.git"
        self.git("init", "-q", "--bare", "-b", "main", str(origin))
        self.git("init", "-q", "-b", "main", str(self.repo))
        self.git("-C", str(self.repo), "commit", "-q", "--allow-empty", "-m", "first")
        self.git("-C", str(self.repo), "remote", "add", "origin", str(origin))
        self.git("-C", str(self.repo), "push", "-q", "origin", "main")
        self.brief = root / "brief.md"
        self.brief.write_text("fix `it` for $5\n")

    @staticmethod
    def git(*args: str) -> None:
        subprocess.run(["git", *args], check=True, capture_output=True)

    def spawn(self, *extra: str) -> tuple[int, str]:
        out = io.StringIO()
        argv = ["fix-1", "--brief", str(self.brief), "--repo-dir", str(self.repo),
                "--base", "origin/main", "--config-dir", "/h/.claude-work", *extra]  # fmt: skip
        with contextlib.redirect_stdout(out), mock.patch.object(sw.herdr.time, "sleep"):
            return sw.main(argv), out.getvalue()

    def test_starts_the_worker_through_the_start_race_and_briefs_it(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_pane_busy"]}) as fake:
            code, out = self.spawn("--permission-mode", "plan")
            self.assertEqual(0, code, out)
            (create,) = fake.named("workspace create")
            self.assertEqual(str(self.worktree), create[create.index("--cwd") + 1])
            self.assertIn("CLAUDE_CONFIG_DIR=/h/.claude-work", create)
            starts = fake.named("agent start")
            self.assertEqual(2, len(starts))
            self.assertEqual(
                ["--model", "opus", "--permission-mode", "plan"], starts[1][starts[1].index("--") + 1 :]
            )
            self.assertEqual([["agent", "prompt", "fix-1", "fix `it` for $5"]], fake.named("agent prompt"))
        self.assertTrue(self.worktree.is_dir())
        self.assertIn("worker_plan.py show fix-1", out)

    def test_a_blocked_startup_is_explained_and_everything_is_kept(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_not_ready"]}) as fake:
            code, out = self.spawn()
            self.assertEqual(1, code)
            self.assertEqual([], fake.named("agent prompt"))
            self.assertEqual(["fix-1"], fake.open_labels)
        self.assertIn("folder-trust dialog", out)
        self.assertIn("herdr agent prompt fix-1", out)
        self.assertRegex(out, r"tear down with: .*teardown\.py .*repo-wt-fix-1 --label fix-1")

    def test_no_label_in_the_teardown_command_when_the_workspace_was_never_created(self) -> None:
        with FakeHerdr(errors={"workspace create": ["boom"]}):
            code, out = self.spawn()
        self.assertEqual(1, code)
        self.assertIn("tear down with:", out)
        self.assertNotIn("--label", out)

    def test_a_label_already_in_herdr_is_refused_before_anything_is_created(self) -> None:
        with FakeHerdr(workspaces=[{"workspace_id": "w1", "label": "fix-1"}]) as fake:
            self.assertEqual(sw.EXIT_REFUSED, self.spawn()[0])
            self.assertEqual([], fake.writes)
        self.assertFalse(self.worktree.exists())


if __name__ == "__main__":
    unittest.main()

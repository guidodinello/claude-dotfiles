"""Unit tests for spawn_reviewer.py. Run: python3 -m unittest test_spawn_reviewer (from this directory)."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spawn_reviewer as sr  # ty: ignore[unresolved-import]
from fake_herdr import FakeHerdr  # ty: ignore[unresolved-import]  # spawn_reviewer put its folder on sys.path


def ws(*labels: str) -> list[dict[str, Any]]:
    return [{"label": label, "workspace_id": f"w{i}"} for i, label in enumerate(labels)]


def review(rid: int, body: str) -> dict[str, Any]:
    return {"id": rid, "body": body}


class CapacityTests(unittest.TestCase):
    def test_only_rev_workspaces_count(self) -> None:
        self.assertEqual(sr.count_reviewer_workspaces(ws("fitted", "rev1", "rev22", "review", "rev")), 2)

    def test_refuses_the_fourth_reviewer(self) -> None:
        with self.assertRaises(sr.SpawnError) as ctx:
            sr.check_capacity(ws("rev1", "rev2", "rev3"), 4, 3)
        self.assertEqual(ctx.exception.code, sr.EXIT_REFUSED)

    def test_allows_the_third_reviewer(self) -> None:
        sr.check_capacity(ws("rev1", "rev2", "other"), 3, 3)

    def test_refuses_a_duplicate_for_the_same_pr(self) -> None:
        with self.assertRaises(sr.SpawnError) as ctx:
            sr.check_capacity(ws("rev7"), 7, 3)
        self.assertEqual(ctx.exception.code, sr.EXIT_REFUSED)


class BriefTests(unittest.TestCase):
    def test_substitutes_pr_repo_and_context(self) -> None:
        text = sr.render_brief(1178, "o/r", "Docs only.")
        self.assertIn("Run /code-review on PR 1178 (o/r).", text)
        self.assertIn("do not poll them with sleep. Docs only. Post the review", text)

    def test_default_brief_overrides_the_not_needed_skip_but_keeps_closed_draft_stop(self) -> None:
        text = sr.render_brief(5, "o/r", "")
        self.assertIn("Follow the skill exactly, except for one override", text)
        self.assertIn("run all of steps 1-8", text)
        self.assertIn("closed or a draft, stop as the skill says", text)
        self.assertIn("do not stop because it calls the PR docs-only, trivial or not needing review", text)

    def test_no_context_leaves_no_double_space(self) -> None:
        text = sr.render_brief(5, "o/r", "")
        self.assertIn("sleep. Post the review", text)
        self.assertNotIn("  ", text)


class FindNewReviewTests(unittest.TestCase):
    def test_ignores_baseline_and_foreign_reviews(self) -> None:
        reviews = [
            review(1, "### Code review\n\nold"),
            review(2, "looks good to me"),
            review(3, "### Code review\n\nnew"),
        ]
        found = sr.find_new_review(reviews, {1})
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], 3)  # ty: ignore[not-subscriptable]

    def test_none_when_nothing_new(self) -> None:
        self.assertIsNone(sr.find_new_review([review(1, "### Code review")], {1}))

    def test_takes_the_newest_of_several(self) -> None:
        reviews = [review(4, "### Code review a"), review(9, "### Code review b")]
        self.assertEqual(sr.find_new_review(reviews, set())["id"], 9)  # ty: ignore[not-subscriptable]

    def test_null_body_is_skipped(self) -> None:
        self.assertIsNone(sr.find_new_review([{"id": 1, "body": None}], set()))


class VerdictTests(unittest.TestCase):
    def test_clean_needs_marker_and_no_inline_comments(self) -> None:
        body = "### Code review\n\nNo issues found. Checked for bugs."
        self.assertTrue(sr.is_clean(review(1, body), 0))
        self.assertFalse(sr.is_clean(review(1, body), 1))

    def test_findings_are_not_clean(self) -> None:
        self.assertFalse(sr.is_clean(review(1, "### Code review\n\nFound 1 blocking issue(s)."), 0))

    def test_label_args_clean(self) -> None:
        args = sr.label_edit_args(True, {"pending-review"})
        self.assertEqual(
            args,
            ["--remove-label", "pending-review", "--add-label", "reviewed", "--add-label", "ready-to-merge"],
        )

    def test_label_args_with_findings_remove_ready_to_merge(self) -> None:
        args = sr.label_edit_args(False, {"pending-review", "ready-to-merge"})
        removed = [args[i + 1] for i, a in enumerate(args) if a == "--remove-label"]
        added = [args[i + 1] for i, a in enumerate(args) if a == "--add-label"]
        self.assertEqual(sorted(removed), ["pending-review", "ready-to-merge"])
        self.assertEqual(added, ["reviewed"])

    def test_label_args_never_remove_a_label_the_pr_lacks(self) -> None:
        # claude-dotfiles has no pending-review label; gh pr edit --remove-label fails on it
        for clean in (True, False):
            args = sr.label_edit_args(clean, set())
            self.assertNotIn("--remove-label", args)
            self.assertIn("reviewed", args)

    def test_label_args_remove_only_the_present_one(self) -> None:
        args = sr.label_edit_args(False, {"ready-to-merge"})
        self.assertEqual(args, ["--remove-label", "ready-to-merge", "--add-label", "reviewed"])


class DecideCleanTests(unittest.TestCase):
    CLEAN = review(1, "### Code review\n\nNo issues found.")

    def test_clean_when_head_unchanged(self) -> None:
        self.assertTrue(sr.decide_clean(self.CLEAN, 0, "abc", "abc"))

    def test_head_moved_fails_closed(self) -> None:
        self.assertFalse(sr.decide_clean(self.CLEAN, 0, "abc", "def"))

    def test_unknown_reviewed_sha_fails_closed(self) -> None:
        self.assertFalse(sr.decide_clean(self.CLEAN, 0, "", ""))

    def test_findings_stay_unclean_even_if_head_matches(self) -> None:
        self.assertFalse(sr.decide_clean(self.CLEAN, 2, "abc", "abc"))


class RetryTests(unittest.TestCase):
    def test_retries_then_succeeds(self) -> None:
        calls: list[int] = []

        def flaky() -> str:
            calls.append(1)
            if len(calls) < 3:
                raise sr.SpawnError("transient")
            return "ok"

        self.assertEqual(sr.with_retry(flaky, attempts=3, delay=0, sleep=lambda _: None), "ok")

    def test_gives_up_after_the_last_attempt(self) -> None:
        def always() -> None:
            raise sr.SpawnError("down")

        with self.assertRaises(sr.SpawnError):
            sr.with_retry(always, attempts=2, delay=0, sleep=lambda _: None)

    def test_does_not_retry_a_refusal(self) -> None:
        calls: list[int] = []

        def refuse() -> None:
            calls.append(1)
            raise sr.SpawnError("no", sr.EXIT_REFUSED)

        with self.assertRaises(sr.SpawnError):
            sr.with_retry(refuse, attempts=3, delay=0, sleep=lambda _: None)
        self.assertEqual(len(calls), 1)


class SpawnTests(unittest.TestCase):
    """The whole command against a fake herdr. git and gh are stubbed: `run` only records."""

    PR = {"state": "OPEN", "isDraft": False, "headRefName": "b", "headRefOid": "abc", "labels": []}

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        self.repo.mkdir()
        self.ran: list[list[str]] = []

    def run_stub(self, cmd: list[str], cwd: str | None = None, check: bool = True) -> str:
        self.ran.append(cmd)
        return "abc\n" if cmd[:2] == ["git", "rev-parse"] else ""

    def spawn(self) -> tuple[int, str]:
        clean = review(1, f"{sr.REVIEW_HEADER}\n\n{sr.CLEAN_MARKER}.")
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"HERDR_ENV": "1"}),
            mock.patch.object(sr.shutil, "which", return_value="/bin/x"),
            mock.patch.object(sr, "run", self.run_stub),
            mock.patch.object(sr, "fetch_pr", return_value=self.PR),
            mock.patch.object(sr, "fetch_reviews", side_effect=[[], [clean]]),
            mock.patch.object(sr, "inline_comment_count", return_value=0),
            mock.patch.object(sr.herdr.time, "sleep"),
            contextlib.redirect_stdout(out),
        ):
            code = sr.main(["7", "-R", "o/r", "--repo-dir", str(self.repo), "--config-dir", "/h/.claude-work"])
        return code, out.getvalue()

    def removed_worktree(self) -> bool:
        return any(cmd[:3] == ["git", "worktree", "remove"] for cmd in self.ran)

    def test_reviews_through_the_start_race_then_labels_and_cleans_up(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_pane_busy", "agent_name_not_found"]}) as fake:
            code, out = self.spawn()
            self.assertEqual(0, code, out)
            self.assertIn("CLAUDE_CONFIG_DIR=/h/.claude-work", fake.named("workspace create")[0])
            starts = fake.named("agent start")
            self.assertEqual(3, len(starts))
            self.assertEqual(
                ["--model", "sonnet", "--effort", "high", "--permission-mode", "auto"],
                starts[-1][starts[-1].index("--") + 1 :],
            )
            self.assertIn("Run /code-review on PR 7 (o/r).", fake.named("agent prompt")[0][3])
            self.assertEqual([], fake.open_labels)
        self.assertTrue(self.removed_worktree())
        self.assertIn("ready-to-merge", next(cmd for cmd in self.ran if cmd[:3] == ["gh", "pr", "edit"]))

    def test_a_blocked_startup_is_explained_and_everything_is_kept(self) -> None:
        with FakeHerdr(errors={"agent start": ["agent_not_ready"]}) as fake:
            code, out = self.spawn()
            self.assertEqual(1, code)
            self.assertEqual(["rev7"], fake.open_labels)
        self.assertIn("folder-trust dialog", out)
        self.assertFalse(self.removed_worktree())

    def test_a_close_that_does_nothing_is_reported_and_keeps_the_worktree(self) -> None:
        with FakeHerdr(close_is_noop=True):
            code, out = self.spawn()
        self.assertEqual(0, code)  # the review is posted and labelled
        self.assertIn("WARNING rev7 was not closed", out)
        self.assertNotIn("cleaned up", out)
        self.assertFalse(self.removed_worktree())

    def test_a_reviewer_still_busy_after_its_review_does_not_stop_the_labels(self) -> None:
        with FakeHerdr(errors={"agent wait": [None, "timeout"]}):
            code, out = self.spawn()
        self.assertEqual(0, code)
        self.assertIn("labels set", out)

    def test_a_herdr_failure_exits_1(self) -> None:
        with FakeHerdr(errors={"workspace list": ["server_unavailable"]}):
            code, out = self.spawn()
        self.assertEqual(1, code)
        self.assertIn("FATAL herdr workspace list failed", out)


class CodeReviewContractTests(unittest.TestCase):
    def test_marker_strings_match_the_code_review_skill(self) -> None:
        skill = Path(__file__).resolve().parents[2] / "code-review" / "SKILL.md"
        if not skill.exists():
            self.skipTest("code-review skill not next to babysit-prs")
        text = skill.read_text(encoding="utf-8")
        self.assertIn(sr.REVIEW_HEADER, text)
        self.assertIn(sr.CLEAN_MARKER, text)


if __name__ == "__main__":
    unittest.main()

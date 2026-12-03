"""Unit tests for repo_facts.py. Run: python3 -I test_repo_facts.py."""
from __future__ import annotations

import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import repo_facts as rf  # ty: ignore[unresolved-import]

REPO = {
    "full_name": "acme/app",
    "archived": False,
    "default_branch": "develop",
    "allow_merge_commit": True,
    "allow_squash_merge": True,
    "allow_rebase_merge": False,
}


class SummarizeTest(unittest.TestCase):
    def test_rule_narrows_the_repo_merge_methods(self) -> None:
        rules = [
            {
                "type": "pull_request",
                "parameters": {
                    "allowed_merge_methods": ["squash"],
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": False,
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": "CI"}]},
            },
        ]
        lines = rf.summarize(REPO, "develop", rules, [{"name": "ci.yml"}])
        self.assertIn("  merge methods: squash", lines)
        self.assertIn("  approvals required: 1", lines)
        self.assertIn("  push dismisses approvals: False", lines)
        self.assertIn("  required checks: CI", lines)
        self.assertIn("  workflows: ci.yml", lines)

    def test_no_rules_keeps_repo_methods_and_says_so(self) -> None:
        lines = rf.summarize(REPO, "develop", [], None)
        self.assertIn("  pull request rule: none", lines)
        self.assertIn("  merge methods: merge, squash", lines)
        self.assertIn("  workflows: none", lines)

    def test_archived_repo_is_flagged(self) -> None:
        lines = rf.summarize({**REPO, "archived": True}, "develop", None, None)
        self.assertEqual(lines[0], "acme/app  (ARCHIVED)")
        self.assertIn("  branch rules: not readable", lines)


if __name__ == "__main__":
    unittest.main()

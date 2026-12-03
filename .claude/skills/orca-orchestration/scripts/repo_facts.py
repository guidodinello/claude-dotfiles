#!/usr/bin/env python3
"""Print the GitHub facts a project profile records, read live, to compare with the profile.

usage: repo_facts.py <owner/repo[@branch]> ...

One block per repo: archived or not, default branch, and for the branch (the default one
unless `@branch` is given) the merge methods a PR may use, the approvals required, whether
a push dismisses approvals, the required status checks, and the workflow files. Read-only:
it only calls `gh api` with GET. Exit 1 when a repo cannot be read.
"""
from __future__ import annotations

import json
import subprocess
import sys

REPO_METHODS = {
    "merge": "allow_merge_commit",
    "squash": "allow_squash_merge",
    "rebase": "allow_rebase_merge",
}


def gh(path: str):
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    return json.loads(out.stdout) if out.returncode == 0 else None


def summarize(repo: dict, branch: str, rules: list | None, workflows: list | None) -> list[str]:
    methods = [m for m, key in REPO_METHODS.items() if repo.get(key)]
    lines = [
        f"{repo['full_name']}  ({'ARCHIVED' if repo.get('archived') else 'active'})",
        f"  default branch: {repo['default_branch']}; checked branch: {branch}",
    ]
    if rules is None:
        lines.append("  branch rules: not readable")
    pr = next((r.get("parameters", {}) for r in rules or [] if r["type"] == "pull_request"), None)
    if pr is not None:
        methods = [m for m in methods if m in pr.get("allowed_merge_methods", methods)]
        lines.append(f"  approvals required: {pr.get('required_approving_review_count')}")
        lines.append(f"  push dismisses approvals: {pr.get('dismiss_stale_reviews_on_push')}")
    elif rules is not None:
        lines.append("  pull request rule: none")
    checks = [
        c["context"]
        for r in rules or []
        if r["type"] == "required_status_checks"
        for c in r.get("parameters", {}).get("required_status_checks", [])
    ]
    lines.append(f"  merge methods: {', '.join(methods) or 'none'}")
    lines.append(f"  required checks: {', '.join(checks) or 'none'}")
    names = sorted(w["name"] for w in workflows or [])
    lines.append(f"  workflows: {', '.join(names) or 'none'}")
    return lines


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    failed = False
    for arg in argv:
        name, _, branch = arg.partition("@")
        repo = gh(f"repos/{name}")
        if repo is None:
            print(f"{name}: cannot read (missing, renamed, or no access)")
            failed = True
            continue
        branch = branch or repo["default_branch"]
        rules = gh(f"repos/{name}/rules/branches/{branch}")
        workflows = gh(f"repos/{name}/contents/.github/workflows?ref={branch}")
        print("\n".join(summarize(repo, branch, rules, workflows)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

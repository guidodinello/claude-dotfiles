#!/usr/bin/env python3
# /// script
# dependencies = ["pyyaml==6.0.4"]
# ///
"""Fail when a .claude/skills/*/SKILL.md has frontmatter Claude Code cannot load.

An unquoted description containing `: ` ends the YAML scalar and the whole block
fails to parse, so Claude Code silently drops the skill (#28). Run from the repo
root; CI (lint-skills.yml) and the pre-push hook (.githooks/pre-push) both call it.
Needs pyyaml: `pip install pyyaml`, or `uv run --script` reads the header above.
"""

import glob
import sys

import yaml


def main() -> int:
    failed = []
    files = sorted(glob.glob(".claude/skills/*/SKILL.md"))
    if not files:
        print("No SKILL.md files found -- has the layout changed?")
        return 1

    for path in files:
        text = open(path, encoding="utf-8").read()
        if not text.startswith("---"):
            failed.append((path, "no frontmatter block"))
            continue
        block = text.split("---")[1]
        try:
            data = yaml.safe_load(block)
        except yaml.YAMLError as exc:
            failed.append((path, str(exc).splitlines()[0]))
            continue
        for key in ("name", "description"):
            if not (isinstance(data, dict) and data.get(key)):
                failed.append((path, f"missing or empty `{key}`"))

    for path, why in failed:
        print(f"{path}: {why}")
    print(f"\nchecked {len(files)} skills, {len(failed)} problem(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

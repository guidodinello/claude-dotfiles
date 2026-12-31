"""The shared principles rule must load for the same code files as the language rules.
Run: python3 -m unittest discover -s tests"""

import re
import unittest
from pathlib import Path

RULES = Path(__file__).resolve().parent.parent / ".claude" / "rules"
SHARED = "code-principles.md"
LANGUAGE_RULES = ("javascript.md", "php.md", "python.md", "rust.md", "shell.md")
# `**/*.ts` is a code glob; `**/package.json` or `**/tsconfig*.json` is a manifest.
BY_EXTENSION = re.compile(r"\*\*/\*\.(\w+)")
NOT_CODE = {"md", "json", "toml", "yaml", "yml", "lock"}


def globs(rule: str) -> set[str]:
    """The `paths:` entries of a rule's frontmatter (no PyYAML in the test job)."""
    frontmatter = (RULES / rule).read_text().split("---\n")[1]
    return set(re.findall(r'^  - "(.+)"$', frontmatter, re.MULTILINE))


class CodePrinciplesGlobsCase(unittest.TestCase):
    def test_loads_for_the_code_files_of_every_language_rule(self):
        expected = {
            glob
            for rule in LANGUAGE_RULES
            for glob in globs(rule)
            if BY_EXTENSION.fullmatch(glob)
        }
        self.assertEqual(globs(SHARED), expected)

    def test_loads_for_no_document_manifest_or_lockfile(self):
        for glob in globs(SHARED):
            with self.subTest(glob=glob):
                match = BY_EXTENSION.fullmatch(glob)
                self.assertIsNotNone(match)
                self.assertNotIn(match.group(1), NOT_CODE)


if __name__ == "__main__":
    unittest.main()

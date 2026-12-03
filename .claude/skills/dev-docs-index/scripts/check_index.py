#!/usr/bin/env python3
"""Check that a my-dev-things/ tree is reachable through its README.md indexes.

usage: check_index.py [ROOT ...]

ROOT defaults to ./my-dev-things. Run with `python3 -I`. Prints one finding per line,
`<path>: <problem>`, and exits 1 when there are findings, 0 when the tree is clean, 2 when
a ROOT is not a directory.

ROOT always needs a README.md. Below it, a folder needs one when it holds a markdown doc
or a subfolder that needs one. Folders of code, generated HTML or data only (a harness,
screenshots, JSON, logs) do not: the skill's rule 5. Once a folder has a README.md, it is
an index and must be complete, and its parent must name it. For every folder that has
one, the checks are:
  - every subfolder that needs a README, or has one, is named in it
  - every navigational file (NAV_SUFFIXES) directly inside is named in it, by name or by a
    backticked glob that ends in one of those suffixes, such as `*-daily.md`
  - every relative markdown link in it resolves (percent-escapes decoded; links inside
    code spans and fenced blocks are examples, not links, and are skipped)
  - no single table lists more than MAX_FLAT_SUBFOLDERS subfolders, unless the table has
    a State or Status column (a list that long needs grouping, or a state to scan by)

An empty folder is always a finding, with or without a README: nothing can index it.

A `.index-ignore` file in any folder lists glob patterns, one per line (`#` comments),
matched against paths relative to that folder. A match is skipped by every check, and a
matched folder is skipped with everything below it. A pattern without a slash also
matches a bare name at any depth below, so `task-*.md` covers every run folder.
"""

from __future__ import annotations

import fnmatch
import re
import sys
from pathlib import Path
from urllib.parse import unquote

NAV_SUFFIXES = {".md", ".sh", ".py", ".mjs", ".html"}
ALWAYS_SKIPPED = {"node_modules", "__pycache__", ".git", ".venv"}
IGNORE_FILE = ".index-ignore"
MAX_FLAT_SUBFOLDERS = 15
STATE_COLUMNS = {"state", "status"}
CODE = re.compile(r"^(```|~~~).*?^\1[^\n]*$|`[^`\n]*`", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
BACKTICKED = re.compile(r"`([^`\s]+)`")
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


class Ignores:
    def __init__(self) -> None:
        self._rules: list[tuple[Path, str]] = []

    def load(self, folder: Path) -> None:
        f = folder / IGNORE_FILE
        if not f.is_file():
            return
        for line in f.read_text(errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                self._rules.append((folder, line.rstrip("/")))

    def match(self, path: Path) -> bool:
        for base, pattern in self._rules:
            try:
                rel = path.relative_to(base).as_posix()
            except ValueError:
                continue
            if fnmatch.fnmatch(rel, pattern):
                return True
            if "/" not in pattern and fnmatch.fnmatch(path.name, pattern):
                return True
        return False


def is_nav(path: Path) -> bool:
    return path.suffix in NAV_SUFFIXES and path.name not in {"README.md", IGNORE_FILE}


def is_file_glob(token: str) -> bool:
    """A backticked token like `*-daily.md`: has a wildcard and ends in a navigational suffix,
    so `*`, `aw-*` or a URL with a query string never count as listing files."""
    return any(c in token for c in "*?[") and Path(token).suffix in NAV_SUFFIXES


def mentioned(name: str, text: str, globs: list[str]) -> bool:
    return name in text or any(fnmatch.fnmatch(name, g) for g in globs)


def tables(text: str) -> list[list[str]]:
    """The markdown tables in text, each as its lines; the first line is the header."""
    found: list[list[str]] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            current.append(line)
        elif current:
            found.append(current)
            current = []
    if current:
        found.append(current)
    return found


def has_state_column(header: str) -> bool:
    return any(cell.strip(" *`").lower() in STATE_COLUMNS for cell in header.split("|"))


def widest_flat_table(text: str, subfolders: list[str]) -> int:
    """The most subfolders any one table without a State/Status column lists."""
    widest = 0
    for table in tables(text):
        if has_state_column(table[0]):
            continue
        rows = sum(1 for row in table[1:] if any(f"{name}/" in row for name in subfolders))
        widest = max(widest, rows)
    return widest


def check_tree(root: Path) -> list[str]:
    findings: list[str] = []
    ignores = Ignores()

    def walk(folder: Path) -> bool:
        """Check folder; return True when its parent must name it: it has a README, or
        needs one."""
        ignores.load(folder)
        entries = sorted(folder.iterdir())
        if not entries and folder != root:
            findings.append(f"{folder}: empty folder")
        subdirs = [
            p for p in entries
            if p.is_dir() and not p.is_symlink() and p.name not in ALWAYS_SKIPPED
            and not ignores.match(p)
        ]
        nav_files = [p for p in entries if p.is_file() and is_nav(p) and not ignores.match(p)]
        needing = [d for d in subdirs if walk(d)]
        has_docs = any(f.suffix == ".md" for f in nav_files)
        needs_readme = has_docs or bool(needing) or folder == root
        readme = folder / "README.md"
        if not readme.is_file():
            if needs_readme:
                findings.append(f"{folder}: no README.md")
            return needs_readme

        text = readme.read_text(errors="replace")
        globs = [g for g in BACKTICKED.findall(text) if is_file_glob(g)]
        for d in needing:
            if not mentioned(d.name, text, globs):
                findings.append(f"{readme}: does not name subfolder {d.name}/")
        for f in nav_files:
            if not mentioned(f.name, text, globs):
                findings.append(f"{readme}: does not name {f.name}")
        flat = widest_flat_table(text, [d.name for d in needing])
        if flat > MAX_FLAT_SUBFOLDERS:
            findings.append(
                f"{readme}: one table lists {flat} subfolders with no State or Status "
                f"column (max {MAX_FLAT_SUBFOLDERS}): group them or add the column"
            )
        for target in LINK.findall(CODE.sub("", text)):
            if SCHEME.match(target):
                continue
            if not (folder / unquote(target)).exists():
                findings.append(f"{readme}: broken link {target}")
        return True

    walk(root)
    return findings


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv] or [Path("my-dev-things")]
    findings: list[str] = []
    for root in roots:
        if not root.is_dir():
            print(f"{root}: not a directory", file=sys.stderr)
            return 2
        findings += check_tree(root)
    for line in findings:
        print(line)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

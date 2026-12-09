#!/usr/bin/env python3
"""Stage for dup_eval.py: the copy-paste detector jscpd, filtered to the code a PR added.

    jscpd_stage.py [--min-tokens N] [--min-lines N] [--ignore GLOB]... [--no-default-ignores]
                   [--jscpd CMD...]

Reads the case JSON on stdin, runs jscpd over the current directory (the harness puts the PR
head checkout there), keeps the clone pairs where at least one side overlaps a line the PR
added, and prints {"findings": [...], "metrics": {...}}. Anything that stops the detector from
having really looked (command missing, non-zero exit, no or malformed report, a diff that does
not parse, no file scanned) is an error (exit 1, reason on stderr), never zero findings.

`--jscpd` takes the rest of the command line, so it comes last: `--jscpd npx --yes jscpd@5.4.3`.
"""

import argparse
import itertools
import json
import logging
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

JSCPD_VERSION = "5.4.3"
DEFAULT_JSCPD = ["npx", "--yes", f"jscpd@{JSCPD_VERSION}"]
REPORT_NAME = "jscpd-report.json"
# The checkout is scanned through this symlink inside the temp dir, as a path relative to the
# working directory. jscpd matches --ignore globs against the whole path of a file, ancestors
# included, when the target is absolute: a checkout under any directory named `build`, `out`,
# `dist`, ... (a TMPDIR such as /x/build/tmp) would be ignored whole. With a relative target
# the globs only see the path below the scan root (checked with jscpd 5.4.3, both ways).
SCAN_ROOT_LINK = "src"
# A clone group with more sides than this is not expanded to every pair (the pairs grow with the
# square of the sides); jscpd's own pairs are kept for it and it is counted in a metric.
MAX_GROUP_SIDES = 50

# Dependency folders, build output, lock files and minified or generated files: clones in
# them are noise, and they dominate the report on a real repository.
DEFAULT_IGNORES = [
    "**/node_modules/**", "**/vendor/**", "**/dist/**", "**/build/**", "**/out/**",
    "**/target/**", "**/coverage/**", "**/.venv/**", "**/venv/**", "**/__pycache__/**",
    "**/*.min.js", "**/*.min.css", "**/*.map", "**/*.lock", "**/package-lock.json",
    "**/pnpm-lock.yaml", "**/yarn.lock", "**/poetry.lock", "**/uv.lock", "**/composer.lock",
    "**/Cargo.lock", "**/go.sum",
]

# Statuses whose new path must appear in the diff (a deleted file has no new path).
DIFF_STATUSES = "ACMR"
QUOTED_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MIRRORED_SUFFIX = " (both sides new, mirrored)"
ERROR_TEXT_LIMIT = 500

Range = tuple[int, int]  # (start, end), 1-based, inclusive
Side = tuple[str, int, int]  # (path relative to the checkout, start, end)
Pair = tuple[Side, Side, int, int, str]  # side A, side B, tokens, lines, format


class StageError(Exception):
    """The detector run failed or its output cannot be trusted; the message goes to stderr."""


# ------------------------------------------------------------------ unified diff parser


def unquote_git_path(text: str) -> str:
    """Decode a git C-quoted path (`"b/\\303\\251.py"`); an unquoted path is returned as is."""
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    escapes = {"a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, '"': 34, "\\": 92}
    body, out, i = text[1:-1], bytearray(), 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 >= len(body):
            out += ch.encode()
            i += 1
        elif body[i + 1] in escapes:
            out.append(escapes[body[i + 1]])
            i += 2
        elif body[i + 1 : i + 4].isdigit():
            out.append(int(body[i + 1 : i + 4], 8))
            i += 4
        else:
            raise StageError(f"cannot decode the quoted path {text}")
    return out.decode("utf-8", "replace")


def merge_ranges(lines: list[int]) -> list[Range]:
    """Consecutive line numbers (ascending) as inclusive ranges."""
    ranges: list[Range] = []
    for n in lines:
        if ranges and ranges[-1][1] == n - 1:
            ranges[-1] = (ranges[-1][0], n)
        else:
            ranges.append((n, n))
    return ranges


def read_hunk(diff_lines: list[str], i: int) -> tuple[list[int], int]:
    """Parse the hunk whose `@@` header is at `i`; returns (added new-file line numbers, next i).
    The header's counts say where the hunk ends, so an added line that starts with `++`
    is never mistaken for a `+++` file header."""
    m = HUNK_RE.match(diff_lines[i])
    if m is None:
        raise StageError(f"unreadable hunk header: {diff_lines[i][:80]!r}")
    old_left = int(m[2]) if m[2] is not None else 1
    new_left = int(m[4]) if m[4] is not None else 1
    new_line, added = int(m[3]), []
    i += 1
    while (old_left > 0 or new_left > 0) and i < len(diff_lines):
        marker = diff_lines[i][:1]
        if marker == "+":
            added.append(new_line)
            new_line += 1
            new_left -= 1
        elif marker == "-":
            old_left -= 1
        elif marker in (" ", ""):  # git writes " " for an empty context line; be lenient
            new_line += 1
            old_left -= 1
            new_left -= 1
        elif marker != "\\":
            raise StageError(f"unexpected line inside a diff hunk: {diff_lines[i][:80]!r}")
        i += 1
    while i < len(diff_lines) and diff_lines[i].startswith("\\"):  # "\ No newline at end of file"
        i += 1
    return added, i


def block_new_path(header: list[str], candidates: set[str]) -> str | None:
    """The new path a `diff --git` block is about, as one of `candidates` (the harness's
    changed paths), whatever `a/` `b/` prefix git used (`diff.noprefix` and
    `diff.mnemonicPrefix` change it). None when the block has no path line (binary, mode-only,
    deleted). A path that matches no candidate is an error: fail closed, never "nothing new"."""
    for line in header:
        for prefix in ("rename to ", "copy to "):
            if line.startswith(prefix):  # these lines carry no a/ b/ prefix
                path = unquote_git_path(line[len(prefix):])
                if path not in candidates:
                    raise StageError(f"diff names {path!r}, which is not one of the changed files")
                return path
    for line in header:
        if line.startswith("+++ "):
            raw = line[4:].rstrip("\t")  # git appends a tab to names that hold a space
            if raw == "/dev/null":
                return None
            path = unquote_git_path(raw)
            if path in candidates:
                return path
            _, _, rest = path.partition("/")
            if rest in candidates:
                return rest
            raise StageError(f"diff names {path!r}, which is not one of the changed files")
    return None


def title_names(title: str, path: str) -> bool:
    """Whether a `diff --git <old> <new>` line ends with `path`, with or without a one-segment
    prefix. Only used for blocks that have no path line (binary, mode-only, empty new file)."""
    decoded = QUOTED_RE.sub(lambda m: unquote_git_path(m[0]), title)
    return re.search(rf"(?: |\s[^\s/]+/){re.escape(path)}$", decoded) is not None


def added_lines(diff: str, changed_files: list[dict[str, str]]) -> dict[str, list[Range]]:
    """New-file line ranges the diff adds, per new path. Deleted and binary files have no entry.
    Raises StageError when a diff block names an unknown file, or when a changed file with
    status A, M, R or C is not in the diff at all (the diff and the file list disagree)."""
    candidates = {c["path"] for c in changed_files}
    diff_lines = diff.split("\n")
    result: dict[str, list[Range]] = {}
    covered: set[str] = set()
    i = 0
    while i < len(diff_lines):
        if not diff_lines[i].startswith("diff --git "):
            i += 1
            continue
        title, i = diff_lines[i], i + 1
        header: list[str] = []
        while i < len(diff_lines) and not diff_lines[i].startswith(("@@ ", "diff --git ")):
            header.append(diff_lines[i])
            i += 1
        path = block_new_path(header, candidates)
        if path is None:
            covered |= {p for p in candidates if title_names(title, p)}
        else:
            covered.add(path)
        added: list[int] = []
        while i < len(diff_lines) and diff_lines[i].startswith("@@ "):
            more, i = read_hunk(diff_lines, i)
            added += more
        if added:
            if path is None:
                raise StageError(f"added lines in a block with no file path: {title[:80]!r}")
            result[path] = merge_ranges(sorted(added))
    missing = [c["path"] for c in changed_files
               if c["status"][:1] in DIFF_STATUSES and c["path"] not in covered]
    if missing:
        raise StageError(f"changed files not found in the diff: {', '.join(sorted(missing))}")
    return result


# ------------------------------------------------------------------ detector run and report


def min_tokens_value(text: str) -> int:
    """jscpd 5.4.3 accepts `--min-tokens 0` but then reports no clone at all, exit 0 (checked
    in the spike): that would read as an arm that found nothing, so 0 is refused here. Fail
    closed. `--min-lines 0` is fine: it works and reports 1-line clones."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1 (jscpd reports nothing at 0)")
    return value


def min_lines_value(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return value


def glob_without_comma(text: str) -> str:
    """jscpd splits --ignore on commas, so a glob holding one would silently become two."""
    if "," in text:
        raise argparse.ArgumentTypeError(f"a comma cannot be used in an ignore glob: {text!r}")
    return text


def detector_command(jscpd: list[str], checkout: Path, work: Path, args: argparse.Namespace) -> list[str]:
    """The jscpd command line. `--config` points at an empty file and the command runs from
    `work`, so a case repository's own `.jscpd.json` / `package.json` / `.npmrc` cannot change
    the arm; `--no-gitignore` because the checkout is a `git archive` (tracked files only).
    The scan target is `work/src`, a symlink to the checkout, given as the relative path `src`:
    see SCAN_ROOT_LINK. jscpd then names files relative to that root, with no `--absolute`."""
    empty_config = work / "empty-config.json"
    empty_config.write_text("{}")
    try:
        (work / SCAN_ROOT_LINK).symlink_to(checkout, target_is_directory=True)
    except OSError as exc:
        raise StageError(f"cannot link the checkout into {work}: {exc.strerror or exc}") from exc
    cmd = [*jscpd, SCAN_ROOT_LINK, "--reporters", "json", "--output", str(work),
           "--config", str(empty_config), "--no-gitignore", "--silent"]
    if args.min_tokens is not None:
        cmd += ["--min-tokens", str(args.min_tokens)]
    if args.min_lines is not None:
        cmd += ["--min-lines", str(args.min_lines)]
    ignores = [*([] if args.no_default_ignores else DEFAULT_IGNORES), *args.ignore]
    for glob in ignores:
        cmd += ["--ignore", glob]
    return cmd


def run_detector(cmd: list[str], work: Path) -> tuple[dict[str, Any], float]:
    """Run jscpd in `work`; returns (the parsed report, wall seconds)."""
    started = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
    except OSError as exc:
        raise StageError(f"cannot run {cmd[0]}: {exc.strerror or exc}") from exc
    seconds = time.perf_counter() - started
    if proc.returncode != 0:
        tail = (proc.stderr.strip() or proc.stdout.strip())[-ERROR_TEXT_LIMIT:]
        raise StageError(f"jscpd exited {proc.returncode}: {tail}")
    report_path = work / REPORT_NAME
    if not report_path.is_file():
        raise StageError(f"jscpd wrote no {REPORT_NAME}")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise StageError(f"{REPORT_NAME} is not JSON: {exc}") from exc
    return report, seconds


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def clone_side(entry: Any, checkout: Path) -> Side:
    """One side of a reported clone as (path relative to the checkout, start, end)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
        raise StageError(f"{REPORT_NAME}: a clone side has no file name")
    start, end = entry.get("start"), entry.get("end")
    if not (is_int(start) and is_int(end) and 1 <= start <= end):
        raise StageError(f"{REPORT_NAME}: bad line range for {entry['name']}: {start}-{end}")
    path = Path(entry["name"])
    resolved = (path if path.is_absolute() else checkout / path).resolve()
    try:
        return resolved.relative_to(checkout).as_posix(), start, end
    except ValueError:
        raise StageError(f"{REPORT_NAME}: {entry['name']} is outside the checkout") from None


def read_report(report: Any, checkout: Path) -> tuple[list[Pair], int]:
    """Validate the report; returns ([(side A, side B, tokens, lines, format)], files scanned)."""
    if not isinstance(report, dict):
        raise StageError(f"{REPORT_NAME} is not a JSON object")
    duplicates = report.get("duplicates")
    statistics = report.get("statistics")
    total = statistics.get("total") if isinstance(statistics, dict) else None
    if not isinstance(duplicates, list):
        raise StageError(f"{REPORT_NAME} has no duplicates list")
    if not isinstance(total, dict) or not is_int(total.get("sources")):
        raise StageError(f"{REPORT_NAME} has no statistics.total.sources")
    pairs: list[Pair] = []
    for dup in duplicates:
        if not isinstance(dup, dict):
            raise StageError(f"{REPORT_NAME}: a duplicate is not an object")
        tokens, lines, fmt = dup.get("tokens"), dup.get("lines"), dup.get("format")
        if not (is_int(tokens) and is_int(lines) and isinstance(fmt, str)):
            raise StageError(f"{REPORT_NAME}: a duplicate lacks tokens, lines or format")
        pairs.append((clone_side(dup.get("firstFile"), checkout),
                      clone_side(dup.get("secondFile"), checkout), tokens, lines, fmt))
    return pairs, total["sources"]


# ------------------------------------------------------------------ filter and findings


def is_new(side: Side, added: dict[str, list[Range]]) -> bool:
    path, start, end = side
    return any(a <= end and start <= b for a, b in added.get(path, []))


def same_code(a: Side, b: Side) -> bool:
    """Both sides are the same lines of the same file (jscpd can pair a file with itself)."""
    return a[0] == b[0] and a[1] <= b[2] and b[1] <= a[2]


def finding(new: Side, existing: Side, tokens: int, lines: int, fmt: str, note: str = "") -> dict[str, Any]:
    return {"new_file": new[0], "new_lines": [new[1], new[2]],
            "existing_file": existing[0], "existing_lines": [existing[1], existing[2]],
            "reason": f"jscpd clone: {tokens} tokens, {lines} lines (format {fmt}){note}"}


def clone_groups(pairs: list[Pair]) -> list[list[int]]:
    """Indices of the pairs, grouped: two pairs are in one group when a side of one overlaps a
    side of the other (same file, overlapping lines), transitively. Groups come in the order
    of their first pair; indices ascend inside a group."""
    parent = list(range(len(pairs)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_file: dict[str, list[tuple[int, int, int]]] = {}
    for index, pair in enumerate(pairs):
        for path, start, end in pair[:2]:
            by_file.setdefault(path, []).append((start, end, index))
    for entries in by_file.values():
        entries.sort()
        run_end, run_index = entries[0][1], entries[0][2]
        for start, end, index in entries[1:]:
            if start <= run_end:  # overlaps the run of sides so far: the same group
                parent[find(index)] = find(run_index)
                run_end = max(run_end, end)
            else:
                run_end, run_index = end, index
    groups: dict[int, list[int]] = {}
    for index in range(len(pairs)):
        groups.setdefault(find(index), []).append(index)
    return sorted(groups.values())


def expand_groups(pairs: list[Pair]) -> tuple[list[tuple[Pair, int]], int, int]:
    """Every pair of sides of every clone group, because jscpd 5.4.3 does not list them all:
    three identical blocks come as two pairs, each later copy against the path-sorted first one.
    Without this a PR's copy is paired with every other copy or with only one, depending on how
    its file name sorts. Returns ([(pair, size of the group it was derived from, or 0 for a pair
    jscpd listed)], pairs derived, groups not expanded). A derived pair takes its token and line
    counts from a listed pair of its group, preferring one that has one of its sides. A group
    of more than MAX_GROUP_SIDES sides is left as jscpd listed it."""
    expanded: list[tuple[Pair, int]] = []
    derived = not_expanded = 0
    for members in clone_groups(pairs):
        group = [pairs[i] for i in members]
        expanded += [(pair, 0) for pair in group]
        sides = list(dict.fromkeys(side for pair in group for side in pair[:2]))
        if len(sides) > MAX_GROUP_SIDES:
            not_expanded += 1
            continue
        listed = {frozenset(pair[:2]) for pair in group}
        for x, y in itertools.combinations(sides, 2):
            if frozenset((x, y)) in listed:
                continue
            donor = next((pair for pair in group if x in pair[:2] or y in pair[:2]), group[0])
            expanded.append(((x, y, *donor[2:]), len(sides)))
            derived += 1
    return expanded, derived, not_expanded


def findings_for(pairs: list[tuple[Pair, int]],
                 added: dict[str, list[Range]]) -> tuple[list[dict[str, Any]], int, int]:
    """Returns (findings, pairs kept, both-new pairs). A pair with one new side gives one
    finding. A pair with two new sides (the PR wrote it twice) gives two, one per orientation,
    because the harness matches on `new_file` and which copy a cases file calls new is arbitrary:
    the count of both-new pairs is therefore also the number of extra findings."""
    out: list[dict[str, Any]] = []
    kept = both_new = 0
    for (a, b, tokens, lines, fmt), group_size in pairs:
        if same_code(a, b):
            continue
        a_new, b_new = is_new(a, added), is_new(b, added)
        note = f", derived from a clone group of {group_size}" if group_size else ""
        if a_new and b_new:
            out.append(finding(a, b, tokens, lines, fmt, note + MIRRORED_SUFFIX))
            out.append(finding(b, a, tokens, lines, fmt, note + MIRRORED_SUFFIX))
            kept += 1
            both_new += 1
        elif a_new or b_new:
            new, existing = (a, b) if a_new else (b, a)
            out.append(finding(new, existing, tokens, lines, fmt, note))
            kept += 1
    return out, kept, both_new


def thresholds_text(args: argparse.Namespace) -> str:
    return (f"--min-tokens {args.min_tokens if args.min_tokens is not None else '(jscpd default)'}, "
            f"--min-lines {args.min_lines if args.min_lines is not None else '(jscpd default)'}")


def run(args: argparse.Namespace, case: dict[str, Any], checkout: Path) -> dict[str, Any]:
    added = added_lines(case["diff"], case["changed_files"])
    jscpd = args.jscpd or DEFAULT_JSCPD
    with tempfile.TemporaryDirectory(prefix="jscpd-stage-") as tmp:
        work = Path(tmp).resolve()
        report, seconds = run_detector(detector_command(jscpd, checkout, work, args), work)
    pairs, files_scanned = read_report(report, checkout)
    if files_scanned == 0:
        raise StageError(
            "jscpd scanned no file: every file is ignored, or too small for the thresholds "
            f"({thresholds_text(args)}), or has no supported format")
    expanded, derived, not_expanded = expand_groups(pairs)
    found, kept, mirrored = findings_for(expanded, added)
    return {"findings": found,
            "metrics": {"detector_seconds": round(seconds, 3), "clone_pairs_total": len(pairs),
                        "pairs_derived": derived, "groups_not_expanded": not_expanded,
                        "clone_pairs_kept": kept, "mirrored_findings": mirrored,
                        "files_scanned": files_scanned}}


def main() -> None:
    logging.basicConfig(stream=sys.stderr, format="%(name)s: %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--min-tokens", type=min_tokens_value, help="jscpd default: 50")
    p.add_argument("--min-lines", type=min_lines_value, help="jscpd default: 5")
    p.add_argument("--ignore", action="append", default=[], type=glob_without_comma,
                   help="extra ignore glob (repeatable)")
    p.add_argument("--no-default-ignores", action="store_true")
    p.add_argument("--jscpd", nargs=argparse.REMAINDER, default=None,
                   help=f"detector command, last on the line (default: {' '.join(DEFAULT_JSCPD)})")
    args = p.parse_args()
    if args.jscpd == []:
        p.error("--jscpd needs a command")
    try:
        case = json.load(sys.stdin)["case"]
        print(json.dumps(run(args, case, Path.cwd().resolve())))
    except StageError as exc:
        logging.getLogger("jscpd_stage").error("%s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()

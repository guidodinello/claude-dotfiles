#!/usr/bin/env python3
"""Stage for dup_eval.py, candidate generator: nearest neighbours over local embeddings.

    ollama_embed_stage.py --model NAME --cache DIR [--top-k 3] [--min-similarity 0.80]
                          [--prefix TEXT] [--max-chunks N] [--host URL] [--ignore GLOB]... [--allow-temp-cache]

Splits the checkout (the current directory) into chunks of one definition each where it can
(plain-text chunker below, no parser), embeds every chunk with a local Ollama server, marks the
chunks the PR added or changed (from the unified diff on stdin), and for each of those emits a
finding for its nearest neighbours by cosine similarity. With the default --host nothing leaves
the machine; --host sends the code wherever it points.

An unreachable server, a model that is not pulled, an HTTP error or a malformed answer is an
error exit (1, reason on stderr), never zero findings. The stage never pulls a model itself.
"""

import argparse
import bisect
import hashlib
import heapq
import importlib.util
import json
import keyword
import logging
import math
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from types import ModuleType
from typing import Any


def load_sibling(name: str) -> ModuleType:
    """Import a module that sits next to this file. `py -I` leaves this folder off sys.path,
    so a plain `import` would fail there."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

client = load_sibling("ollama_client")
TEMP_ROOTS: tuple[str, ...] = load_sibling("dup_eval").TEMP_ROOTS
OllamaError = client.OllamaError
StageError = client.StageError

log = logging.getLogger("ollama_embed_stage")

BATCH_SIZE = 32  # inputs per /api/embed call
WINDOW_LINES = 40  # the fallback chunk: a fixed window of lines
MIN_STRETCH_LINES = 3  # an uncovered stretch of a source file needs this many non-blank lines
MAX_FILE_BYTES = client.MAX_FILE_BYTES
DEFAULT_MAX_CHUNKS = 50_000  # the comparison holds one vector per chunk in memory
BINARY_SNIFF_BYTES = 8192
SKIP_DIRS = frozenset({"node_modules", "dist", "build", ".next", "coverage", "vendor"})
SKIP_FILE_PATTERNS = ("*.min.js", "*.map", "*.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")
TS_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
PY_SUFFIXES = frozenset({".py"})
DEFAULT_TOP_K = 3
DEFAULT_MIN_SIMILARITY = 0.80
MIRRORED_SUFFIX = " (both sides new, mirrored)"


@dataclass(frozen=True, slots=True)
class Chunk:
    """A stretch of one file. Lines are 1-based and inclusive."""

    file: str
    start: int
    end: int
    symbol: str | None
    text: str


@dataclass(slots=True)
class Line:
    """What the lexers know about one physical line."""

    code: str  # comments removed, string contents blanked
    start_depth: int  # bracket depth where the line starts
    end_depth: int
    literal: bool  # the line starts inside a block comment, template literal or triple-quoted string
    content: bool  # the line is code or inside a literal (not blank, not comment-only)
    open_end: bool  # the line ends inside a block comment or literal


Span = tuple[int, int, str | None]  # 0-based inclusive start and end line, symbol


# --------------------------------------------------------------------------- lexers


def skip_quoted(text: str, i: int) -> int:
    """Index after the quoted string that starts at text[i]. A string ends at the end of the
    line when it is not closed: JSX text such as `don't` would otherwise swallow the file."""
    quote, j = text[i], i + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == quote:
            return j + 1
        else:
            j += 1
    return len(text)


REGEX_PRECEDERS = frozenset("(,=:[!&|?{};+-*%~^>")


def regex_end(text: str, i: int, before: str) -> int | None:
    """Index after a regular-expression literal starting at text[i], or None when the slash is
    a division (or no closing slash is on the line)."""
    before = before.rstrip()
    if before and before[-1] not in REGEX_PRECEDERS and not before.endswith("return"):
        return None
    j, in_class = i + 1, False
    while j < len(text):
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            j += 1
            while j < len(text) and text[j].isalpha():
                j += 1
            return j
        j += 1
    return None


def lex_ts(lines: list[str]) -> list[Line]:
    """Bracket depth and comment-free code per line, for TypeScript and JavaScript. Tracks
    '..' and "..", // and /* */ comments, regular-expression literals and template literals
    with nested ${...}."""
    out: list[Line] = []
    depth, in_comment, in_template = 0, False, False
    template_depths: list[int] = []  # depth at which each open ${ started
    for text in lines:
        start_depth, literal = depth, in_comment or in_template
        touched = literal
        code: list[str] = []
        i = 0
        while i < len(text):
            if in_comment:
                j = text.find("*/", i)
                if j < 0:
                    i = len(text)
                else:
                    in_comment, i = False, j + 2
                continue
            if in_template:
                ch = text[i]
                if ch == "\\":
                    i += 2
                elif ch == "`":
                    in_template, i = False, i + 1
                    code.append('""')
                elif text.startswith("${", i):
                    template_depths.append(depth)
                    depth, in_template, i = depth + 1, False, i + 2
                else:
                    i += 1
                continue
            ch = text[i]
            if text.startswith("//", i):
                break
            if text.startswith("/*", i):
                in_comment, i = True, i + 2
            elif ch in "'\"":
                i = skip_quoted(text, i)
                code.append('""')
            elif ch == "`":
                in_template, touched, i = True, True, i + 1
            elif ch == "/" and (end := regex_end(text, i, "".join(code))) is not None:
                code.append('""')
                i = end
            elif ch == "}" and template_depths and depth - 1 == template_depths[-1]:
                template_depths.pop()
                depth, in_template, touched, i = depth - 1, True, True, i + 1
            else:
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth = max(0, depth - 1)
                code.append(ch)
                i += 1
        joined = "".join(code)
        out.append(Line(joined, start_depth, depth, literal,
                        bool(joined.strip()) or touched, in_comment or in_template))
    return out


def lex_py(lines: list[str]) -> list[Line]:
    """The same for Python: brackets, # comments, quoted and triple-quoted strings."""
    out: list[Line] = []
    depth, triple = 0, None
    for text in lines:
        start_depth, literal = depth, triple is not None
        touched = literal
        code: list[str] = []
        i = 0
        while i < len(text):
            if triple:
                j = text.find(triple, i)
                if j < 0:
                    i = len(text)
                else:
                    triple, i = None, j + 3
                    code.append('""')
                continue
            ch = text[i]
            if ch == "#":
                break
            if text.startswith('"""', i) or text.startswith("'''", i):
                triple, touched, i = text[i:i + 3], True, i + 3
            elif ch in "'\"":
                i = skip_quoted(text, i)
                code.append('""')
            else:
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth = max(0, depth - 1)
                code.append(ch)
                i += 1
        joined = "".join(code)
        out.append(Line(joined, start_depth, depth, literal,
                        bool(joined.strip()) or touched, triple is not None))
    return out


# ------------------------------------------------------------------- TypeScript chunker

DECL_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?"
    r"(function\*?|const\s+enum|const|let|var|class|abstract\s+class|interface|type|enum)"
    r"\s+(?:\*\s*)?([A-Za-z_$][\w$]*)")
IMPORT_RE = re.compile(r"^\s*(?:import\b|export\s*(?:\*|\{|type\s*\{))")
DECORATOR_RE = re.compile(r"^\s*@[\w$.]+(?:\([^)]*\))?\s*")
MODIFIER_RE = re.compile(
    r"^\s*(?:public|private|protected|static|readonly|async|override|abstract|declare|get|set|accessor)"
    r"\s+(?=[#\w$\[*])")
# Each optional part owns the whitespace after it: with two whitespace runs side by side a long
# run of spaces can be split in as many ways as it has characters, and a failed match tries all.
MEMBER_RE = re.compile(r"^\s*(?:\*\s*)?(#?[\w$]+|\[[^\]]*\])\s*(?:[?!]\s*)?(?:<[^()]*>\s*)?([(=:;]|$)")
# A statement is not over when the next line starts with one of these, or this one ends with one.
CONTINUATIONS = (".", "?", ":", "&&", "||", "|", "&", "+", "=", "{", "as ", "satisfies ", "extends ",
                 "implements ")
TRAILING_OPERATORS = ("=", "=>", ",", "&&", "||", "+", "-", "*", "/", "|", "&", "?", ":", "<")


@dataclass(frozen=True, slots=True)
class Member:
    start: int
    end: int
    name: str
    is_method: bool


def next_content(infos: list[Line], j: int) -> int | None:
    for k in range(j + 1, len(infos)):
        if infos[k].content and infos[k].code.strip():
            return k
    return None


def statement_end(infos: list[Line], first: int, base: int, stop: int,
                  is_boundary: Callable[[int], bool]) -> int:
    """Last line of the statement that starts at `first`, where `base` is the bracket depth
    outside it. It ends on the first line that is back at `base` depth and ends with `;`, or
    ends otherwise while the next line does not continue it. It also ends before a line that
    `is_boundary` (the next declaration)."""
    last = first
    for j in range(first, stop + 1):
        info = infos[j]
        if j > first and is_boundary(j):
            return last
        if info.content:
            last = j
        if not info.content or info.open_end or info.end_depth > base:
            continue
        tail = info.code.rstrip()
        if tail.endswith(";"):
            return j
        if tail.endswith(TRAILING_OPERATORS):
            continue
        nxt = next_content(infos, j)
        if nxt is not None and nxt <= stop and infos[nxt].code.lstrip().startswith(CONTINUATIONS):
            continue
        return j
    return last


def member_of(code: str) -> tuple[str, bool] | None:
    """(name, is_method) when `code` starts a class member, with decorators and modifiers
    already stripped."""
    while (m := MODIFIER_RE.match(code)):
        code = code[m.end():]
    m = MEMBER_RE.match(code)
    if not m or m[1] in ("return", "if", "for", "while", "switch", "throw", "else"):
        return None
    return m[1], m[2] == "("


def class_members(infos: list[Line], lo: int, hi: int) -> list[Member]:
    """The members of a class body, lines lo..hi (0-based, inclusive)."""

    def starts_member(j: int) -> bool:
        info = infos[j]
        if info.start_depth != 1 or info.literal or not info.content:
            return False
        code = info.code
        while (m := DECORATOR_RE.match(code)):
            code = code[m.end():]
        return not code.strip() or member_of(code) is not None

    members: list[Member] = []
    decorated: int | None = None
    j = lo
    while j <= hi:
        info = infos[j]
        if info.start_depth != 1 or info.literal or not info.content:
            j += 1
            continue
        code = info.code
        while (m := DECORATOR_RE.match(code)):
            code = code[m.end():]
        if not code.strip():  # a decorator on a line of its own belongs to the next member
            decorated = j if decorated is None else decorated
            j += 1
            continue
        parsed = member_of(code)
        if parsed is None:
            decorated = None
            j += 1
            continue
        end = statement_end(infos, j, 1, hi, starts_member)
        members.append(Member(decorated if decorated is not None else j, end, parsed[0], parsed[1]))
        decorated = None
        j = end + 1
    return members


def class_spans(infos: list[Line], start: int, end: int, name: str) -> list[Span]:
    """A class is one chunk for its header and leading fields (`Class`) plus one per method
    (`Class.method`) and per field declared after the first method. With no method the chunk
    is the whole class."""
    opened = next((j for j in range(start, end + 1) if infos[j].end_depth >= 1), start)
    members = class_members(infos, opened + 1, end - 1) if end > start else []
    methods = [m for m in members if m.is_method]
    if not methods:
        return [(start, end, name)]
    first_method = methods[0].start
    leading = [m for m in members if m.end < first_method]
    spans: list[Span] = []
    header_end = max([opened] + [m.end for m in leading])
    if header_end > start:
        spans.append((start, header_end, name))
    for m in members:
        if m not in leading:
            spans.append((m.start, m.end, f"{name}.{m.name}"))
    return spans


def chunk_ts(lines: list[str]) -> tuple[list[Span], set[int]]:
    """(spans, import lines) of a TypeScript or JavaScript file."""
    infos = lex_ts(lines)
    spans: list[Span] = []
    imports: set[int] = set()

    def starts_top_level(j: int) -> bool:
        info = infos[j]
        return (info.start_depth == 0 and not info.literal and info.content
                and bool(DECL_RE.match(info.code) or IMPORT_RE.match(info.code)))

    last = len(infos) - 1
    i = 0
    while i <= last:
        info = infos[i]
        if info.start_depth == 0 and not info.literal and info.content:
            if IMPORT_RE.match(info.code):
                end = statement_end(infos, i, 0, last, starts_top_level)
                imports.update(range(i, end + 1))
                i = end + 1
                continue
            m = DECL_RE.match(info.code)
            if m:
                end = statement_end(infos, i, 0, last, starts_top_level)
                if m[1].endswith("class"):
                    spans.extend(class_spans(infos, i, end, m[2]))
                else:
                    spans.append((i, end, m[2]))
                i = end + 1
                continue
        i += 1
    return spans, imports


# ----------------------------------------------------------------------- Python chunker

PY_DEF_RE = re.compile(r"^(?:async\s+)?def\s+(\w+)")
PY_CLASS_RE = re.compile(r"^class\s+(\w+)")
PY_IMPORT_RE = re.compile(r"^(?:import|from)\s")
PY_ASSIGN_RE = re.compile(r"^([A-Za-z_]\w*)\s*(?::[^=]*)?=(?!=)")


@dataclass(slots=True)
class PyStatement:
    start: int
    end: int
    indent: int
    text: str  # the first line's code


def py_statements(lines: list[str], infos: list[Line]) -> list[PyStatement]:
    """Logical statements: a line starts one unless a bracket, a string or a backslash is open.
    Blank and comment-only lines belong to no statement."""
    stmts: list[PyStatement] = []
    backslash = False
    for idx, (text, info) in enumerate(zip(lines, infos)):
        if info.start_depth > 0 or info.literal or backslash:
            if stmts:
                stmts[-1].end = idx
        elif info.code.strip():
            expanded = text.expandtabs()
            stmts.append(PyStatement(idx, idx, len(expanded) - len(expanded.lstrip()), info.code.strip()))
        backslash = info.code.rstrip().endswith("\\") and not info.open_end
    return stmts


def py_class(stmts: list[PyStatement], k: int, m: int, start: int, end: int, name: str,
             spans: list[Span]) -> None:
    body_lo, body_hi = k + 1, m + 1
    if body_lo >= body_hi:
        spans.append((start, end, name))
        return
    body_indent = stmts[body_lo].indent
    members = [i for i in range(body_lo, body_hi)
               if stmts[i].indent == body_indent
               and (stmts[i].text.startswith("@") or PY_DEF_RE.match(stmts[i].text)
                    or PY_CLASS_RE.match(stmts[i].text))]
    if not members:
        spans.append((start, end, name))
        return
    first = members[0]
    header_end = stmts[k].end
    if first > body_lo:
        header_end = max(header_end, stmts[first - 1].end)
    if first > body_lo or stmts[k].end > stmts[k].start:
        spans.append((start, header_end, name))
    py_block(stmts, body_lo, body_hi, f"{name}.", True, spans, set())


def py_block(stmts: list[PyStatement], lo: int, hi: int, qual: str, in_class: bool,
             spans: list[Span], imports: set[int]) -> None:
    """Chunks of the statements lo..hi that sit at the block's own indent: functions, classes,
    and assignments (module level, or in a class after its first member)."""
    if lo >= hi:
        return
    indent = stmts[lo].indent
    k, decorators, seen_member = lo, None, False
    while k < hi:
        s = stmts[k]
        if s.indent != indent:
            k += 1
            continue
        m = k
        while m + 1 < hi and stmts[m + 1].indent > indent:
            m += 1
        end = stmts[m].end
        if s.text.startswith("@"):
            decorators = s.start if decorators is None else decorators
            seen_member = True
            k = m + 1
            continue
        start = decorators if decorators is not None else s.start
        decorators = None
        if (d := PY_DEF_RE.match(s.text)):
            seen_member = True
            spans.append((start, end, qual + d[1]))
        elif (c := PY_CLASS_RE.match(s.text)):
            seen_member = True
            py_class(stmts, k, m, start, end, qual + c[1], spans)
        elif PY_IMPORT_RE.match(s.text) and not in_class:
            imports.update(range(s.start, end + 1))
        elif ((a := PY_ASSIGN_RE.match(s.text)) and not keyword.iskeyword(a[1])
              and (in_class and seen_member or not in_class)):
            spans.append((s.start, end, qual + a[1]))
        k = m + 1


def chunk_py(lines: list[str]) -> tuple[list[Span], set[int]]:
    stmts = py_statements(lines, lex_py(lines))
    spans: list[Span] = []
    imports: set[int] = set()
    py_block(stmts, 0, len(stmts), "", False, spans, imports)
    return spans, imports


# --------------------------------------------------------------------- whole-file chunks


def windows(lines: list[str], lo: int, hi: int) -> list[Span]:
    """Fixed WINDOW_LINES windows over lines lo..hi (0-based, inclusive), blank edges trimmed."""
    out: list[Span] = []
    for a in range(lo, hi + 1, WINDOW_LINES):
        b = min(a + WINDOW_LINES - 1, hi)
        while a <= b and not lines[a].strip():
            a += 1
        while b >= a and not lines[b].strip():
            b -= 1
        if a <= b:
            out.append((a, b, None))
    return out


def chunk_file(path: str, text: str) -> list[Chunk]:
    """The chunks of one file, ordered by start line. Source files give one chunk per
    definition; every stretch of 3 or more non-blank lines no definition covers (and every
    other kind of file) gives fixed 40-line windows with no symbol."""
    lines = client.split_lines(text)
    suffix = Path(path).suffix.lower()
    spans: list[Span] = []
    imports: set[int] = set()
    declared = suffix in TS_SUFFIXES or suffix in PY_SUFFIXES
    if suffix in TS_SUFFIXES:
        spans, imports = chunk_ts(lines)
    elif suffix in PY_SUFFIXES:
        spans, imports = chunk_py(lines)
    covered = [False] * len(lines)
    for a, b, _ in spans:
        for j in range(a, b + 1):
            covered[j] = True
    for j in imports:
        covered[j] = True
    stretch_min = MIN_STRETCH_LINES if declared else 1
    i = 0
    while i < len(lines):
        if covered[i]:
            i += 1
            continue
        j = i
        while j < len(lines) and not covered[j]:
            j += 1
        if sum(1 for line in lines[i:j] if line.strip()) >= stretch_min:
            spans.extend(windows(lines, i, j - 1))
        i = j
    spans.sort(key=lambda s: (s[0], s[1]))
    return [Chunk(path, a + 1, b + 1, symbol, "\n".join(lines[a:b + 1])) for a, b, symbol in spans]


# --------------------------------------------------------------------------- the files


def walk_files(root: Path, ignore: list[str]) -> tuple[list[tuple[str, str]], int]:
    """(relative posix path, text) of every file worth chunking, sorted, and how many files
    were skipped one by one (ignore globs, links, binary, too big, not UTF-8). Files inside a
    skipped folder are not counted."""
    found: list[tuple[str, str]] = []
    skipped = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath, name)
            rel = path.relative_to(root).as_posix()
            if (any(fnmatch(name, pattern) for pattern in SKIP_FILE_PATTERNS)
                    or any(fnmatch(rel, pattern) for pattern in ignore) or path.is_symlink()):
                skipped += 1
                continue
            try:
                # The size is asked before the read, so a huge file is never loaded.
                if path.stat().st_size > MAX_FILE_BYTES:
                    skipped += 1
                    continue
                raw = path.read_bytes()
            except OSError as exc:
                log.warning("cannot read %s: %s", rel, exc.strerror or exc)
                skipped += 1
                continue
            if len(raw) > MAX_FILE_BYTES or b"\0" in raw[:BINARY_SNIFF_BYTES]:
                skipped += 1
                continue
            try:
                found.append((rel, raw.decode("utf-8")))
            except UnicodeDecodeError:
                skipped += 1
    return found, skipped


# ------------------------------------------------------------------------- the diff

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
C_ESCAPES = {"n": 10, "t": 9, "\\": 92, '"': 34, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
PREFIX_RE = re.compile(r"^[A-Za-z0-9]/")


def unquote_c(value: str) -> str:
    """Git quotes a path with unusual characters as a C string: "a/caf\\303\\251.py"."""
    if len(value) < 2 or not (value.startswith('"') and value.endswith('"')):
        return value
    out, i, inner = bytearray(), 0, value[1:-1]
    while i < len(inner):
        ch = inner[i]
        if ch == "\\" and i + 1 < len(inner):
            nxt = inner[i + 1]
            if nxt in "01234567":
                digits = re.match(r"[0-7]{1,3}", inner[i + 1:])
                assert digits is not None
                out.append(int(digits[0], 8) & 0xFF)
                i += 1 + len(digits[0])
                continue
            if nxt in C_ESCAPES:
                out.append(C_ESCAPES[nxt])
                i += 2
                continue
        out.extend(ch.encode("utf-8"))
        i += 1
    return out.decode("utf-8", "replace")


def resolve_diff_path(raw: str, known: set[str]) -> str:
    """The changed-files path a `+++` line names. The a/ b/ prefix (or git's mnemonic ones) is
    stripped only when what is left is a known path, so `diff.noprefix` cannot break it."""
    path = unquote_c(raw.rstrip("\t"))
    if PREFIX_RE.match(path) and path[2:] in known:
        return path[2:]
    if path in known:
        return path
    raise StageError(f"the diff names {path!r}, which is not in changed_files")


def added_lines(diff: str, changed_files: list[dict[str, Any]]) -> dict[str, set[int]]:
    """New-side line numbers each file's hunks add, by path in the checkout. Deleted files
    have none. A malformed hunk header is an error: reading it as "nothing added" would
    silently drop candidates."""
    known = {c["path"] for c in changed_files}
    result: dict[str, set[int]] = {}
    current: set[int] | None = None
    in_hunk = False
    old_left = new_left = new_line = 0
    for raw in diff.split("\n"):
        if in_hunk and (old_left > 0 or new_left > 0):
            tag = raw[:1]
            if tag == "+":
                if current is not None:
                    current.add(new_line)
                new_line += 1
                new_left -= 1
            elif tag == "-":
                old_left -= 1
            elif tag == " " or raw == "":  # an editor may strip the space off an empty context line
                old_left -= 1
                new_left -= 1
                new_line += 1
            elif tag != "\\":
                raise StageError(f"malformed diff line inside a hunk: {raw[:60]!r}")
            continue
        in_hunk = False
        if raw.startswith("diff --git "):
            current = None
        elif raw.startswith("+++ "):
            target = raw[4:]
            current = None if target.startswith("/dev/null") else result.setdefault(
                resolve_diff_path(target, known), set())
        elif raw.startswith("@@"):
            m = HUNK_RE.match(raw)
            if not m:
                raise StageError(f"malformed hunk header: {raw[:60]!r}")
            old_left = int(m[2]) if m[2] is not None else 1
            new_left = int(m[4]) if m[4] is not None else 1
            new_line = int(m[3])
            in_hunk = True
    return result


QUOTED_TAIL_RE = re.compile(r'"(?:[^"\\]|\\.)*"$')


def block_path(header: str, known: set[str]) -> str | None:
    """The changed-files path a `diff --git A B` header names (B, the new side), or None."""
    quoted = QUOTED_TAIL_RE.search(header)
    if quoted:
        path = unquote_c(quoted[0])
        stripped = path[2:] if PREFIX_RE.match(path) else path
        return stripped if stripped in known else (path if path in known else None)
    for path in sorted(known, key=len, reverse=True):
        if header.endswith(" " + path) or re.search(r" [A-Za-z0-9]/" + re.escape(path) + "$", header):
            return path
    return None


def binary_changes(diff: str, changed_files: list[dict[str, Any]]) -> set[str]:
    """Paths whose diff block is `Binary files ... differ` (a real binary, or a text file with
    the `-diff` gitattribute): git shows no lines for them, so the stage cannot tell what was
    added. A deletion is not one: nothing was added."""
    known = {c["path"] for c in changed_files}
    found: set[str] = set()
    header = ""
    for raw in diff.split("\n"):
        if raw.startswith("diff --git "):
            header = raw[len("diff --git "):]
        elif raw.startswith("Binary files ") and not raw.endswith(" and /dev/null differ"):
            path = block_path(header, known)
            if path is not None:
                found.add(path)
    return found


# ------------------------------------------------------------------------- the cache


def cache_key(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\0{text}".encode()).hexdigest()


def cache_file(cache: Path, model: str, key: str) -> Path:
    # The model name never appears in a path: it can hold characters a path must not.
    return cache / hashlib.sha256(model.encode()).hexdigest()[:16] / key[:2] / f"{key}.json"


def read_cached(cache: Path, model: str, key: str) -> list[float] | None:
    """The cached vector, or None when there is no entry or it cannot be trusted. The cache is
    a derived copy: anything that does not check out is recomputed and overwritten."""
    path = cache_file(cache, model, key)
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("ignoring unreadable cache entry %s: %s", path.name, exc)
        return None
    vector = entry.get("vector") if isinstance(entry, dict) else None
    dims = entry.get("dims") if isinstance(entry, dict) else None
    if (not isinstance(entry, dict) or entry.get("model") != model or entry.get("key") != key
            or isinstance(dims, bool) or not isinstance(dims, int) or dims <= 0
            or not isinstance(vector, list) or len(vector) != dims
            or not all(client.finite_number(x) for x in vector)):
        log.warning("ignoring invalid cache entry %s", path.name)
        return None
    return [float(x) for x in vector]


def write_cached(cache: Path, model: str, key: str, vector: list[float]) -> None:
    """Atomic: the harness SIGKILLs the stage's process group on a timeout, and a half-written
    entry must never be readable."""
    path = cache_file(cache, model, key)
    entry = {"model": model, "key": key, "dims": len(vector), "vector": vector}
    tmp_name = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp",
                                         delete=False) as tmp:
            tmp_name = tmp.name
            json.dump(entry, tmp)
        os.replace(tmp_name, path)
    except OSError as exc:
        log.warning("cannot write cache entry %s: %s", path.name, exc.strerror or exc)
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def check_cache_dir(cache: Path, allow_temp: bool) -> Path:
    """--cache must be a directory of the caller's: never inside the checkout (the harness
    deletes it), and not under a temp dir (those get wiped) unless allowed."""
    real = Path(os.path.realpath(cache))
    cwd = Path(os.path.realpath(os.getcwd()))
    if real.is_relative_to(cwd):
        raise StageError(f"--cache {real} is inside the checkout, which is deleted after the run")
    if not allow_temp:
        temps = {Path(tempfile.gettempdir()).resolve()} | {Path(t).resolve() for t in TEMP_ROOTS}
        if any(real.is_relative_to(t) for t in temps):
            raise StageError(f"--cache {real} is under a temp directory, which gets wiped; "
                             "pick a persistent one (--allow-temp-cache is for tests)")
    try:
        real.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StageError(f"cannot use --cache {real}: {exc.strerror or exc}") from exc
    return real


# --------------------------------------------------------------------------- embedding


def embed_batch(host: str, model: str, texts: list[str]) -> list[list[float]]:
    # truncate is sent explicitly. true: a chunk longer than the model's context still embeds
    # from its start (signature and first lines carry most of its identity). false would make
    # the server answer 400 for the whole batch because of one long chunk. The response does
    # not say which inputs were cut, so the stage cannot count them.
    data = client.post_json(host, "/api/embed", {"model": model, "input": texts, "truncate": True})
    vectors = data.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise OllamaError(f"malformed response from /api/embed: expected {len(texts)} embeddings")
    dims = len(vectors[0]) if isinstance(vectors[0], list) else 0
    for vector in vectors:
        if (not isinstance(vector, list) or len(vector) != dims or dims == 0
                or not all(client.finite_number(x) for x in vector)):
            raise OllamaError("malformed response from /api/embed: embeddings are not equal-length "
                              "lists of finite numbers")
    return [[float(x) for x in vector] for vector in vectors]


def normalised(vector: list[float]) -> list[float]:
    norm = math.sqrt(math.sumprod(vector, vector))
    if norm == 0:
        raise OllamaError("an embedding is the zero vector; cosine similarity is undefined")
    return [x / norm for x in vector]


def vectors_for(texts: list[str], keys: list[str], args: argparse.Namespace,
                cache: Path) -> tuple[list[list[float]], int, int, float]:
    """(normalised vector per text, texts embedded now, texts read from cache, seconds).
    `texts` are sent as given and `keys` are their cache keys, in the same order."""
    by_key: dict[str, list[float]] = {}
    cached = 0
    missing: dict[str, str] = {}  # key -> text, in chunk order, one entry per distinct text
    for text, key in zip(texts, keys):
        if (vector := read_cached(cache, args.model, key)) is not None:
            by_key[key] = vector
            cached += 1
        else:
            missing.setdefault(key, text)
    started = time.monotonic()
    todo = list(missing.items())
    for i in range(0, len(todo), BATCH_SIZE):
        batch = todo[i:i + BATCH_SIZE]
        for (key, _), vector in zip(batch, embed_batch(args.host, args.model, [t for _, t in batch])):
            by_key[key] = vector
            write_cached(cache, args.model, key, vector)
    seconds = time.monotonic() - started if todo else 0.0
    dims = {len(v) for v in by_key.values()}
    if len(dims) != 1:
        raise OllamaError(f"embeddings of different sizes {sorted(dims)}: the cache and the server disagree")
    return [normalised(by_key[key]) for key in keys], len(texts) - cached, cached, seconds


# ------------------------------------------------------------------------------ search


def is_new(chunk: Chunk, added: dict[str, list[int]]) -> bool:
    lines = added.get(chunk.file, [])
    i = bisect.bisect_left(lines, chunk.start)
    return i < len(lines) and lines[i] <= chunk.end


def find_pairs(chunks: list[Chunk], keys: list[str], vectors: list[list[float]],
               added: dict[str, list[int]], renamed: dict[str, str],
               top_k: int, min_similarity: float) -> tuple[dict[tuple[int, int], float], set[int], int]:
    """({(new chunk, neighbour): cosine}, indexes of the new chunks, findings added only to
    mirror a pair whose both sides are new)."""
    new = {i for i, c in enumerate(chunks) if is_new(c, added)}

    def excluded(i: int, j: int) -> bool:
        a, b = chunks[i], chunks[j]
        if i == j:
            return True
        # a renamed file's old path: the same lines with the same content are the file itself.
        # Identical content anywhere else stays a candidate.
        return (renamed.get(a.file) == b.file and (a.start, a.end) == (b.start, b.end)
                and keys[i] == keys[j])

    pairs: dict[tuple[int, int], float] = {}
    for i in sorted(new):
        scored = [(sim, j) for j in range(len(chunks))
                  if not excluded(i, j) and (sim := math.sumprod(vectors[i], vectors[j])) >= min_similarity]
        for sim, j in heapq.nsmallest(top_k, scored, key=lambda t: (-t[0], chunks[t[1]].file, chunks[t[1]].start)):
            pairs[(i, j)] = sim
    # Both sides new: emit both orientations, so this arm and the jscpd arm count alike.
    extra = {(j, i): sim for (i, j), sim in pairs.items()
             if j in new and (j, i) not in pairs and not excluded(j, i)}
    pairs.update(extra)
    return pairs, new, len(extra)


def finding(new: Chunk, old: Chunk, sim: float, model: str, mirrored: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"new_file": new.file}
    if new.symbol:
        out["new_symbol"] = new.symbol
    out.update(new_lines=[new.start, new.end], existing_file=old.file)
    if old.symbol:
        out["existing_symbol"] = old.symbol
    out.update(existing_lines=[old.start, old.end],
               reason=f"cosine {sim:.3f} (model {model})" + (MIRRORED_SUFFIX if mirrored else ""))
    return out


# ------------------------------------------------------------------------------- main


def run(args: argparse.Namespace) -> dict[str, Any]:
    case = client.read_payload()["case"]
    if not isinstance(case.get("diff"), str) or not isinstance(case.get("changed_files"), list):
        raise StageError('the case needs a "diff" string and a "changed_files" list')
    cache = check_cache_dir(Path(args.cache).expanduser(), args.allow_temp_cache)
    added = {path: sorted(lines) for path, lines in added_lines(case["diff"], case["changed_files"]).items()}
    renamed = {c["path"]: c["old_path"] for c in case["changed_files"]
               if str(c.get("status", "")).startswith("R") and c.get("old_path")}

    files, skipped = walk_files(Path.cwd(), args.ignore)
    unseen = sorted(binary_changes(case["diff"], case["changed_files"]) & {rel for rel, _ in files})
    if unseen:
        raise StageError(f"the diff shows no text for {', '.join(unseen)} (binary, or a `-diff` "
                         "gitattribute): the stage cannot tell what was added")
    chunks = [chunk for path, text in files for chunk in chunk_file(path, text)]
    if not chunks:
        raise StageError("no source files to embed in the checkout (all ignored, skipped or empty)")
    if len(chunks) > args.max_chunks:
        raise StageError(f"the checkout gives {len(chunks)} chunks, over --max-chunks {args.max_chunks}: "
                         "narrow it with --ignore, or raise the limit")
    # The prefix is part of the embedded text, so it is part of the key: a vector made with one
    # prefix never answers for another, or for none.
    texts = [args.prefix + c.text for c in chunks]
    keys = [cache_key(args.model, text) for text in texts]
    vectors, embedded, cached, seconds = vectors_for(texts, keys, args, cache)

    pairs, new, mirrored_findings = find_pairs(chunks, keys, vectors, added, renamed,
                                               args.top_k, args.min_similarity)
    both_new = {(i, j) for (i, j) in pairs if i in new and j in new}
    ordered = sorted(pairs, key=lambda p: (chunks[p[0]].file, chunks[p[0]].start, -pairs[p],
                                           chunks[p[1]].file, chunks[p[1]].start))
    findings = [finding(chunks[i], chunks[j], pairs[(i, j)], args.model, (i, j) in both_new)
                for i, j in ordered]
    return {"findings": findings, "metrics": {
        "chunks_total": len(chunks), "chunks_embedded": embedded, "chunks_cached": cached,
        "chunks_new": len(new), "pairs_emitted": len(findings), "mirrored_findings": mirrored_findings,
        "embed_seconds": round(seconds, 3), "files_skipped": skipped}}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", required=True, help="embedding model, already pulled")
    p.add_argument("--cache", required=True, help="vector cache directory (yours, not the checkout)")
    p.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="neighbours per new chunk (tune per model)")
    p.add_argument("--min-similarity", type=float, default=DEFAULT_MIN_SIMILARITY,
                   help="lowest cosine to emit (tune per model)")
    p.add_argument("--prefix", default="",
                   help="task instruction put in front of every chunk before embedding, for models "
                        "trained with one (Ollama does not add it)")
    p.add_argument("--max-chunks", type=int, default=DEFAULT_MAX_CHUNKS,
                   help="stop with an error when the checkout gives more chunks than this")
    p.add_argument("--host", default=client.DEFAULT_HOST)
    p.add_argument("--ignore", action="append", default=[], help="glob on the relative path (repeatable)")
    p.add_argument("--allow-temp-cache", action="store_true", help="allow --cache under a temp dir (tests)")
    args = p.parse_args()
    if args.top_k < 1:
        p.error("--top-k must be at least 1")
    if args.max_chunks < 1:
        p.error("--max-chunks must be at least 1")
    if not (-1.0 <= args.min_similarity <= 1.0):
        p.error("--min-similarity must be between -1 and 1")
    return args


if __name__ == "__main__":
    parsed = parse_args()
    client.run_main("ollama_embed_stage", lambda: run(parsed))

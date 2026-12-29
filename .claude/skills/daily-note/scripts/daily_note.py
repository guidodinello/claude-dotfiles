#!/usr/bin/env python3
"""Add lines to the Obsidian daily note. The only thing that writes to it.

Add only: existing bytes are never changed, reordered or deleted. New lines go
after the last non-blank line of their section, above a rule that closes it. An
entry is a line, or a line with its sub-items; one already there is skipped.
Anything that cannot be decided stops the whole write.

The vault is named by one line in ${XDG_CONFIG_HOME:-~/.config}/daily-note/vault.
The folder, file name format and template come from the vault's
.obsidian/daily-notes.json.

Known limits: an edit saved between the last check and the replace is lost (the
window is tiny), and text still unsaved in Obsidian's editor is invisible here.

Usage:
    daily_note.py clock in|out [HH:MM] [--date D] [--dry-run]
    daily_note.py suggest-in                      # read only, macOS power log
    daily_note.py add [--date D] [--dry-run]      # JSON on stdin
        {"Done": ["a line"], "Doing": [["parent", "\\t- sub-item"]]}
    daily_note.py start [--dry-run]
    daily_note.py show [--date D]
"""

import argparse
import contextlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Self

CLOCK_SECTION = "In/Out"
ADD_SECTIONS = ("Done", "Doing", "Blocked", "Links")
WORK_SECTIONS = ("Done", "Doing", "Blocked")
CARRY_SECTIONS = ("Doing", "Blocked")
LOOKBACK_DAYS = 366
# Screen use before this hour is taken for the end of the previous day.
DAY_STARTS_AT = 5
SCREEN_ON = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):\d{2} .*\bDisplay is turned on\b")

HEADING = re.compile(r" {0,3}#{1,2}(?:\s|$)")
ANY_HEADING = re.compile(r"\s*#{1,6}(?:\s|$)")
# Matched after expandtabs(4). A fence may sit at any indent and after list markers.
FENCE = re.compile(
    r" *(?P<markers>(?:(?:[-*+]|\d{1,9}[.)]) +(?:\[.\] +)?)*)(?P<fence>`{3,}|~{3,})(?P<info>.*)"
)
MARKER = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?:\s+|$)")
CHECKBOX = re.compile(r"\[(.)\](?:\s+|$)")
RULE = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
UNDERLINE = re.compile(r" {0,3}-+[ \t]*")
COMMENT = re.compile(r"(?s)<!--.*?-->|%%.*?%%")
CLOCK_ENTRY = re.compile(
    r"\s*(?:[-*+]\s+)?(\d{1,2}):(\d{2})\s+(in|out)(?![\w-])", re.IGNORECASE
)
TIME = re.compile(r"(\d{1,2}):(\d{2})")

# A match refuses the line. No entropy rule: it would refuse commit SHAs and
# document links.
_START = r"(?<![A-Za-z0-9_-])"
CREDENTIALS = tuple(
    (rule, re.compile(pattern))
    for rule, pattern in (
        ("AWS access key", _START + r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
        ("GitHub token", _START + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{22,})"),
        ("GitLab token", _START + r"glpat-[\w-]{20,}"),
        ("Slack token", _START + r"(?:xox[a-z]|xapp)[-.][\w%./+=-]{10,}"),
        ("Slack webhook", r"hooks\.slack\.com/(?:services|workflows|triggers)/\S+"),
        ("Stripe key", _START + r"(?:(?:sk|rk)_(?:live|test)|whsec)_[A-Za-z0-9]{16,}"),
        ("OpenAI or Anthropic key", _START + r"sk-[\w-]{20,}"),
        ("Google key", _START + r"(?:AIza[\w-]{35}|ya29\.[\w-]{20,}|GOCSPX-[\w-]{20,})"),
        ("npm token", _START + r"npm_[A-Za-z0-9]{36}"),
        ("ClickUp token", _START + r"pk_\d{4,}_[A-Za-z0-9]{16,}"),
        ("Figma token", _START + r"figd_[\w-]{20,}"),
        ("1Password token", _START + r"ops_eyJ[\w+/=-]{20,}"),
        ("Sentry token", _START + r"sntry[su]_(?:eyJ[\w+/=-]{10,}|[a-f0-9]{32,})"),
        ("JWT", r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]*"),
        ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY"),
        ("URL with a password", r"(?i)[a-z][a-z0-9+.-]*://[^\s/?#@:]*:[^\s/?#@]+@"),
        # A token is often the whole user part, with no password.
        ("URL with user info", r"(?i)https?://[^\s/?#@]+@"),
        ("authorization header", r"(?i)\bbearer\s+(?=[A-Za-z._~+/=-]*\d)[\w.~+/=-]{16,}"),
        (
            "signed or token URL",
            r"(?i)[?&#](?:x-amz-(?:signature|credential|security-token)"
            r"|x-goog-(?:signature|credential)|signature|sig|token|access_token"
            r"|refresh_token|id_token|auth_token|session_token|auth|jwt|api_?key"
            r"|client_secret|secret|password|passwd|pwd)=[^&\s]",
        ),
    )
)

# `name: value` and `name = value`. Quotes, backticks and * may wrap either side.
_WRAP = r"[\"'`*]*"
_IS = _WRAP + r"\s*[:=]" + _WRAP + r"\s*"
# After one of these names any value is a secret.
PASSWORD = re.compile(
    r"(?i)(?:password|passwd|pwd|secret(?:[_-]access)?(?:[_-]key)?|api[_-]?key"
    r"|access[_-]?key|private[_-]?key)" + _IS + r"(?=\S)"
)
# Environment variables only, so that "tests pass: 51" stays prose.
ENV_SECRET = re.compile(
    r"(?<![A-Za-z0-9_])(?=[A-Z0-9]*_)(?:[A-Z0-9]+_)*(?:PASS|SECRET)(?:_[A-Z0-9]+)*"
    + _IS
    + r"(?=\S)"
)
# After one of these, only a value that looks like a token is a secret.
TOKEN = re.compile(
    r"(?i)(?P<name>token|authorization)" + _IS + r"(?:(?:basic|bearer|token)\s+)?" + _WRAP
    + r"(?=\S)"
)
TOKEN_LENGTH = 16
TICKET = re.compile(r"[A-Z][A-Z0-9]*-\d+")
LINK = re.compile(r"\[[^\]]*\]\(https?://")
PUNCTUATION = "\"'`*<>()[].,;:!?"


def is_reference(rest: str) -> bool:
    """A URL or a ticket id is not a secret by itself; URLs have their own rules."""
    value = rest.split(maxsplit=1)[0].strip(PUNCTUATION)
    return bool(
        LINK.match(rest) or value.startswith(("http://", "https://")) or TICKET.fullmatch(value)
    )


def credential_rule(text: str) -> str | None:
    """The name of the rule the text breaks, if any."""
    for rule, pattern in CREDENTIALS:
        if pattern.search(text):
            return rule
    for pattern in (PASSWORD, ENV_SECRET):
        for match in pattern.finditer(text):
            if not is_reference(text[match.end() :]):
                return "password assignment"
    for match in TOKEN.finditer(text):
        rest = text[match.end() :]
        value = rest.split(maxsplit=1)[0].strip(PUNCTUATION)
        if len(value) >= TOKEN_LENGTH and not is_reference(rest):
            return (
                "token assignment" if match["name"].lower() == "token" else "authorization header"
            )
    return None


class Refused(Exception):
    """The request cannot be carried out safely; nothing was written."""


# --- Vault -------------------------------------------------------------------


def config_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    try:
        return Path(base).expanduser() / "daily-note" / "vault"
    except RuntimeError:
        raise Refused("XDG_CONFIG_HOME names a user that does not exist") from None


def note_name(fmt: str, day: date) -> str:
    """Render the Moment.js format Obsidian uses. Only YYYY, MM and DD."""
    escape = re.search(r"\[[^\]]*\]|[\[\]\\]", fmt)
    if escape:
        raise Refused(
            f"unsupported token '{escape[0]}' in the daily-notes format '{fmt}';"
            " only YYYY, MM and DD work"
        )
    values = {"YYYY": f"{day.year:04}", "MM": f"{day.month:02}", "DD": f"{day.day:02}"}
    seen = set()

    def render(match: re.Match) -> str:
        runs = [run[0] for run in re.finditer(r"(.)\1*", match[0])]
        if any(run not in values for run in runs):
            raise Refused(
                f"unsupported token '{match[0]}' in the daily-notes format '{fmt}';"
                " only YYYY, MM and DD work"
            )
        seen.update(runs)
        return "".join(values[run] for run in runs)

    name = re.sub(r"[A-Za-z]+", render, fmt)
    if seen != set(values):
        raise Refused(f"the daily-notes format '{fmt}' must contain YYYY, MM and DD")
    return name + ".md"


@dataclass(frozen=True, slots=True)
class Vault:
    root: Path
    folder: str
    fmt: str
    template_name: str

    @classmethod
    def load(cls) -> Self:
        config = config_file()
        setup = (
            "Set it with:\n  mkdir -p "
            f"{shlex.quote(str(config.parent))} && echo '/absolute/path/to/vault' > "
            f"{shlex.quote(str(config))}"
        )
        try:
            line = config.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            line = ""
        except UnicodeDecodeError:
            raise Refused(f"{config} is not UTF-8. {setup}") from None
        if not line:
            raise Refused(f"no vault configured. {setup}")
        try:
            root = Path(line).expanduser()
        except RuntimeError:
            raise Refused(f"{config} names a user that does not exist. {setup}") from None
        if "\n" in line or not root.is_absolute():
            raise Refused(f"{config} must hold one absolute path. {setup}")
        settings_file = root / ".obsidian" / "daily-notes.json"
        if not settings_file.is_file():
            raise Refused(f"no daily notes settings at {settings_file}. {setup}")
        try:
            settings = json.loads(settings_file.read_text(encoding="utf-8"))
        except ValueError:
            raise Refused(f"{settings_file} is not valid JSON") from None
        if not isinstance(settings, dict):
            raise Refused(f"{settings_file} is not a JSON object")
        values = [settings.get(key, "") for key in ("folder", "format", "template")]
        if not all(isinstance(value, str) for value in values):
            raise Refused(f"{settings_file}: folder, format and template must be text")
        folder, fmt, template = values
        return cls(root.resolve(), folder.strip("/"), fmt or "YYYY-MM-DD", template.strip("/"))

    def inside(self, relative: str | Path) -> Path:
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise Refused(f"{path} is outside the vault")
        return path

    def note_path(self, day: date) -> Path:
        return self.inside(Path(self.folder) / note_name(self.fmt, day))

    def template(self) -> bytes:
        name = self.template_name
        if not name:
            raise Refused("no template configured for daily notes; create the note in Obsidian")
        if not name.lower().endswith(".md"):
            name += ".md"
        path = self.inside(name)
        if not path.is_file():
            raise Refused(f"the daily note template {path} does not exist")
        data = path.read_bytes()
        if b"{{" in data or b"<%" in data:
            raise Refused(
                f"the template {path} has variables this script cannot fill in;"
                " create the note in Obsidian"
            )
        return data


# --- Parsing and inserting ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    end: bytes
    stop: int  # byte offset just past the line
    fenced: bool


def decode(data: bytes, path: Path) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{path} is not UTF-8") from None


def width(text: str) -> int:
    """The indent in columns."""
    text = text.expandtabs(4)
    return len(text) - len(text.lstrip())


def fence_opener(text: str) -> re.Match[str] | None:
    match = FENCE.match(text.expandtabs(4))
    if match and not (match["fence"][0] == "`" and "`" in match["info"]):
        return match
    return None


def parse(data: bytes, path: Path) -> tuple[list[Line], bool]:
    """Split into lines; also say whether a code fence is left open."""
    decode(data, path)
    lines = []
    fence, column = "", 0
    for number, match in enumerate(re.finditer(rb"[^\n]*\n|[^\n]+\Z", data), 1):
        raw = match[0]
        end = b"\r\n" if raw.endswith(b"\r\n") else b"\n" if raw.endswith(b"\n") else b""
        text = raw[: len(raw) - len(end)].decode("utf-8")
        if match.start() == 0:
            text = text.removeprefix("\ufeff")
        unclear = f"cannot tell where a code block ends at line {number} of {path}; fix it first"
        fenced = bool(fence)
        if fence:
            rest = text.expandtabs(4).lstrip(" ")
            indent = width(text)
            closes = rest.startswith(fence) and not rest.lstrip(fence[0]).strip()
            if closes and column <= indent <= column + 3:
                fence = ""
            elif rest and indent < column:
                # Here a list item ends, and Markdown would end the block with it.
                raise Refused(unclear)
        elif opened := fence_opener(text):
            if "[" in opened["markers"]:
                raise Refused(unclear)
            fence, column = opened["fence"], opened.start("fence")
            fenced = True
        lines.append(Line(text, end, match.end(), fenced))
    return lines, bool(fence)


def heading_indexes(lines: list[Line], name: str) -> list[int]:
    return [
        index
        for index, line in enumerate(lines)
        if not line.fenced and line.text.rstrip() == f"## {name}"
    ]


def section(lines: list[Line], name: str, path: Path) -> tuple[Line, list[Line]]:
    """The `## name` heading and the lines under it."""
    found = heading_indexes(lines, name)
    if not found:
        raise Refused(f"no `## {name}` heading in {path}")
    if len(found) > 1:
        raise Refused(f"more than one `## {name}` heading in {path}")
    start = found[0]
    stop = start + 1
    while stop < len(lines) and (lines[stop].fenced or not HEADING.match(lines[stop].text)):
        stop += 1
    return lines[start], lines[start + 1 : stop]


def is_paragraph(line: Line) -> bool:
    text = line.text
    return not (
        line.fenced
        or text[:1] in ("", " ", "\t", ">")
        or MARKER.match(text)
        or ANY_HEADING.match(text)
        or RULE.fullmatch(text)
    )


def is_rule(lines: list[Line], index: int) -> bool:
    line = lines[index]
    if line.fenced or not RULE.fullmatch(line.text):
        return False
    # `---` right under a paragraph underlines a heading instead.
    return not (UNDERLINE.fullmatch(line.text) and is_paragraph(lines[index - 1]))


def item_body(text: str) -> str:
    """A line without its list marker and checkbox, to compare two entries."""
    text = text.strip()
    marker = MARKER.match(text)
    if marker:
        text = text[marker.end() :]
        box = CHECKBOX.match(text)
        if box:
            text = text[box.end() :]
    return text.strip()


def clock_entries(texts: list[str]) -> list[tuple[int, int, str]]:
    matches = (CLOCK_ENTRY.match(text) for text in texts)
    return [(int(m[1]), int(m[2]), m[3].lower()) for m in matches if m]


def entry_trees(name: str, texts: list[str]) -> list[tuple[object, set[tuple[str, ...]]]]:
    """Each top-level entry, with the path to every sub-item under it."""
    if name == CLOCK_SECTION:
        return [(entry, set()) for entry in clock_entries(texts)]
    trees = []
    stack = []  # (indent, body) of the entry and the sub-items we are inside
    for text in texts:
        if not text.strip():
            continue
        if ANY_HEADING.match(text):
            stack.clear()
            continue
        indent, body = width(text), item_body(text)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if stack:
            trees[-1][1].add((*(parent for _, parent in stack[1:]), body))
        else:
            trees.append((body, set()))
        stack.append((indent, body))
    return trees


def insert(
    data: bytes, additions: dict[str, list[list[str]]], path: Path
) -> tuple[bytes, list[tuple[str, list[str]]], list[tuple[str, list[str]]]]:
    """Return the new bytes and the (section, entry) pairs added and skipped.

    An entry is a list of lines: one line, then its sub-items.
    """
    lines, unclosed = parse(data, path)
    added, skipped, blobs = [], [], []
    for name, wanted in additions.items():
        if not wanted:
            continue
        heading, body = section(lines, name, path)
        if unclosed and (body or [heading])[-1] is lines[-1]:
            raise Refused(f"`## {name}` ends inside an unclosed code fence in {path}")
        seen = entry_trees(name, [line.text for line in body if not line.fenced])
        new = []
        for entry in wanted:
            [(key, below)] = entry_trees(name, entry)
            if any(key == other and below <= under for other, under in seen):
                skipped.append((name, entry))
            else:
                seen.append((key, below))
                new.append(entry)
        if not new:
            continue
        added += [(name, entry) for entry in new]
        block = [heading, *body]
        at = len(block) - 1
        while at and (not block[at].text.strip() or is_rule(block, at)):
            at -= 1
        anchor = block[at]
        newline = anchor.end or (b"\r\n" if b"\r\n" in data else b"\n")
        blob = newline.join(text.encode("utf-8") for entry in new for text in entry)
        # Keep a missing final newline missing.
        blob = blob + newline if anchor.end else newline + blob
        # A blank line, or a clock time right above `---` would become a heading.
        if at + 1 < len(block) and is_rule(block, at + 1):
            blob += newline
        blobs.append((anchor.stop, blob))
    for offset, blob in sorted(blobs, reverse=True):
        data = data[:offset] + blob + data[offset:]
    return data, added, skipped


# --- Writing -----------------------------------------------------------------


@contextlib.contextmanager
def staged(folder: Path, data: bytes, mode: int) -> Iterator[Path]:
    """A hidden file next to the note, holding the new content."""
    handle, name = tempfile.mkstemp(dir=folder, prefix=".daily-note-", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        yield temp
    finally:
        temp.unlink(missing_ok=True)


def replace_note(path: Path, original: bytes, data: bytes) -> None:
    with staged(path.parent, data, path.stat().st_mode & 0o7777) as temp:
        try:
            current = path.read_bytes()
        except FileNotFoundError:
            current = None
        if current != original:
            raise Refused(
                f"{path} changed while it was being written; nothing was saved, run it again"
            )
        os.replace(temp, path)


def create_note(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    umask = os.umask(0)
    os.umask(umask)
    with staged(path.parent, data, 0o666 & ~umask) as temp:
        try:
            os.link(temp, path)  # unlike a rename, fails if the note now exists
        except FileExistsError:
            raise Refused(
                f"{path} appeared while it was being created; nothing was saved, run it again"
            ) from None


def read_note(vault: Vault, day: date) -> tuple[Path, bytes | None]:
    path = vault.note_path(day)
    try:
        return path, path.read_bytes()
    except FileNotFoundError:
        return path, None


def save(
    path: Path,
    original: bytes | None,
    base: bytes,
    additions: dict[str, list[list[str]]],
    dry_run: bool,
) -> None:
    data, added, skipped = insert(base, additions, path)
    would = "would " if dry_run else ""
    if added and not dry_run:
        if original is None:
            create_note(path, data)
        else:
            replace_note(path, original, data)
    print(f"note: {path}")
    if added and original is None:
        print("would create it from the template" if dry_run else "created from the template")
    for name, entry in added:
        verb = f"{would}add to" if dry_run else "added to"
        print(f"{verb} {name}: " + "\n".join(entry))
    for name, entry in skipped:
        print(f"already in {name}, skipped: {entry[0]}")
    if not added:
        print("nothing added")


# --- Commands ----------------------------------------------------------------


def parse_day(value: str | None, now: datetime) -> date:
    if value is None:
        return now.date()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise Refused("--date must be YYYY-MM-DD") from None


def cmd_clock(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    day = parse_day(args.date, now)
    if args.time is None:
        if day != now.date():
            raise Refused("give the time (HH:MM) when the date is not today")
        hour, minute = now.hour, now.minute
    else:
        match = TIME.fullmatch(args.time)
        if not match or int(match[1]) > 23 or int(match[2]) > 59:
            raise Refused("the time must be HH:MM, from 00:00 to 23:59")
        hour, minute = int(match[1]), int(match[2])
    path, original = read_note(vault, day)
    base = vault.template() if original is None else original
    lines, _ = parse(base, path)
    body = section(lines, CLOCK_SECTION, path)[1]
    entries = clock_entries([line.text for line in body if not line.fenced])
    if args.time is None and entries:
        last = sorted(entries, key=lambda entry: entry[:2])[-1]
        if last[2] == args.kind:
            print(f"note: {path}")
            print(f"already {args.kind} since {last[0]:02}:{last[1]:02}, nothing added")
            return
    text = f"{hour:02}:{minute:02} {args.kind}"
    save(path, original, base, {CLOCK_SECTION: [[text]]}, args.dry_run)
    if args.kind == "out" and not any(entry[2] == "in" for entry in entries):
        print(f"warning: no `in` recorded on {day}")


def power_log() -> str:
    """The macOS power log, or nothing where it cannot be read."""
    try:
        done = subprocess.run(
            ["/usr/bin/pmset", "-g", "log"], capture_output=True, timeout=30, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.decode(errors="replace")


def first_screen_on(log: str, now: datetime) -> tuple[int, int] | None:
    """The first time today the screen came on, from DAY_STARTS_AT up to now."""
    matches = (SCREEN_ON.match(line) for line in log.splitlines())
    times = [(int(m[2]), int(m[3])) for m in matches if m and m[1] == now.date().isoformat()]
    return min((t for t in times if (DAY_STARTS_AT, 0) <= t <= (now.hour, now.minute)), default=None)


def cmd_suggest_in(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    path, original = read_note(vault, now.date())
    if original is not None:
        body = section(parse(original, path)[0], CLOCK_SECTION, path)[1]
        if clock_entries([line.text for line in body if not line.fenced]):
            print("no suggestion: today already has a clock time")
            return
    found = first_screen_on(power_log(), now)
    if found is None:
        print("no suggestion: no screen-on time found for today")
        return
    print(f"first screen on: {found[0]:02}:{found[1]:02}")


def clean_line(value: object, label: str) -> tuple[str, str]:
    """Split into indent and text, both safe to insert. Errors never repeat the value."""
    if not isinstance(value, str):
        raise Refused(f"{label}: not text")
    rule = credential_rule(value)
    if rule:
        raise Refused(f"{label}: looks like a credential ({rule}); nothing was written")
    line = value.strip(" \t")
    if any(unicodedata.category(c) in ("Cc", "Cs") or c in "\u2028\u2029" for c in line):
        raise Refused(f"{label}: has a line break or a control character")
    body = item_body(line)
    if not body:
        raise Refused(f"{label}: empty")
    if body.startswith(("```", "~~~")) or fence_opener(line):
        raise Refused(f"{label}: has a code fence")
    return value[: len(value) - len(value.lstrip(" \t"))], line


def check_line(value: object, label: str) -> str:
    """A top-level line: its indent is dropped and a list marker added if needed."""
    _, line = clean_line(value, label)
    return line if MARKER.match(line) else f"- {line}"


def check_sub_item(value: object, label: str) -> str:
    """A line under another one, kept as it is."""
    indent, line = clean_line(value, label)
    if not indent or not MARKER.match(line):
        raise Refused(f"{label}: a sub-item must be an indented list item")
    return indent + line


def check_entry(value: object, label: str) -> list[str]:
    """One line, or a list: a line and then its sub-items."""
    if not isinstance(value, list):
        return [check_line(value, label)]
    if not value:
        raise Refused(f"{label}: empty")
    first, *rest = value
    return [check_line(first, label)] + [
        check_sub_item(item, f"{label} sub-item {number}") for number, item in enumerate(rest, 1)
    ]


def read_additions(raw: bytes) -> dict[str, list[list[str]]]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        if len({key for key, _ in pairs}) != len(pairs):
            raise Refused("stdin repeats a key")
        return dict(pairs)

    try:
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except ValueError:
        raise Refused("stdin is not valid UTF-8 JSON") from None
    allowed = ", ".join(ADD_SECTIONS)
    if not isinstance(payload, dict) or set(payload) - set(ADD_SECTIONS):
        raise Refused(f"stdin must be a JSON object with only these keys: {allowed}")
    additions = {}
    for name in ADD_SECTIONS:
        values = payload.get(name, [])
        if not isinstance(values, list):
            raise Refused(f"{name} must be a list of lines")
        additions[name] = [
            check_entry(value, f"{name} line {number}") for number, value in enumerate(values, 1)
        ]
    return additions


def cmd_add(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    day = parse_day(args.date, now)
    additions = read_additions(sys.stdin.buffer.read())
    path, original = read_note(vault, day)
    if not any(additions.values()):
        print("nothing to add")
        return
    base = vault.template() if original is None else original
    save(path, original, base, additions, args.dry_run)


def visible(body: list[Line]) -> list[str]:
    """The lines outside code fences, with comments blanked out."""
    text = "\n".join("" if line.fenced else line.text for line in body)
    return COMMENT.sub(lambda match: "\n" * match[0].count("\n"), text).split("\n")


def is_content(text: str) -> bool:
    """Not blank, a heading, a rule or an empty bullet."""
    return bool(
        text.strip()
        and not ANY_HEADING.match(text)
        and not RULE.fullmatch(text)
        and item_body(text)
    )


def has_entries(lines: list[Line], path: Path) -> bool:
    """Whether anything was written under Done, Doing or Blocked."""
    for name in WORK_SECTIONS:
        count = len(heading_indexes(lines, name))
        if count > 1:
            return True  # cannot tell: stop at this note, and report it
        if count:
            body = section(lines, name, path)[1]
            if any(line.fenced for line in body) or any(map(is_content, visible(body))):
                return True
    return False


def open_items(body: list[Line]) -> tuple[list[list[str]], int]:
    """List items not ticked or cancelled, each with its open sub-items.

    Also counts the lines left out because they are not list items. Sub-items
    of a closed item go with it.
    """
    entries, left_out = [], 0
    root = closed = None  # indent of the current entry, and of a closed item
    for text in visible(body):
        line = text.strip()
        if not line:
            continue
        if ANY_HEADING.match(text) or RULE.fullmatch(text):
            root = closed = None
            continue
        indent = width(text)
        if closed is not None and indent > closed:
            continue
        closed = None
        if not item_body(text):
            # An empty bullet ends the entry only when it is not one of its sub-items.
            if root is not None and indent <= root:
                root = None
            continue
        marker = MARKER.match(line)
        if not marker:
            left_out += 1
            continue
        box = CHECKBOX.match(line, marker.end())
        if box and box[1] in "xX-":
            closed = indent
        elif root is not None and indent > root:
            entries[-1].append(text.rstrip())
        else:
            root = indent
            entries.append([line])
    return entries, left_out


def carry_over(vault: Vault, today: date, done: set[str]) -> list[str]:
    """What `start` reports: the open items of the last note with any work in it."""
    for back in range(1, LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        path = vault.note_path(day)
        if path.is_file():
            lines, _ = parse(path.read_bytes(), path)
            if has_entries(lines, path):
                break
    else:
        return [
            "no earlier note with anything under Done, Doing or Blocked"
            f" in the last {LOOKBACK_DAYS} days"
        ]
    carried, notes, filtered = {}, [], 0
    for name in CARRY_SECTIONS:
        try:
            body = section(lines, name, path)[1]
        except Refused as error:
            notes.append(f"{name}: {error}")
            body = []
        entries, left_out = open_items(body)
        offered = [entry for entry in entries if item_body(entry[0]) not in done]
        filtered += len(entries) - len(offered)
        carried[name] = [entry[0] if len(entry) == 1 else entry for entry in offered]
        if left_out:
            notes.append(f"{name}: lines left out, not list items: {left_out}")
    if filtered:
        notes.append(f"already in today's Done, not listed: {filtered}")
    return [f"open items from {day} ({path}):", json.dumps(carried, ensure_ascii=False), *notes]


def cmd_start(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    today = now.date()
    path, original = read_note(vault, today)
    base = vault.template() if original is None else original
    lines, _ = parse(base, path)
    done = set()
    if len(heading_indexes(lines, "Done")) == 1:
        body = section(lines, "Done", path)[1]
        done = {item_body(text) for text in visible(body) if is_content(text)}
    # Read the earlier notes first, so a failure there writes nothing.
    report = carry_over(vault, today, done)
    if original is not None:
        status = "already there"
    elif args.dry_run:
        status = "would create it from the template"
    else:
        create_note(path, base)
        status = "created from the template"
    print("\n".join([f"note: {path}", status, *report]))


def cmd_show(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    path, original = read_note(vault, parse_day(args.date, now))
    print(f"note: {path}")
    if original is None:
        print("no note yet")
        return
    print(decode(original, path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Add lines to the Obsidian daily note.")
    commands = parser.add_subparsers(dest="command", required=True)

    clock = commands.add_parser("clock", help="add an in or out time")
    clock.add_argument("kind", choices=("in", "out"))
    clock.add_argument("time", nargs="?", help="HH:MM, default now")
    clock.set_defaults(run=cmd_clock)

    suggest = commands.add_parser("suggest-in", help="print when the screen first came on today")
    suggest.set_defaults(run=cmd_suggest_in)

    add = commands.add_parser("add", help="add lines given as JSON on stdin")
    add.set_defaults(run=cmd_add)

    start = commands.add_parser("start", help="create today's note and list open items")
    start.set_defaults(run=cmd_start)

    show = commands.add_parser("show", help="print a note")
    show.set_defaults(run=cmd_show)

    for command in (clock, add, show):
        command.add_argument("--date", help="YYYY-MM-DD, default today")
    for command in (clock, add, start):
        command.add_argument("--dry-run", action="store_true", help="write nothing")
    return parser


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.run(args, Vault.load(), now or datetime.now())
    except (Refused, OSError) as error:
        print(f"daily-note: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

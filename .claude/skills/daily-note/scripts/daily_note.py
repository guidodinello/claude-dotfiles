#!/usr/bin/env python3
"""Add lines to the Obsidian daily note. The only thing that writes to it.

Add only: existing bytes are never changed, reordered or deleted. New lines go
after the last non-blank line of their section, and a line already there is
skipped. Anything that cannot be decided stops the whole write.

The vault is named by one line in ${XDG_CONFIG_HOME:-~/.config}/daily-note/vault.
The folder, file name format and template come from the vault's
.obsidian/daily-notes.json.

Known limits: an edit saved between the last check and the replace is lost (the
window is tiny), and text still unsaved in Obsidian's editor is invisible here.

Usage:
    daily_note.py clock in|out [HH:MM] [--date D] [--dry-run]
    daily_note.py add [--date D] [--dry-run]      # JSON on stdin
    daily_note.py start [--dry-run]
    daily_note.py show [--date D]
"""

import argparse
import contextlib
import json
import os
import re
import shlex
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Self

CLOCK_SECTION = "In/Out"
ADD_SECTIONS = ("Done", "Doing", "Blocked", "Links")
CARRY_SECTIONS = ("Doing", "Blocked")
LOOKBACK_DAYS = 366

HEADING = re.compile(r" {0,3}#{1,2}(?:\s|$)")
ANY_HEADING = re.compile(r"\s*#{1,6}(?:\s|$)")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
MARKER = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?:\s+|$)")
CHECKBOX = re.compile(r"\[(.)\](?:\s+|$)")
CLOCK_ENTRY = re.compile(
    r"\s*(?:[-*+]\s+)?(\d{1,2}):(\d{2})\s+(in|out)\b", re.IGNORECASE
)
TIME = re.compile(r"(\d{1,2}):(\d{2})")

# A match refuses the line. No entropy rule: it would refuse commit SHAs and
# document links.
_START = r"(?<![A-Za-z0-9_-])"
_SECRET_NAME = (
    r"(?:password|passwd|pwd|secret(?:[_-]access)?(?:[_-]key)?|token"
    r"|api[_-]?key|access[_-]?key|private[_-]?key)"
)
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
        ("JWT", r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]*"),
        ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY"),
        ("URL with a password", r"(?i)[a-z][a-z0-9+.-]*://[^\s/?#@:]*:[^\s/?#@]+@"),
        # A token is often the whole user part, with no password.
        ("URL with user info", r"(?i)https?://[^\s/?#@]+@"),
        (
            "authorization header",
            r"(?i)\bbearer\s+(?=[A-Za-z._~+/=-]*\d)[\w.~+/=-]{16,}"
            r"|authorization[\"']?\s*[:=]\s*[\"']?(?:basic|bearer|token)\s+\S{8,}",
        ),
        (
            "signed or token URL",
            r"(?i)[?&#](?:x-amz-(?:signature|credential|security-token)"
            r"|x-goog-(?:signature|credential)|signature|sig|token|access_token"
            r"|refresh_token|id_token|auth_token|session_token|auth|jwt|api_?key"
            r"|client_secret|secret|password|passwd|pwd)=[^&\s]",
        ),
        ("password assignment", rf"(?i){_SECRET_NAME}[\"']?\s*=\s*[\"']?[^\s\"'=]{{3,}}"),
        # With a colon, ask for a digit so prose such as "token: refresh" passes.
        ("password assignment", rf"(?i){_SECRET_NAME}[\"']?\s*:\s*[\"']?(?=\S*\d)\S{{6,}}"),
    )
)


class Refused(Exception):
    """The request cannot be carried out safely; nothing was written."""


# --- Vault -------------------------------------------------------------------


def config_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "daily-note" / "vault"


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
        if not line:
            raise Refused(f"no vault configured. {setup}")
        root = Path(line).expanduser()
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


def parse(data: bytes, path: Path) -> tuple[list[Line], bool]:
    """Split into lines; also say whether a code fence is left open."""
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{path} is not UTF-8") from None
    lines = []
    fence = ""
    for match in re.finditer(rb"[^\n]*\n|[^\n]+\Z", data):
        raw = match[0]
        end = b"\r\n" if raw.endswith(b"\r\n") else b"\n" if raw.endswith(b"\n") else b""
        text = raw[: len(raw) - len(end)].decode("utf-8")
        if match.start() == 0:
            text = text.removeprefix("\ufeff")
        opened = FENCE.match(text)
        fenced = bool(fence)
        if fence:
            if opened and opened[1].startswith(fence) and not opened[2].strip():
                fence = ""
        elif opened and not (opened[1][0] == "`" and "`" in opened[2]):
            fence = opened[1]
            fenced = True
        lines.append(Line(text, end, match.end(), fenced))
    return lines, bool(fence)


def section(lines: list[Line], name: str, path: Path) -> tuple[Line, list[Line]]:
    """The `## name` heading and the lines under it."""
    found = [
        index
        for index, line in enumerate(lines)
        if not line.fenced and line.text.rstrip() == f"## {name}"
    ]
    if not found:
        raise Refused(f"no `## {name}` heading in {path}")
    if len(found) > 1:
        raise Refused(f"more than one `## {name}` heading in {path}")
    start = found[0]
    stop = start + 1
    while stop < len(lines) and (lines[stop].fenced or not HEADING.match(lines[stop].text)):
        stop += 1
    return lines[start], lines[start + 1 : stop]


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


def clock_entries(body: list[Line]) -> list[tuple[int, int, str]]:
    matches = (CLOCK_ENTRY.match(line.text) for line in body if not line.fenced)
    return [(int(m[1]), int(m[2]), m[3].lower()) for m in matches if m]


def entry_keys(name: str, texts: list[str]) -> list[object]:
    if name != CLOCK_SECTION:
        return [item_body(text) for text in texts]
    matches = [CLOCK_ENTRY.match(text) for text in texts]
    return [
        (int(m[1]), int(m[2]), m[3].lower()) if m else text.strip()
        for m, text in zip(matches, texts)
    ]


def insert(
    data: bytes, additions: dict[str, list[str]], path: Path
) -> tuple[bytes, list[tuple[str, str]], list[tuple[str, str]]]:
    """Return the new bytes and the (section, line) pairs added and skipped."""
    lines, unclosed = parse(data, path)
    added, skipped, blobs = [], [], []
    for name, wanted in additions.items():
        if not wanted:
            continue
        heading, body = section(lines, name, path)
        if unclosed and (body or [heading])[-1] is lines[-1]:
            raise Refused(f"`## {name}` ends inside an unclosed code fence in {path}")
        seen = set(entry_keys(name, [line.text for line in body]))
        new = []
        for text, key in zip(wanted, entry_keys(name, wanted)):
            if key in seen:
                skipped.append((name, text))
            else:
                seen.add(key)
                new.append(text)
        if not new:
            continue
        added += [(name, text) for text in new]
        anchor = next((line for line in reversed(body) if line.text.strip()), heading)
        newline = anchor.end or (b"\r\n" if b"\r\n" in data else b"\n")
        blob = newline.join(text.encode("utf-8") for text in new)
        # Keep a missing final newline missing.
        blob = blob + newline if anchor.end else newline + blob
        blobs.append((anchor.stop, blob))
    for offset, blob in sorted(blobs, reverse=True):
        data = data[:offset] + blob + data[offset:]
    return data, added, skipped


# --- Writing -----------------------------------------------------------------


@contextlib.contextmanager
def staged(folder: Path, data: bytes, mode: int):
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
    additions: dict[str, list[str]],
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
    for name, text in added:
        print(f"{would}add to {name}: {text}" if dry_run else f"added to {name}: {text}")
    for name, text in skipped:
        print(f"already in {name}, skipped: {text}")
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
    entries = clock_entries(section(lines, CLOCK_SECTION, path)[1])
    if args.time is None and entries:
        last = sorted(entries, key=lambda entry: entry[:2])[-1]
        if last[2] == args.kind:
            print(f"note: {path}")
            print(f"already {args.kind} since {last[0]:02}:{last[1]:02}, nothing added")
            return
    text = f"{hour:02}:{minute:02} {args.kind}"
    save(path, original, base, {CLOCK_SECTION: [text]}, args.dry_run)
    if args.kind == "out" and not any(entry[2] == "in" for entry in entries):
        print(f"warning: no `in` recorded on {day}")


def check_line(value: object, label: str) -> str:
    """Return the line ready to insert. Errors never repeat the value."""
    if not isinstance(value, str):
        raise Refused(f"{label}: not text")
    for rule, pattern in CREDENTIALS:
        if pattern.search(value):
            raise Refused(f"{label}: looks like a credential ({rule}); nothing was written")
    line = value.strip(" \t")
    if any(unicodedata.category(c) in ("Cc", "Cs") or c in "\u2028\u2029" for c in line):
        raise Refused(f"{label}: has a line break or a control character")
    body = item_body(line)
    if not body:
        raise Refused(f"{label}: empty")
    if body.startswith(("```", "~~~")):
        raise Refused(f"{label}: has a code fence")
    return line if MARKER.match(line) else f"- {line}"


def read_additions(raw: bytes) -> dict[str, list[str]]:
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
            check_line(value, f"{name} line {number}") for number, value in enumerate(values, 1)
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


def open_items(body: list[Line]) -> list[str]:
    """List items not ticked or cancelled; sub-items of a closed one go with it."""
    items = []
    closed_indent = None
    for line in body:
        text = line.text.strip()
        if line.fenced or not text:
            continue
        indent = len(line.text) - len(line.text.lstrip())
        if closed_indent is not None and indent > closed_indent:
            continue
        closed_indent = None
        if ANY_HEADING.match(text) or not item_body(text):
            continue
        marker = MARKER.match(text)
        box = CHECKBOX.match(text, marker.end()) if marker else None
        if box and box[1] in "xX-":
            closed_indent = indent
            continue
        items.append(line.text.rstrip())
    return items


def cmd_start(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    today = now.date()
    path, original = read_note(vault, today)
    print(f"note: {path}")
    if original is None:
        template = vault.template()
        parse(template, path)
        if args.dry_run:
            print("would create it from the template")
        else:
            create_note(path, template)
            print("created from the template")
    else:
        print("already there")
    for back in range(1, LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        earlier = vault.note_path(day)
        if earlier.is_file():
            break
    else:
        print(f"no earlier note in the last {LOOKBACK_DAYS} days")
        return
    print(f"open items from {day} ({earlier}):")
    lines, _ = parse(earlier.read_bytes(), earlier)
    for name in CARRY_SECTIONS:
        try:
            items = open_items(section(lines, name, earlier)[1])
        except Refused as error:
            print(f"{name}: {error}")
            continue
        print(f"{name}:" if items else f"{name}: none")
        for item in items:
            print(f"  {item}")


def cmd_show(args: argparse.Namespace, vault: Vault, now: datetime) -> None:
    path, original = read_note(vault, parse_day(args.date, now))
    print(f"note: {path}")
    if original is None:
        print("no note yet")
        return
    parse(original, path)
    print(original.decode("utf-8"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Add lines to the Obsidian daily note.")
    commands = parser.add_subparsers(dest="command", required=True)

    clock = commands.add_parser("clock", help="add an in or out time")
    clock.add_argument("kind", choices=("in", "out"))
    clock.add_argument("time", nargs="?", help="HH:MM, default now")
    clock.set_defaults(run=cmd_clock)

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

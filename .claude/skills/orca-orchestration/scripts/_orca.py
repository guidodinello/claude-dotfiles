"""The one place in this skill that talks to an Orca terminal: call the `orca` CLI, type into
a Claude Code prompt or plan menu the way it needs it, and read back what a terminal shows.

wlaunch.py and wsend.py import it, and fb.sh and tread.sh run it:

  _orca.py feedback <handle> "<text>"   see fb.sh
  _orca.py tail <handle> [lines]        see tread.sh

in-worktree's worker_plan.py imports the plan-menu reading (parse_menu, find_option,
ends_with_menu, REVISE_LABEL).

The binary is `$ORCA_BIN` (default `orca`) so tests can point it at a fake.
"""
import json
import os
import re
import subprocess
import sys
import time

MAX_LINE = 400
SETTLE_SECS = float(os.environ.get("WSEND_SETTLE_SECS", 1))

TAIL_LINES = 60
MIN_READ = 120
MAX_READ = 2000  # orca's cap for --limit
SPINNER = re.compile(r"^[·✢✳✶✻✽*]\s*\S+…")

MENU_PROMPT = "Would you like to proceed?"
REVISE_LABEL = "Tell Claude what to change"
MENU_LINE = re.compile(r"^\s*(?:❯\s*)?(\d)\.\s+(.+?)\s*$")
# The line Claude Code draws under the plan menu's options. It can be cut short (no "esc to
# cancel") or, in a narrow terminal, wrapped. Both at once is refused: with no end marker the
# second line could be anything, a live prompt under quoted text included.
FOOTER_START = "ctrl+g to edit"
FOOTER_END = "esc to cancel"


class OrcaError(Exception):
    """An orca call failed, or answered with something that is not the expected JSON."""


def orca(*args: str) -> dict:
    """Run `orca <args> --json` and return its `result` object. Raises OrcaError on failure."""
    cmd = [os.environ.get("ORCA_BIN", "orca"), *args, "--json"]
    label = " ".join(args[:2])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        raise OrcaError(f"orca {label}: cannot run {cmd[0]}: {exc.strerror}") from None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        detail = (proc.stderr or proc.stdout).strip()
        raise OrcaError(f"orca {label}: exit {proc.returncode}, no JSON: {detail}") from None
    if proc.returncode != 0 or not data.get("ok"):
        raise OrcaError(f"orca {label}: {data.get('error') or proc.stderr.strip() or data}")
    return data.get("result") or {}


def refuse_unsendable(text: str) -> None:
    """Raise ValueError for text that `orca terminal send` cannot deliver as typed."""
    if "\n" in text or "\r" in text or len(text) > MAX_LINE:
        raise ValueError(
            f"one line of at most {MAX_LINE} chars only: orca terminal send truncates long "
            "text. Write it to <worktree>/.orchestrator-answers.md and send a pointer to it"
        )
    if not text.strip():
        raise ValueError("empty text: there is nothing to send")
    if text.startswith("--"):
        raise ValueError("text starting with -- is read by orca as a flag: reword it")


def send_text(handle: str, text: str) -> None:
    """Type `text` as it is, without Enter."""
    orca("terminal", "send", "--terminal", handle, "--text", text)


def press_enter(handle: str) -> None:
    """A bare Enter. `--text ""` with it is refused, so no --text at all."""
    orca("terminal", "send", "--terminal", handle, "--enter")


def send_line(handle: str, text: str) -> None:
    """Type `text` without Enter, let the prompt settle, then press a bare Enter."""
    refuse_unsendable(text)
    send_text(handle, text)
    time.sleep(SETTLE_SECS)
    press_enter(handle)


def send_menu_choice(handle: str, number: int | str) -> None:
    """A menu takes the bare option number, no Enter."""
    send_text(handle, str(number))


def read_terminal(handle: str, *flags: str) -> dict:
    return orca("terminal", "read", "--terminal", handle, *flags).get("terminal") or {}


def parse_menu(screen: str) -> dict[str, str] | None:
    """Option label -> its number, for the last plan menu on screen; None if none shows."""
    lines = screen.splitlines()
    starts = [i for i, line in enumerate(lines) if MENU_PROMPT in line]
    if not starts:
        return None
    menu: dict[str, str] = {}
    for line in lines[starts[-1] + 1 :]:
        match = MENU_LINE.match(line)
        if match:
            menu[match.group(2)] = match.group(1)
        elif menu and line.strip() and not line.startswith(" " * 6):
            break  # past the options; indented hint lines under an option are skipped
    return menu or None


def find_option(menu: dict[str, str], label: str) -> str | None:
    """The number of the option whose text starts with `label`. Numbers differ between menus."""
    return next((number for text, number in menu.items() if text.startswith(label)), None)


def ends_with_menu(screen: str) -> bool:
    """True when the screen ends with the plan menu parse_menu read: one menu (one cursor,
    numbers going up) with nothing but its footer under it. A menu quoted as text, with a
    live prompt under it, fails this."""
    lines = screen.splitlines()
    header = max(i for i, line in enumerate(lines) if MENU_PROMPT in line)
    options: list[str] = []
    footer: list[str] = []
    for line in lines[header + 1 :]:
        if not line.strip():
            continue
        if not footer and (MENU_LINE.match(line) or (options and line.startswith(" " * 6))):
            options.append(line)
        else:
            footer.append(line.strip())
    numbers = [int(match[1]) for line in options if (match := MENU_LINE.match(line))]
    cursors = sum(line.lstrip().startswith("❯") for line in options)
    if cursors != 1 or numbers != sorted(set(numbers)):
        return False
    match footer:
        case []:
            return True
        case [only]:
            return only.startswith(FOOTER_START) or only.endswith(FOOTER_END)
        case [first, wrap]:
            return (
                first.startswith(FOOTER_START)
                and FOOTER_END not in first
                and f"{first} {wrap}".endswith(FOOTER_END)  # the wrap may split the marker
            )
    return False


def plan_menu_revise_number(handle: str) -> str:
    """The number of "Tell Claude what to change" on the plan menu that is on screen now.

    Raises ValueError when that cannot be told: a permission prompt or a question also
    takes a bare number, so nothing may be typed unless the menu was seen.
    """
    read = read_terminal(handle, "--screen")
    if read.get("source") != "screen":
        raise ValueError(f"no rendered screen for {handle}, so the plan menu cannot be checked")
    screen = "\n".join(read.get("tail") or [])
    menu = parse_menu(screen)
    if menu is None:
        raise ValueError(f"no plan menu on {handle} (a question or a permission prompt?)")
    if not ends_with_menu(screen):
        raise ValueError(
            f"the plan menu on {handle} is not the last thing on screen: it may be quoted "
            "text above another prompt. Read the screen with tread.sh"
        )
    number = find_option(menu, REVISE_LABEL)
    if number is None:
        raise ValueError(f"the plan menu has no option {REVISE_LABEL!r}: {list(menu)}")
    return number


def send_feedback(handle: str, text: str) -> None:
    """Pick "Tell Claude what to change" on the plan menu, type `text` and submit it."""
    refuse_unsendable(text)
    number = plan_menu_revise_number(handle)
    reached = "nothing was sent"
    try:
        send_menu_choice(handle, number)
        reached = f"option {number} was picked, the text was not typed"
        time.sleep(SETTLE_SECS)
        send_text(handle, text)
        reached = "the text is typed but not submitted"
        time.sleep(SETTLE_SECS)
        press_enter(handle)
    except OrcaError as exc:
        raise OrcaError(f"{exc} ({reached})") from None


def read_tail(handle: str, lines: int) -> tuple[list[str], bool]:
    """(the last `lines` non-blank lines of a terminal, whether it has a rendered screen).

    A plain read answers `source: screen` with the rendered screen when a program draws its
    own (Claude Code, less), and `source: stream` with the accumulated output otherwise,
    including the unfinished last line, which a --cursor read drops.
    """
    limit = min(max(lines * 4, MIN_READ), MAX_READ)
    read = read_terminal(handle, "--limit", str(limit))
    tail = [line.rstrip() for line in read.get("tail") or [] if line.strip()]
    if read.get("source") == "screen":
        return tail[-lines:], True
    tail = [line for line in tail if not SPINNER.match(line.strip())]
    try:
        has_screen = read_terminal(handle, "--screen").get("source") == "screen"
    except OrcaError:
        has_screen = False  # a host older than --screen refuses the flag
    return tail[-lines:], has_screen


def main(argv: list[str] | None = None) -> int:
    """Behind fb.sh and tread.sh. No argparse: it would take a text starting with "-" as a
    flag. Exit: 0 done, 1 orca failed, 2 refused or bad usage."""
    argv = sys.argv[1:] if argv is None else argv
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    script = {"feedback": "fb", "tail": "tread"}.get(command)
    try:
        if command == "feedback" and len(args) == 2:
            send_feedback(*args)
            print("sent", args[0])
            return 0
        if command == "tail" and len(args) in (1, 2):
            lines = args[1] if len(args) == 2 else str(TAIL_LINES)
            if not (lines.isascii() and lines.isdigit() and int(lines) > 0):
                raise ValueError(f"lines must be a positive integer, got {lines!r}")
            tail, has_screen = read_tail(args[0], int(lines))
            if tail:
                print("\n".join(tail))
            if not has_screen:
                print(
                    "tread: no rendered screen, so a program that draws its own may show "
                    "only its shell line",
                    file=sys.stderr,
                )
            return 0
    except ValueError as exc:
        print(f"{script}: {exc}", file=sys.stderr)
        return 2
    except OrcaError as exc:
        print(f"{script}: {exc}", file=sys.stderr)
        return 1
    print('usage: fb.sh <handle> "<text>"\n       tread.sh <handle> [lines]', file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

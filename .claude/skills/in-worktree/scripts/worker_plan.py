#!/usr/bin/env python3
"""Plan gate for a herdr worker started with `spawn_worker.py --permission-mode plan`.

usage: worker_plan.py show SLUG
       worker_plan.py approve SLUG --sha SHA
       worker_plan.py revise SLUG --sha SHA (TEXT | --file FILE)

A worker in plan mode stops at Claude Code's "Would you like to proceed?" menu, and
herdr reports it as `blocked` (watch.py prints `AGENT SLUG working->blocked`). Then:

  show     print the worker's latest plan, read from its transcript, and its sha
  approve  pick "Yes, and use auto mode": the worker codes the plan in auto mode
  revise   pick "Tell Claude what to change" and send the feedback; the worker
           re-plans and stops at the menu again (show it again: the sha changes)

approve and revise take the sha that `show` printed and refuse when the latest plan
differs, so a plan is never approved unread. Both refuse unless the plan menu is on
screen: `blocked` also covers questions and permission prompts. They pick the option
by its text, because the numbers change between menus (after a revision the menu has
no option 2). "Yes, manually approve edits" is never picked: it would stall the worker
on prompts the orchestrator does not answer.

Feedback of one line up to 400 characters is typed into the menu. Longer feedback is
written to <worktree git dir>/worker-feedback.md (inside .git, so never committed)
and the worker is told to read that file.

The transcript is found from the worker's cwd (herdr agent get) under
$CLAUDE_CONFIG_DIR (or --config-dir), the same directory spawn_worker.py gives it.

Exit codes: 0 done, 2 refused (no plan menu, no plan, sha mismatch), 3 herdr missing,
1 any other failure.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

EXIT_REFUSED = 2
EXIT_MISSING_TOOL = 3
MAX_INLINE = 400
MENU_PROMPT = "Would you like to proceed?"
APPROVE_LABEL = "Yes, and use auto mode"
REVISE_LABEL = "Tell Claude what to change"
MENU_LINE = re.compile(r"^\s*(?:❯\s*)?(\d)\.\s+(.+?)\s*$")

_TRANSCRIPT = (
    Path(__file__).resolve().parents[2]
    / "orca-orchestration"
    / "scripts"
    / "_transcript.py"
)


class GateError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def load_transcript_helpers() -> Any:
    spec = importlib.util.spec_from_file_location("_transcript", _TRANSCRIPT)
    if spec is None or spec.loader is None:
        raise GateError(f"cannot load {_TRANSCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GateError(f"{cmd[0]} is not installed", EXIT_MISSING_TOOL) from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise GateError(f"{' '.join(cmd[:3])} failed ({proc.returncode}): {detail}")
    return proc.stdout


def plan_sha(plan: str) -> str:
    return hashlib.sha256(plan.encode("utf-8")).hexdigest()[:12]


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


def option_number(menu: dict[str, str], label: str) -> str:
    for text, number in menu.items():
        if text.startswith(label):
            return number
    raise GateError(f"the plan menu has no option {label!r}: {list(menu)}", EXIT_REFUSED)


def feedback_route(text: str) -> str:
    """'inline' when the text can be typed into the menu, else 'file'."""
    return "inline" if "\n" not in text.strip() and len(text.strip()) <= MAX_INLINE else "file"


def agent(slug: str) -> dict[str, Any]:
    return json.loads(run(["herdr", "agent", "get", slug]))["result"]["agent"]


def screen(slug: str) -> str:
    # A blocked agent's scrollback cannot be read (herdr: agent_not_idle); the menu is
    # on the visible screen anyway.
    return run(["herdr", "agent", "read", slug, "--source", "visible"])


def current_plan(cwd: str, config_dir: str | None) -> str:
    if config_dir:
        os.environ["CLAUDE_CONFIG_DIR"] = config_dir
    tx = load_transcript_helpers()
    project = tx.resolve(cwd)
    transcript = tx.latest(project) if project else None
    plan = tx.latest_plan(transcript) if transcript else None
    if not plan:
        raise GateError(f"no plan in the transcript for {cwd}", EXIT_REFUSED)
    return plan


def gate(slug: str, config_dir: str | None) -> tuple[dict[str, Any], dict[str, str], str]:
    info = agent(slug)
    if info.get("agent_status") != "blocked":
        raise GateError(
            f"agent {slug} is {info.get('agent_status')}, not blocked at the plan menu",
            EXIT_REFUSED,
        )
    menu = parse_menu(screen(slug))
    if menu is None:
        raise GateError(
            f"agent {slug} is blocked, but not at the plan menu (a question or a "
            f"permission prompt?): read it with herdr agent read {slug}",
            EXIT_REFUSED,
        )
    return info, menu, current_plan(str(info["cwd"]), config_dir)


def check_sha(plan: str, sha: str) -> None:
    if plan_sha(plan) != sha:
        raise GateError(
            f"the latest plan is {plan_sha(plan)}, not {sha}: run show again and read it",
            EXIT_REFUSED,
        )


def wait_unblocked(slug: str, seconds: float = 20.0) -> str:
    deadline = time.monotonic() + seconds
    status = "blocked"
    while time.monotonic() < deadline:
        status = str(agent(slug).get("agent_status"))
        if status != "blocked":
            return status
        time.sleep(1)
    raise GateError(f"agent {slug} is still blocked after {seconds:.0f}s: read its pane")


def feedback_file(cwd: str) -> Path:
    git_dir = subprocess.run(
        ["git", "-C", cwd, "rev-parse", "--absolute-git-dir"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return Path(git_dir) / "worker-feedback.md"


def cmd_show(args: argparse.Namespace) -> int:
    _info, _menu, plan = gate(args.slug, args.config_dir)
    print(plan)
    print(f"\nplan-sha: {plan_sha(plan)}")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    _info, menu, plan = gate(args.slug, args.config_dir)
    check_sha(plan, args.sha)
    run(["herdr", "agent", "send-keys", args.slug, option_number(menu, APPROVE_LABEL)])
    status = wait_unblocked(args.slug)
    print(f"approved plan {args.sha}; agent {args.slug} is {status}, coding in auto mode")
    return 0


def cmd_revise(args: argparse.Namespace) -> int:
    info, menu, plan = gate(args.slug, args.config_dir)
    check_sha(plan, args.sha)
    text = Path(args.file).read_text(encoding="utf-8") if args.file else args.text
    if not text or not text.strip():
        raise GateError("empty feedback", EXIT_REFUSED)
    if feedback_route(text) == "inline":
        line = text.strip()
    else:
        path = feedback_file(str(info["cwd"]))
        path.write_text(text, encoding="utf-8")
        line = f"Read my feedback on the plan in {path} and revise the plan."
    run(["herdr", "agent", "send-keys", args.slug, option_number(menu, REVISE_LABEL)])
    time.sleep(1)
    run(["herdr", "pane", "send-text", str(info["pane_id"]), line])
    time.sleep(1)
    run(["herdr", "agent", "send-keys", args.slug, "enter"])
    status = wait_unblocked(args.slug)
    print(f"sent feedback on plan {args.sha}; agent {args.slug} is {status}, re-planning")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--config-dir", help="the worker's CLAUDE_CONFIG_DIR (default: $CLAUDE_CONFIG_DIR)")
    sub = ap.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="print the pending plan and its sha")
    show.add_argument("slug")
    show.set_defaults(fn=cmd_show)
    approve = sub.add_parser("approve", help="approve the plan you read")
    approve.add_argument("slug")
    approve.add_argument("--sha", required=True)
    approve.set_defaults(fn=cmd_approve)
    revise = sub.add_parser("revise", help="send feedback; the worker re-plans")
    revise.add_argument("slug")
    revise.add_argument("--sha", required=True)
    group = revise.add_mutually_exclusive_group(required=True)
    group.add_argument("text", nargs="?")
    group.add_argument("--file")
    revise.set_defaults(fn=cmd_revise)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except GateError as exc:
        print(f"FATAL {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())

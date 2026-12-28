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
differs, so a plan is never approved unread. All three refuse unless the plan menu is
the last thing on screen: `blocked` also covers questions and permission prompts, and
a plan menu can show as quoted text above one. They pick the option
by its text, because the numbers change between menus (after a revision the menu has
no option 2). "Yes, manually approve edits" is never picked: it would stall the worker
on prompts the orchestrator does not answer.

Feedback of one line up to 400 characters is typed into the menu. Longer feedback is
written to <worktree git dir>/worker-feedback.md (inside .git, so never committed)
and the worker is told to read that file.

The transcript is found from the worker's cwd (herdr agent get) under
$CLAUDE_CONFIG_DIR (or --config-dir), the same directory spawn_worker.py gives it.

Exit codes: 0 done, 2 refused (no live plan menu, no plan, sha mismatch), 3 herdr missing,
1 any other failure.
"""

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

EXIT_REFUSED = 2
EXIT_MISSING_TOOL = 3
MAX_INLINE = 400
APPROVE_LABEL = "Yes, and use auto mode"

_ORCA_SCRIPTS = Path(__file__).resolve().parents[2] / "orca-orchestration" / "scripts"


class GateError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def load_orca_helpers(name: str) -> Any:
    """A module of the orca-orchestration skill, which owns the transcript and menu reading."""
    path = _ORCA_SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise GateError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_orca = load_orca_helpers("_orca")
_tx = load_orca_helpers("_transcript")
parse_menu = _orca.parse_menu
ends_with_menu = _orca.ends_with_menu
REVISE_LABEL = _orca.REVISE_LABEL
plan_sha = _tx.plan_sha


def run(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GateError(f"{cmd[0]} is not installed", EXIT_MISSING_TOOL) from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise GateError(f"{' '.join(cmd[:3])} failed ({proc.returncode}): {detail}")
    return proc.stdout


def option_number(menu: dict[str, str], label: str) -> str:
    number = _orca.find_option(menu, label)
    if number is None:
        raise GateError(f"the plan menu has no option {label!r}: {list(menu)}", EXIT_REFUSED)
    return number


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
    project = _tx.resolve(cwd)
    transcript = _tx.latest(project) if project else None
    try:
        plan = _tx.latest_plan(transcript) if transcript else None
    except _tx.PlanRefused as exc:
        raise GateError(str(exc), EXIT_REFUSED) from None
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
    text = screen(slug)
    read_screen = f"herdr agent read {slug} --source visible"
    menu = parse_menu(text)
    if menu is None:
        raise GateError(
            f"agent {slug} is blocked, but not at the plan menu (a question or a "
            f"permission prompt?): read it with {read_screen}",
            EXIT_REFUSED,
        )
    if not ends_with_menu(text):
        raise GateError(
            f"the plan menu of agent {slug} is not the last thing on screen: it may be "
            f"quoted text above another prompt. No key was sent. Read the screen with "
            f"{read_screen}. If the plan menu is the live prompt, widen the pane and try "
            f"again, or answer it by hand in the worker's pane (herdr agent attach {slug}): "
            f"read the whole plan first (in the pane, or the plan file its footer names), "
            f'then pick "{APPROVE_LABEL}" or "{REVISE_LABEL}"',
            EXIT_REFUSED,
        )
    return info, menu, current_plan(str(info["cwd"]), config_dir)


def check_sha(plan: str, sha: str) -> None:
    if plan_sha(plan) != sha:
        # Not the pending sha: it could be pasted back without reading the plan.
        raise GateError(
            f"the latest plan is not the one you read (--sha {sha}): it changed, or the "
            "sha is mistyped. Run show again and read it",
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

#!/usr/bin/env python3
"""Launch one implementer session (a "worker") in an Orca worktree.

usage: wlaunch.py create --repo <selector> --name <worktree-name> --base <ref> --branch <branch>
                         [--comment <text>]
       wlaunch.py code <worktree> --title <tab-title> --sha <plan-sha> [--planner <handle>] [--prompt <text>]
                       [--deep | --command <cmd>]
       wlaunch.py start <worktree> --title <tab-title> [--prompt <text>] [--deep | --command <cmd>]

Two steps, because make-brief.py writes <worktree>/.task-brief.md in between:

  create  orca worktree create (no parent, with the final branch name), prints
          {"worktree": ..., "branch": ...}
  start   needs <worktree>/.task-brief.md. Opens a terminal running Claude Code in plan
          mode, waits until the TUI shows "plan mode on", then sends the one-line prompt.
          Prints {"worktree": ..., "handle": ...} for ids.json.
  code    After the orchestrator read and accepted the plan: saves the pending plan, the
          same text wplan.py prints, to <worktree>/.task-plan.md, starts a fresh coder
          session in auto mode on it, and closes the planner terminal once the coder is
          up. `--sha` is the plan-sha wplan.py printed with the plan you read. Refuses,
          starting nothing, when it is missing, the pending plan is another one, no plan is
          pending, there is no plan text, or the plan file is outside <config>/plans/.
          The planner's plan is never approved in its own session, because approving there
          starts coding on the planner's model and effort.
          Prints {"worktree": ..., "handle": ...}.

`--deep` launches the stronger variant of that phase (DEEP_PLAN_COMMAND, DEEP_CODE_COMMAND), for hard
tasks or spare quota.

`start` never sends the prompt before "plan mode on" shows, or it would land in the shell.
If the command is still typed at the shell prompt (a slow nvm hook leaves it there), it
presses Enter once and waits again, then fails with the terminal left open for inspection.
"""
import argparse
import importlib.util
import json
import subprocess
import os
import sys
import time

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location(
    "_orca", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_orca.py")
)
_orca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_orca)
_tspec = importlib.util.spec_from_file_location(
    "_transcript", os.path.join(os.path.dirname(os.path.abspath(__file__)), "_transcript.py")
)
_tx = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(_tx)

# Model and effort per phase: the model-frontier skill's roles.json (worker-plan, worker-code,
# and their -deep variants).
DEFAULT_COMMAND = "claude --model opus --effort medium --permission-mode plan"
CODE_COMMAND = "claude --model sonnet --effort high --permission-mode auto"
DEEP_PLAN_COMMAND = "claude --model opus --effort xhigh --permission-mode plan"
DEEP_CODE_COMMAND = "claude --model opus --effort high --permission-mode auto"
CODE_PROMPT = (
    "Your plan is approved and saved in .task-plan.md. Read .task-brief.md for the task and its "
    "rules, but skip its plan-mode and approval steps: you are past them. Implement .task-plan.md "
    "without re-planning. When done, open the PR as the brief specifies (or report back if the "
    "brief says there is no PR)."
)
DEFAULT_PROMPT = (
    "Read .task-brief.md in this worktree root and follow it exactly: investigate, then write "
    "your implementation plan with an explicit Open questions section. Do not implement until "
    "the orchestrator approves the plan. When implementation is done, open the PR as the "
    "brief specifies (or report back if the brief says there is no PR)."
)
PLAN_MODE_MARKER = "plan mode on"
AUTO_MODE_MARKER = "auto mode on"
IDLE_TIMEOUT_MS = 120_000
PLAN_WAIT_SECS = float(os.environ.get("WLAUNCH_PLAN_WAIT_SECS", 30))
PLAN_POLL_SECS = float(os.environ.get("WLAUNCH_PLAN_POLL_SECS", 2))


def create(repo, name, base, branch, comment):
    args = ["worktree", "create", "--repo", repo, "--name", name, "--no-parent", "--base-branch", base, "--branch", branch]
    if comment:
        args += ["--comment", comment]
    result = _orca.orca(*args)
    return {"worktree": result["worktree"]["path"], "branch": branch}


def preview(handle):
    return _orca.orca("terminal", "show", "--terminal", handle)["terminal"].get("preview") or ""


def command_at_prompt(text, command):
    """True when the command is on the last non-empty line: still typed, not run or scrolled up."""
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(lines) and " ".join(command.split()[:2]) in lines[-1]


def wait_for_mode(handle, marker):
    deadline = time.monotonic() + PLAN_WAIT_SECS
    while True:
        if marker in preview(handle).lower():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(PLAN_POLL_SECS)


def start(worktree, title, prompt, command):
    brief = os.path.join(worktree, ".task-brief.md")
    if not os.path.isfile(brief):
        raise FileNotFoundError(f"{brief} is missing: run make-brief.py first")
    return launch(worktree, title, prompt, command, PLAN_MODE_MARKER)


def reread_hint(worktree):
    return (
        f"Read the whole plan with `wplan.py {worktree}`, which prints `plan-sha: <sha>` on stderr "
        "after it, then run `code` again with `--sha <sha>`. Nothing was started and the planner is "
        "still open."
    )


def save_pending_plan(worktree, sha):
    transcript = _tx.latest(_tx.resolve(worktree))
    if not transcript:
        raise RuntimeError(f"no transcript for {worktree}")
    pending, _, _ = _tx.state(transcript)
    if not pending or pending.get("name") != "ExitPlanMode":
        raise RuntimeError("no plan is pending approval: read it with wplan.py once the planner presents it")
    # What wplan.py prints, not the pending call's `plan` field, which can be empty or old.
    # Read once: the text that is checked is the text that is saved.
    # Checked before the file is opened: O_TRUNC would wipe an earlier plan.
    plan = _tx.latest_plan(transcript)
    if not plan or not plan.strip():
        raise RuntimeError(f"no plan text for {worktree}: nothing was started and the planner is still open")
    if _tx.plan_sha(plan) != sha:
        # The pending plan's own sha is left out: it could be pasted back without a read.
        raise RuntimeError(
            f"the pending plan is not the one you read (--sha {sha}): the planner presented another "
            f"version, or the sha is mistyped. {reread_hint(worktree)}"
        )
    path = os.path.join(worktree, ".task-plan.md")
    # The worktree is a checkout of someone's repo: a committed .task-plan.md symlink must not
    # redirect this write outside it.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(plan)
    return path


def ensure_plan_excluded(worktree):
    """Add .task-plan.md to the repo's git exclude, for repos set up before the file existed."""
    try:
        common = subprocess.run(
            ["git", "-C", worktree, "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return
    exclude = os.path.join(common, "info", "exclude")
    os.makedirs(os.path.dirname(exclude), exist_ok=True)
    existing = open(exclude, encoding="utf-8").read().splitlines() if os.path.exists(exclude) else []
    if ".task-plan.md" not in existing:
        with open(exclude, "a", encoding="utf-8") as fh:
            fh.write(("\n" if existing and existing[-1] else "") + ".task-plan.md\n")


def code(worktree, sha, title, planner, prompt, command):
    if not sha:
        raise RuntimeError(f"--sha is missing: it says which plan you read. {reread_hint(worktree)}")
    save_pending_plan(worktree, sha)
    ensure_plan_excluded(worktree)
    # The planner closes only once the coder is up: if the coder fails to start, the planner
    # and its pending plan are still there to retry from.
    out = launch(worktree, title, prompt, command, AUTO_MODE_MARKER)
    if planner:
        _orca.orca("terminal", "close", "--terminal", planner)
    return out


def launch(worktree, title, prompt, command, marker):
    result = _orca.orca(
        "terminal", "create", "--worktree", f"path:{worktree}", "--title", title, "--command", command
    )
    handle = result["terminal"]["handle"]
    _orca.orca("terminal", "wait", "--terminal", handle, "--for", "tui-idle", "--timeout-ms", str(IDLE_TIMEOUT_MS))
    if not wait_for_mode(handle, marker):
        if not command_at_prompt(preview(handle), command):
            raise RuntimeError(f"no '{marker}' on {handle} and the command is not at the prompt")
        _orca.press_enter(handle)
        if not wait_for_mode(handle, marker):
            raise RuntimeError(f"no '{marker}' on {handle} after pressing Enter")
    _orca.send_line(handle, prompt)
    return {"worktree": worktree, "handle": handle}


def add_command_flags(parser, default, deep):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--command", default=default)
    group.add_argument("--deep", dest="command", action="store_const", const=deep, default=default)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--repo", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--base", required=True)
    c.add_argument("--branch", required=True)
    c.add_argument("--comment", default="")
    s = sub.add_parser("start")
    s.add_argument("worktree")
    s.add_argument("--title", required=True)
    s.add_argument("--prompt", default=DEFAULT_PROMPT)
    add_command_flags(s, DEFAULT_COMMAND, DEEP_PLAN_COMMAND)
    k = sub.add_parser("code")
    k.add_argument("worktree")
    k.add_argument("--title", required=True)
    # Not required=True: argparse's error could not say where the sha comes from. code() refuses.
    k.add_argument("--sha", help="the plan-sha wplan.py printed with the plan you read (required)")
    k.add_argument("--planner", help="the planner's terminal handle, closed once the coder is up")
    k.add_argument("--prompt", default=CODE_PROMPT)
    add_command_flags(k, CODE_COMMAND, DEEP_CODE_COMMAND)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "create":
            out = create(args.repo, args.name, args.base, args.branch, args.comment)
        elif args.cmd == "start":
            _orca.refuse_unsendable(args.prompt)
            out = start(os.path.abspath(args.worktree), args.title, args.prompt, args.command)
        else:
            _orca.refuse_unsendable(args.prompt)
            out = code(os.path.abspath(args.worktree), args.sha, args.title, args.planner, args.prompt, args.command)
    except (_orca.OrcaError, OSError, RuntimeError, ValueError) as exc:
        print(f"wlaunch: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

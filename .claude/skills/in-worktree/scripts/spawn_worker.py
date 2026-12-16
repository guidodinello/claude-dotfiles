#!/usr/bin/env python3
"""Spawn a herdr implementer session in a fresh worktree and send it its brief.

usage: spawn_worker.py SLUG --brief FILE [--branch NAME] [--base REF] [--repo-dir DIR]
                       [--worktree-root DIR] [--config-dir DIR] [--model MODEL]
                       [--permission-mode MODE] [--no-bootstrap]

The recipe the orchestrator used to type by hand, in one checked command:

  1. refuse what would collide: not in herdr, a bad slug, an empty brief, or an
     existing workspace label, worktree path or branch (local or on origin)
  2. git fetch --prune, then a worktree at <main-parent>/<repo>-wt-<SLUG> (or
     <--worktree-root>/<SLUG>, for a project that keeps worktrees elsewhere) on a new
     branch (default feat/<SLUG>) from --base (default: origin's default branch).
     The branch is set to push to origin/<branch>, not to track the base
  3. the repo's setup script, synchronously, when it has one:
     `bash .claude/skills/in-worktree/scripts/bootstrap-worktree.sh <worktree>`
     (the worktree's copy, else the main checkout's). On failure nothing is started:
     no agent ever works in a half-set-up worktree (unless --no-bootstrap, which
     skips it on purpose)
  4. herdr workspace SLUG with CLAUDE_CONFIG_DIR set, Claude started in it with
     --model MODEL (default opus) --permission-mode MODE (default auto). With
     auto, put a detailed brief in FILE: the worker codes it without a review.
     With plan, the worker stops at its plan and the orchestrator reads, revises
     and approves it with worker_plan.py (the plan gate). acceptEdits and default
     make the worker stop for prompts that only the user can answer in its pane,
     so use one only when the user will
  5. the brief, read from FILE, plus the repo's gotchas file when it has one
     (.claude/skills/in-worktree/gotchas.md, the main checkout's copy, else the
     worktree's), sent as one argument (no shell sees it, so backticks and $ in it
     stay literal)

It does not wait for the worker: an idle pane is not a finished task, and a worker
told to "tell me" only prints in its own pane. Arm the printed `watch it:` command
(babysit-prs watch.py) in the background right away, re-arm it after each event,
and add `--pr N` once the worker opens its PR. `herdr agent wait SLUG --until idle`
is a wake signal only; its --timeout is in milliseconds. Once the PR is open and its CI
is green, run the printed `review it:` command (babysit-prs spawn_reviewer.py) in the
background, with the PR number: an independent /code-review, before the merge, because it
refuses a merged PR. Tear the worker down with the command it prints (teardown.py:
closes the workspace, runs the repo's teardown hook, removes the worktree, deletes
the branch once its PR merged). The command carries --label only once the herdr
workspace exists; teardown.py refuses a label no workspace has.

Run it from any checkout of the repo (or pass --repo-dir); it prints one
`HH:MM:SS text` line per step.

Exit codes
  0  worker started and briefed
  2  refused before anything was created (see step 1)
  3  git or herdr missing
  1  any later failure. What was created is kept and the teardown command is printed
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

EXIT_REFUSED = 2
EXIT_MISSING_TOOL = 3

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SETUP_REL = Path(".claude/skills/in-worktree/scripts/bootstrap-worktree.sh")
GOTCHAS_REL = Path(".claude/skills/in-worktree/gotchas.md")
TEARDOWN = Path(__file__).resolve().parent / "teardown.py"
WORKER_PLAN = Path(__file__).resolve().parent / "worker_plan.py"
WATCH = Path(__file__).resolve().parents[2] / "babysit-prs" / "scripts" / "watch.py"
REVIEWER = WATCH.with_name("spawn_reviewer.py")
PY_LAUNCHER = (
    Path(__file__).resolve().parents[3] / "scripts" / "py"
)  # <config>/scripts/py when installed


class SpawnError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def log(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)


def run(cmd: list[str], cwd: str | None = None, check: bool = True) -> str:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise SpawnError(f"{cmd[0]} is not installed", EXIT_MISSING_TOOL) from exc
    if check and proc.returncode != 0:
        detail = (
            proc.stderr.strip() or proc.stdout.strip()
        )  # herdr reports errors as JSON on stdout
        raise SpawnError(f"{' '.join(cmd[:3])} failed ({proc.returncode}): {detail}")
    return proc.stdout


def run_json(cmd: list[str], cwd: str | None = None) -> Any:
    out = run(cmd, cwd)
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise SpawnError(f"{cmd[0]} returned invalid JSON: {out[:200]}") from exc


def is_start_race(exc: SpawnError) -> bool:
    """herdr rejects an agent start while the new pane is not settled yet (see spawn_reviewer.py)."""
    text = str(exc)
    return "agent_pane_busy" in text or "agent_name_not_found" in text


def retry_start_race(
    fn: Any, attempts: int = 8, delay: float = 2.0, sleep: Any = time.sleep
) -> Any:
    for attempt in range(attempts):
        try:
            return fn()
        except SpawnError as exc:
            if not is_start_race(exc) or attempt == attempts - 1:
                raise
            sleep(delay)


def worktree_path(repo_dir: str, slug: str, root: str | None = None) -> Path:
    if root:
        return Path(root).expanduser().resolve() / slug
    main = Path(repo_dir)
    return main.parent / f"{main.name}-wt-{slug}"


def conflicts(
    slug: str,
    labels: set[str],
    worktree: Path,
    branch: str,
    local_branches: set[str],
    remote_branches: set[str],
) -> list[str]:
    """Every reason to refuse, checked before anything is created."""
    found: list[str] = []
    if not SLUG_RE.match(slug):
        found.append(
            f"slug '{slug}' must match {SLUG_RE.pattern} (it names the workspace, agent and worktree)"
        )
    if slug in labels:
        found.append(f"a herdr workspace labelled '{slug}' already exists")
    if worktree.exists():
        found.append(f"{worktree} already exists")
    if branch in local_branches:
        found.append(f"local branch '{branch}' already exists")
    if branch in remote_branches:
        found.append(f"branch '{branch}' already exists on origin")
    return found


def default_base(repo_dir: str) -> str:
    ref = run(
        ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        repo_dir,
        check=False,
    ).strip()
    if not ref:
        raise SpawnError(
            "origin/HEAD is not set; pass --base (or run `git remote set-head origin -a`)",
            EXIT_REFUSED,
        )
    return ref


def find_setup(worktree: Path, repo_dir: str) -> Path | None:
    for root in (worktree, Path(repo_dir)):
        if (root / SETUP_REL).is_file():
            return root / SETUP_REL
    return None


DEFAULT_PERMISSION_MODE = "auto"


def find_gotchas(worktree: Path, repo_dir: str) -> Path | None:
    """The main checkout's copy first: it may hold lessons not committed yet."""
    for root in (Path(repo_dir), worktree):
        if (root / GOTCHAS_REL).is_file():
            return root / GOTCHAS_REL
    return None


def with_gotchas(brief: str, gotchas: Path | None) -> str:
    if gotchas is None:
        return brief
    text = gotchas.read_text(encoding="utf-8").strip()
    if not text:
        return brief
    return f"{brief}\n\n## Project gotchas (from {gotchas})\n\n{text}"


def plan_gate_commands(slug: str) -> list[str]:
    launcher = str(PY_LAUNCHER) if PY_LAUNCHER.exists() else "python3"
    base = f"{launcher} -I {WORKER_PLAN}"
    return [
        f"{base} show {slug}",
        f"{base} approve {slug} --sha <sha>",
        f"{base} revise {slug} --sha <sha> '<one line>' (or --file FILE)",
    ]


def startup_error(exc: SpawnError) -> SpawnError:
    """Explain the usual reason a fresh worker is blocked during startup."""
    if "agent_not_ready" not in str(exc):
        return exc
    return SpawnError(
        f"{exc}\nThe worker is blocked at startup, usually by Claude Code's folder-trust "
        "dialog for a repo it has not seen. Trusting a repo is the user's call: ask them "
        "to answer it in the worker's pane, then send the brief with herdr agent prompt."
    )


def teardown_command(worktree: Path, slug: str, with_label: bool) -> str:
    launcher = str(PY_LAUNCHER) if PY_LAUNCHER.exists() else "python3"
    cmd = f"{launcher} -I {TEARDOWN} {worktree}"
    return f"{cmd} --label {slug}" if with_label else cmd


def watch_command(slug: str) -> str:
    """The durable wake signal for this worker: run it in the background, re-arm
    after each event, and add --pr N once the worker opens its PR."""
    launcher = str(PY_LAUNCHER) if PY_LAUNCHER.exists() else "python3"
    return f"{launcher} -I {WATCH} --agent {slug} --exit-on-first-event"


def review_command(repo_dir: str, config_dir: str) -> str:
    """The independent review of the PR this worker opens. The PR number is not known yet,
    so `<PR>` stands for it; the reviewer runs on the worker's account."""
    launcher = str(PY_LAUNCHER) if PY_LAUNCHER.exists() else "python3"
    return (
        f"{launcher} -I {REVIEWER} <PR> --repo-dir {shlex.quote(repo_dir)} "
        f"--config-dir {shlex.quote(config_dir)}"
    )


def start_command(slug: str, pane: str, model: str, mode: str) -> list[str]:
    return [
        "herdr",
        "agent",
        "start",
        slug,
        "--kind",
        "claude",
        "--pane",
        pane,
        "--",
        "--model",
        model,
        "--permission-mode",
        mode,
    ]


def main_checkout(cwd: str) -> str:
    common = run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd
    ).strip()
    return str(Path(common).parent)


def spawn(args: argparse.Namespace) -> int:
    slug: str = args.slug
    if os.environ.get("HERDR_ENV") != "1":
        raise SpawnError(
            "not inside a herdr session (HERDR_ENV is not 1)", EXIT_REFUSED
        )
    for tool in ("git", "herdr"):
        if shutil.which(tool) is None:
            raise SpawnError(f"{tool} is not installed", EXIT_MISSING_TOOL)
    brief_path = Path(args.brief)
    brief = (
        brief_path.read_text(encoding="utf-8").strip() if brief_path.is_file() else ""
    )
    if not brief:
        raise SpawnError(f"brief {brief_path} is missing or empty", EXIT_REFUSED)

    repo_dir = (
        str(Path(args.repo_dir).resolve())
        if args.repo_dir
        else main_checkout(os.getcwd())
    )
    config_dir = (
        args.config_dir
        or os.environ.get("CLAUDE_CONFIG_DIR")
        or str(Path.home() / ".claude")
    )
    branch = args.branch or f"feat/{slug}"
    worktree = worktree_path(repo_dir, slug, args.worktree_root)

    run(["git", "fetch", "-q", "--prune", "origin"], repo_dir)
    base = args.base or default_base(repo_dir)
    labels = {
        str(w.get("label", ""))
        for w in run_json(["herdr", "workspace", "list"])["result"]["workspaces"]
    }
    local = set(
        run(
            ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads"], repo_dir
        ).split()
    )
    remote = {
        r.removeprefix("origin/")
        for r in run(
            ["git", "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin"],
            repo_dir,
        ).split()
    }
    problems = conflicts(slug, labels, worktree, branch, local, remote)
    if problems:
        raise SpawnError("refused: " + "; ".join(problems), EXIT_REFUSED)

    created_anything = False
    workspace_id: str | None = None
    try:
        run(
            [
                "git",
                "worktree",
                "add",
                "-q",
                "--no-track",
                "-b",
                branch,
                str(worktree),
                base,
            ],
            repo_dir,
        )
        created_anything = True
        run(["git", "config", f"branch.{branch}.remote", "origin"], repo_dir)
        run(
            ["git", "config", f"branch.{branch}.merge", f"refs/heads/{branch}"],
            repo_dir,
        )
        log(f"worktree {worktree} on {branch} from {base}")

        setup = None if args.no_bootstrap else find_setup(worktree, repo_dir)
        if setup:
            log(f"running {setup} ...")
            proc = subprocess.run(
                ["bash", str(setup), str(worktree)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
                raise SpawnError(
                    f"setup script failed ({proc.returncode}); no agent started:\n{tail}"
                )
            log("setup done")
        elif not args.no_bootstrap:
            log("no setup script in this repo; skipped")

        created = run_json(
            [
                "herdr",
                "workspace",
                "create",
                "--cwd",
                str(worktree),
                "--label",
                slug,
                "--env",
                f"CLAUDE_CONFIG_DIR={config_dir}",
                "--no-focus",
            ]
        )["result"]
        workspace_id = created["workspace"]["workspace_id"]
        pane = created["root_pane"]["pane_id"]
        log(f"workspace {slug} ({workspace_id})")
        try:
            retry_start_race(
                lambda: run(start_command(slug, pane, args.model, args.permission_mode))
            )
        except SpawnError as exc:
            raise startup_error(exc) from exc
        run(["herdr", "agent", "wait", slug, "--until", "idle", "--timeout", "60000"])
        gotchas = find_gotchas(worktree, repo_dir)
        run(["herdr", "agent", "prompt", slug, with_gotchas(brief, gotchas)])
        log(
            f"agent {slug} started ({args.model}, {args.permission_mode}) and briefed from {brief_path}"
            + (f" plus {gotchas}" if gotchas else "")
        )
        if args.permission_mode == "plan":
            log("plan gate:   when watch prints AGENT " + slug + " working->blocked:")
            for cmd in plan_gate_commands(slug):
                log(f"             {cmd}")
        log(
            f"read it:     herdr agent read {slug} --source recent-unwrapped --lines 80"
        )
        log(f"watch it:    {watch_command(slug)}")
        log(f"review it:   {review_command(str(repo_dir), config_dir)}")
        log(f"tear down:   {teardown_command(worktree, slug, with_label=True)}")
        return 0
    except BaseException:
        if created_anything:
            cmd = teardown_command(worktree, slug, with_label=workspace_id is not None)
            log(f"kept what was created; tear down with: {cmd}")
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "slug",
        help="names the workspace, the agent and the worktree (<repo>-wt-<slug>, or <worktree-root>/<slug>)",
    )
    ap.add_argument(
        "--brief",
        required=True,
        help="file whose contents are the worker's first prompt",
    )
    ap.add_argument("--branch", help="new branch (default feat/<slug>)")
    ap.add_argument(
        "--base",
        help="start point (default: origin's default branch, e.g. origin/development)",
    )
    ap.add_argument(
        "--repo-dir", help="main checkout (default: the cwd's main checkout)"
    )
    ap.add_argument(
        "--config-dir",
        help="CLAUDE_CONFIG_DIR for the worker (default: $CLAUDE_CONFIG_DIR or ~/.claude)",
    )
    ap.add_argument(
        "--worktree-root",
        help="put the worktree at DIR/<slug> instead of next to the main checkout (a relative DIR is relative to the current directory)",
    )
    ap.add_argument("--model", default="opus")
    ap.add_argument(
        "--permission-mode",
        default=DEFAULT_PERMISSION_MODE,
        choices=["auto", "plan", "acceptEdits", "default"],
        help=(
            f"worker permission mode (default {DEFAULT_PERMISSION_MODE}). plan: the worker "
            "stops at its plan, and the orchestrator approves it with worker_plan.py. "
            "acceptEdits and default make the worker stop for prompts that only the user "
            "can answer in its pane, so use one only when the user will"
        ),
    )
    ap.add_argument(
        "--no-bootstrap", action="store_true", help="skip the repo's setup script"
    )
    args = ap.parse_args(argv)
    try:
        return spawn(args)
    except SpawnError as exc:
        log(f"FATAL {exc}")
        return exc.code


if __name__ == "__main__":
    sys.exit(main())

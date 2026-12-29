"""The one place that knows how to drive herdr: call its CLI, read its errors, open a
workspace, start Claude in it with a brief, and close it for real.

Not a command. spawn_worker.py, worker_plan.py and teardown.py (this skill) and
spawn_reviewer.py and watch.py (babysit-prs) import it. Each script keeps its own policy:
worktrees, briefs, labels, refusals and exit codes.

The scripts are linked file by file into the Claude config dirs, and a new file is not
linked until sync.sh runs. So they import this one from the folder their own resolved path
is in (the main checkout), never from the folder they were started from.

What herdr answers (0.9.5): success is JSON on stdout with a `result`; `agent read` prints
the plain screen. A failure is exit 1 and `{"error": {"code", "message"}}`, on stderr in
0.9.5. Both streams are read, because an earlier herdr was seen to use stdout.
"""

import json
import subprocess
import time
from typing import Any

# herdr rejects an agent start while the new pane is not settled yet. agent_pane_busy: the
# pane's shell is not ready. agent_name_not_found: the name "no longer owns the target
# terminal" right after the workspace is created.
START_RACE = frozenset({"agent_pane_busy", "agent_name_not_found"})
START_ATTEMPTS = 8
START_DELAY_S = 2.0
STARTUP_TIMEOUT_MS = 60_000

NOT_READY = "agent_not_ready"
WORKSPACE_GONE = "workspace_not_found"


class HerdrError(Exception):
    """A herdr call failed. `code` is herdr's own error code, None when it gave none."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class HerdrMissing(HerdrError):
    """The herdr binary is not installed."""


def _error_code(*streams: str) -> str | None:
    for stream in streams:
        try:
            return str(json.loads(stream)["error"]["code"])
        except (ValueError, KeyError, TypeError):
            continue
    return None


def run(*args: str, timeout: float | None = None) -> str:
    """Run `herdr <args>` and return its raw stdout. Raises HerdrError on any failure."""
    label = " ".join(("herdr", *args[:2]))
    try:
        proc = subprocess.run(
            ["herdr", *args], capture_output=True, text=True, check=False, timeout=timeout
        )
    except FileNotFoundError as exc:
        raise HerdrMissing("herdr is not installed") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HerdrError(f"{label}: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise HerdrError(
            f"{label} failed ({proc.returncode}): {detail}", _error_code(proc.stderr, proc.stdout)
        )
    return proc.stdout


def call(*args: str, timeout: float | None = None) -> dict[str, Any]:
    """Run `herdr <args>` and return the `result` object of its JSON answer."""
    out = run(*args, timeout=timeout)
    try:
        result = json.loads(out)["result"]
    except (ValueError, KeyError, TypeError) as exc:
        raise HerdrError(f"unexpected `herdr {' '.join(args[:2])}` output: {out[:200]}") from exc
    if not isinstance(result, dict):
        raise HerdrError(f"unexpected `herdr {' '.join(args[:2])}` output: {out[:200]}")
    return result


def _field(result: dict[str, Any], key: str, command: str) -> Any:
    if key not in result:
        raise HerdrError(f"unexpected `{command}` output: no {key!r} in {str(result)[:200]}")
    return result[key]


# --- workspaces ----------------------------------------------------------------------


def workspaces() -> list[dict[str, Any]]:
    return _field(call("workspace", "list"), "workspaces", "herdr workspace list")


def open_workspace(label: str, cwd: str, config_dir: str) -> tuple[str, str]:
    """Create a workspace with CLAUDE_CONFIG_DIR set. Returns (workspace id, root pane id).

    Separate from start_claude so that a caller knows the workspace exists, and can say how
    to clean it up, when a later step fails.
    """
    created = call(
        "workspace", "create", "--cwd", cwd, "--label", label,
        "--env", f"CLAUDE_CONFIG_DIR={config_dir}", "--no-focus",
    )  # fmt: skip
    try:
        return str(created["workspace"]["workspace_id"]), str(created["root_pane"]["pane_id"])
    except (KeyError, TypeError) as exc:
        raise HerdrError(
            f"unexpected `herdr workspace create` output: {str(created)[:200]}"
        ) from exc


def close_workspace(workspace_id: str) -> None:
    """Close a workspace by its id and check that it is gone (one already gone is fine).

    herdr takes an id here, not a label. A close was once a silent no-op, so its exit
    status is not trusted: the workspace is looked up again.
    """
    try:
        run("workspace", "close", workspace_id)
    except HerdrError as exc:
        if exc.code != WORKSPACE_GONE:
            raise
    if any(w.get("workspace_id") == workspace_id for w in workspaces()):
        raise HerdrError(f"herdr workspace {workspace_id} is still listed after close")


# --- agents --------------------------------------------------------------------------


def start_claude(name: str, pane: str, claude_args: list[str], brief: str) -> None:
    """Start Claude as agent `name` in `pane`, wait until it is idle and send the brief.

    The brief goes as one argument: no shell sees it, so backticks and $ stay literal.
    """
    try:
        _start_agent(name, pane, claude_args)
        wait(name, "idle", STARTUP_TIMEOUT_MS)
        run("agent", "prompt", name, brief)
    except HerdrError as exc:
        if exc.code != NOT_READY:
            raise
        raise HerdrError(
            f"{exc}\nAgent {name} is blocked at startup, usually by Claude Code's folder-trust "
            "dialog for a repo it has not seen, and did not get its brief. Trusting a repo is "
            "the user's call: ask them to answer the dialog in the agent's pane.",
            exc.code,
        ) from exc


def _start_agent(name: str, pane: str, claude_args: list[str]) -> None:
    for attempt in range(1, START_ATTEMPTS + 1):
        try:
            run("agent", "start", name, "--kind", "claude", "--pane", pane, "--", *claude_args)
            return
        except HerdrError as exc:
            if exc.code not in START_RACE or attempt == START_ATTEMPTS:
                raise
            time.sleep(START_DELAY_S)


def wait(name: str, until: str, timeout_ms: int) -> None:
    run("agent", "wait", name, "--until", until, "--timeout", str(timeout_ms))


def agents(timeout: float | None = None) -> list[dict[str, Any]]:
    return _field(call("agent", "list", timeout=timeout), "agents", "herdr agent list")


def agent(name: str) -> dict[str, Any]:
    return _field(call("agent", "get", name), "agent", "herdr agent get")


def screen(name: str) -> str:
    """What the agent's pane shows now. A blocked agent's scrollback cannot be read (herdr:
    agent_not_idle), the visible screen can."""
    return run("agent", "read", name, "--source", "visible")


def send_keys(name: str, *keys: str) -> None:
    run("agent", "send-keys", name, *keys)


def send_text(pane: str, text: str) -> None:
    """Type `text` as it is into a pane, without Enter."""
    run("pane", "send-text", pane, text)

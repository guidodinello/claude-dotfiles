"""Test helper: a fake `herdr` binary, first on PATH inside a `with FakeHerdr(...)` block.

Not a skill script. It logs its argv, keeps workspaces and agents in a state file, and
answers like herdr 0.9.5: JSON with a `result` on stdout, or exit 1 with
`{"error": {"code", "message"}}`. test_herdr.py, the tests of this folder and those of
babysit-prs use it.

  errors          {"agent start": ["agent_pane_busy", None]}: what each call of that command
                  answers, in order; None (and any later call) succeeds
  error_stream    where the error JSON goes: "stderr" (herdr 0.9.5) or "stdout"
  close_is_noop   `workspace close` answers ok and closes nothing
  screen          what `agent read` prints
  status          the agent_status of every agent; `after_keys` replaces it once a key is sent
  workspaces, agents   what exists before the test
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Self
from unittest import mock

SCRIPT = """#!{python}
import json, os, sys
args = sys.argv[1:]
root = {root!r}
with open(os.path.join(root, "log.jsonl"), "a") as fh:
    fh.write(json.dumps(args) + "\\n")
path = os.path.join(root, "state.json")
with open(path) as fh:
    state = json.load(fh)
cmd = " ".join(args[:2])


def value(flag):
    return args[args.index(flag) + 1]


def finish(result):
    with open(path, "w") as fh:
        json.dump(state, fh)
    print(json.dumps({{"id": "cli", "result": result}}))
    sys.exit(0)


def fail(code):
    with open(path, "w") as fh:
        json.dump(state, fh)
    out = json.dumps({{"error": {{"code": code, "message": "fake " + code}}, "id": "cli"}})
    print(out, file=getattr(sys, state["error_stream"]))
    sys.exit(1)


queue = state["errors"].get(cmd) or []
code = queue.pop(0) if queue else None
if code:
    fail(code)
if cmd == "workspace list":
    finish({{"workspaces": state["workspaces"]}})
if cmd == "workspace create":
    ws = "w" + str(len(state["workspaces"]) + 1)
    state["workspaces"].append({{"workspace_id": ws, "label": value("--label")}})
    finish({{"workspace": {{"workspace_id": ws}}, "root_pane": {{"pane_id": ws + ":p1"}}}})
if cmd == "workspace close":
    if args[2] not in [w["workspace_id"] for w in state["workspaces"]]:
        fail("workspace_not_found")
    if not state["close_is_noop"]:
        state["workspaces"] = [w for w in state["workspaces"] if w["workspace_id"] != args[2]]
    finish({{"type": "ok"}})
if cmd == "agent list":
    finish({{"agents": [dict(a, agent_status=state["status"]) for a in state["agents"]]}})
if cmd == "agent start":
    state["agents"].append({{"name": args[2], "pane_id": value("--pane"), "cwd": "/wt"}})
    finish({{"type": "ok"}})
if cmd in ("agent get", "agent read", "agent send-keys", "agent prompt", "agent wait"):
    found = [a for a in state["agents"] if a["name"] == args[2]]
    if not found:
        fail("agent_not_found")
    if cmd == "agent get":
        finish({{"agent": dict(found[0], agent_status=state["status"])}})
    if cmd == "agent read":
        sys.stdout.write(state["screen"])
        sys.exit(0)
    if cmd == "agent send-keys" and state["after_keys"]:
        state["status"] = state["after_keys"]
finish({{"type": "ok"}})
"""

READS = ("workspace list", "agent list", "agent get", "agent read", "agent wait")


class FakeHerdr:
    def __init__(
        self,
        *,
        errors: dict[str, list[str | None]] | None = None,
        error_stream: str = "stderr",
        close_is_noop: bool = False,
        screen: str = "",
        status: str = "idle",
        after_keys: str | None = None,
        workspaces: list[dict[str, Any]] | None = None,
        agents: list[dict[str, Any]] | None = None,
    ) -> None:
        self._state = {
            "errors": errors or {},
            "error_stream": error_stream,
            "close_is_noop": close_is_noop,
            "screen": screen,
            "status": status,
            "after_keys": after_keys,
            "workspaces": workspaces or [],
            "agents": agents or [],
        }

    def __enter__(self) -> Self:
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        (self.root / "log.jsonl").write_text("")
        (self.root / "state.json").write_text(json.dumps(self._state))
        binary = self.root / "bin" / "herdr"
        binary.parent.mkdir()
        binary.write_text(SCRIPT.format(python=sys.executable, root=str(self.root)))
        binary.chmod(0o755)
        path = f"{binary.parent}{os.pathsep}{os.environ.get('PATH', '')}"
        self._env = mock.patch.dict(os.environ, {"PATH": path})
        self._env.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._env.stop()
        self._dir.cleanup()

    @property
    def calls(self) -> list[list[str]]:
        """Every argv, in order."""
        return [json.loads(line) for line in (self.root / "log.jsonl").read_text().splitlines()]

    @property
    def writes(self) -> list[list[str]]:
        """The calls that change something."""
        return [c for c in self.calls if " ".join(c[:2]) not in READS]

    def named(self, command: str) -> list[list[str]]:
        """The calls of one command, such as "agent start"."""
        return [c for c in self.calls if " ".join(c[:2]) == command]

    @property
    def open_labels(self) -> list[str]:
        state = json.loads((self.root / "state.json").read_text())
        return [w["label"] for w in state["workspaces"]]

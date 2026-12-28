"""Test helper for the tests of this folder: a fake `orca` binary.

Not a skill script. FakeOrca() writes an executable that logs its argv and answers like
orca 1.4.324 (JSON with ok/result), and points $ORCA_BIN at it for the `with` block. It
refuses what Orca refuses: `--text` with no value, an empty one or one starting with "--"
(its parser reads that as a flag), and `--screen` together with `--cursor`.

`previews` is [before, after]: the `terminal show` preview before and after a bare Enter
has been sent to the terminal. `fail` is a "terminal send"-style command that answers
ok:false, `fail_send` the number of the one `terminal send` that does (1 is the first).

`terminal` describes what `terminal read` finds (see Terminal): a program that draws its
own screen answers a plain read with that screen, a shell with its accumulated output.
"""
import json
import os
import stat
import sys
import tempfile
from dataclasses import asdict, dataclass
from unittest import mock

SCRIPT = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write(json.dumps(args) + "\\n")
with open(os.environ["FAKE_STATE"]) as fh:
    state = json.load(fh)
cmd = " ".join(args[:2])


def save():
    with open(os.environ["FAKE_STATE"], "w") as fh:
        json.dump(state, fh)


def refuse(message):
    return {{"ok": False, "error": {{"code": "invalid_argument", "message": message}}}}


def value(flag, default):
    return args[args.index(flag) + 1] if flag in args else default


def read():
    term = state["terminal"]
    flag, cursor = "--screen" in args, "--cursor" in args
    if flag and cursor:
        return refuse("--screen and --cursor are mutually exclusive")
    if flag and term["old_host"]:
        return refuse("Unknown flag --screen")
    limit = int(value("--limit", 120))
    stream = term["output"] + ([term["pending"]] if term["pending"] else [])
    blind = term["no_screen"] or term["old_host"]
    rendered = not blind and not cursor and (flag or term["alternate"])
    if rendered:
        source, tail = "screen", term["screen"][-limit:]
    elif cursor:
        start = int(value("--cursor", 0))
        source, tail = "stream", term["output"][start : start + limit]  # no unfinished line
    else:
        source, tail = ("screen-unavailable" if flag else "stream"), stream[-limit:]
    terminal = {{"handle": "term_x", "tail": tail, "latestCursor": str(len(term["output"]))}}
    if not term["old_host"]:
        terminal["source"] = source
    return {{"ok": True, "result": {{"terminal": terminal}}}}


failing = state.get("fail") == cmd
if cmd == "terminal send":
    state["sends"] += 1
    save()
    failing = failing or state.get("fail_send") == state["sends"]
if failing:
    out = {{"ok": False, "error": "boom"}}
elif cmd == "terminal read":
    out = read()
elif cmd == "terminal show":
    preview = state["previews"][1 if state["entered"] else 0]
    out = {{"ok": True, "result": {{"terminal": {{"handle": "term_x", "preview": preview}}}}}}
elif cmd == "terminal create":
    out = {{"ok": True, "result": {{"terminal": {{"handle": "term_x"}}}}}}
elif cmd == "worktree create":
    out = {{"ok": True, "result": {{"worktree": {{"path": "/wt/x"}}}}}}
else:
    out = {{"ok": True, "result": {{}}}}
if cmd == "terminal send" and "--text" in args:
    text = value("--text", "")
    if text == "" or text.startswith("--"):
        out = refuse("Missing value for --text")
elif cmd == "terminal send" and "--enter" in args and out["ok"]:
    state["entered"] = True
    save()
print(json.dumps(out))
sys.exit(0 if out["ok"] else 1)
"""


@dataclass(frozen=True)
class Terminal:
    """What `terminal read` finds. `screen` is the rendered frame, `output` the completed
    lines of the accumulated output and `pending` the unfinished one after them."""

    alternate: bool = False  # the program draws its own screen
    screen: tuple[str, ...] = ()
    output: tuple[str, ...] = ()
    pending: str = ""
    no_screen: bool = False  # nothing can be rendered
    old_host: bool = False  # no `source` field, no --screen flag


class FakeOrca:
    def __init__(self, previews=("plan mode on", "plan mode on"), fail=None, fail_send=None,
                 terminal=Terminal()):
        self._dir = tempfile.TemporaryDirectory()
        root = self._dir.name
        self.log = os.path.join(root, "log.jsonl")
        self.state = os.path.join(root, "state.json")
        self.binary = os.path.join(root, "orca")
        with open(self.state, "w", encoding="utf-8") as fh:
            json.dump(
                {"previews": list(previews), "entered": False, "sends": 0, "fail": fail,
                 "fail_send": fail_send, "terminal": asdict(terminal)},
                fh,
            )
        with open(self.binary, "w", encoding="utf-8") as fh:
            fh.write(SCRIPT.format(python=sys.executable))
        os.chmod(self.binary, os.stat(self.binary).st_mode | stat.S_IXUSR)
        self._patch = mock.patch.dict(
            os.environ, {"ORCA_BIN": self.binary, "FAKE_LOG": self.log, "FAKE_STATE": self.state}
        )

    def __enter__(self):
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()
        self._dir.cleanup()

    def calls(self):
        """Every logged call as an argv list, without the trailing --json."""
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line)[:-1] for line in fh if line.strip()]

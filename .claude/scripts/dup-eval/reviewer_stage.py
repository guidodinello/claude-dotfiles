#!/usr/bin/env python3
"""Stage for dup_eval.py: a read-only headless Claude Code session reviews the PR for duplicates.

    reviewer_stage.py --prompt FILE --model M --effort E [--add-dir DIR]... [--claude PATH]

Reads the case JSON on stdin, fills the caller's prompt file, appends the output contract,
runs `claude -p` in the current directory (the harness puts the PR head checkout there) and
prints {"findings": [...], "metrics": {...}}. An answer with no parseable findings block is
an error (exit 1, reason on stderr), never zero findings.

The prompt file is the caller's. Placeholders it may use: {diff}, {changed_files} (one
"STATUS path" per line), {base_sha}, {head_sha}, {checkout}. {diff} is required. Only these
are replaced, in one pass: any other brace in the prompt, and any brace inside the inserted
diff, stays as it is (this is why it is not str.format).
"""

import argparse
import importlib.util
import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any


def load_sibling(name: str) -> ModuleType:
    """Import a module that sits next to this file. `py -I` leaves this folder off sys.path,
    so a plain `import` would fail there."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

FINDING_FIELDS: set[str] = load_sibling("dup_eval").FINDING_FIELDS

PLACEHOLDER_RE = re.compile(r"\{(diff|changed_files|base_sha|head_sha|checkout)\}")
FENCE_RE = re.compile(r"```json[ \t]*\n(.*?)\n[ \t]*```", re.DOTALL)

# Names as they appear in `claude -p --output-format json` (checked against its real output
# in the smoke run recorded in the PR that added this file).
TOP_LEVEL_METRICS = ("total_cost_usd", "num_turns", "duration_ms", "duration_api_ms")
USAGE_METRICS = ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                 "cache_read_input_tokens")

# Read-only enforcement. --tools leaves only Read, Grep and Glob in existence; --restricted
# drops command-running tools and WebFetch, ignores the checkout's own settings files and
# confines file tools to the working directories; dontAsk plus --permission-prompts none
# denies anything that would ask; no --mcp-config plus --strict-mcp-config means no MCP.
# Not --bare: it needs an API key, this runs on the subscription login.
READ_ONLY_FLAGS = [
    "--restricted", "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob",
    "--permission-mode", "dontAsk", "--permission-prompts", "none", "--strict-mcp-config",
    "--no-session-persistence", "--output-format", "json",
]

CONTRACT = """

---
Output contract. End your answer with exactly one fenced code block tagged json holding an
object with a "findings" list, and nothing after it:

```json
{"findings": [
  {"new_file": "path/relative/to/repo/root.py", "new_symbol": "added_name",
   "new_lines": [10, 24],
   "existing_file": "other/path.py", "existing_symbol": "existing_name",
   "existing_lines": [3, 17],
   "reason": "one sentence: why these two are the same thing"}
]}
```

Rules: "new_file", "existing_file" and "reason" are required. Paths are relative to the
repository root, never absolute. Give "new_lines" and "existing_lines" on every finding as
[start, end] (1-based, inclusive), even when you also give a symbol: a symbol without lines
cannot be checked against a duplicate that has no symbol. Leave out "new_symbol" or
"existing_symbol" when there is none. If you found no duplicates, answer {"findings": []}.
"""


class StageError(Exception):
    """The reviewer run failed; the message goes to stderr."""


def fill(template: str, values: dict[str, str]) -> str:
    """One pass over the template: inserted text is never rescanned."""
    return PLACEHOLDER_RE.sub(lambda m: values[m[1]], template)


def build_prompt(template: str, case: dict[str, Any]) -> str:
    if "{diff}" not in template:
        raise StageError("prompt has no {diff} placeholder")
    changed = "\n".join(f"{c['status']} {c['path']}" for c in case["changed_files"])
    values = {"diff": case["diff"], "changed_files": changed, "base_sha": case["base_sha"],
              "head_sha": case["head_sha"], "checkout": case["checkout"]}
    return fill(template, values) + CONTRACT


def claude_command(claude: str, model: str, effort: str, case: dict[str, Any],
                   extra_dirs: list[str]) -> list[str]:
    cmd = [claude, "-p", "--model", model, "--effort", effort, *READ_ONLY_FLAGS]
    for directory in [case.get("base_dir"), *extra_dirs]:
        if directory:
            cmd += ["--add-dir", directory]
    return cmd


def last_findings_block(text: str) -> list[Any] | None:
    """The last json fence whose content is an object with a list `findings`, else None."""
    for body in reversed(FENCE_RE.findall(text)):
        try:
            data = json.loads(body)
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("findings"), list):
            return data["findings"]
    return None


def metrics_of(answer: dict[str, Any]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for name in TOP_LEVEL_METRICS:
        value = answer.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            metrics[name] = value
    usage = answer.get("usage")
    if isinstance(usage, dict):
        for name in USAGE_METRICS:
            value = usage.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metrics[name] = value
    return metrics


def review(args: argparse.Namespace, case: dict[str, Any]) -> dict[str, Any]:
    template = Path(args.prompt).read_text(encoding="utf-8")
    prompt = build_prompt(template, case)
    cmd = claude_command(args.claude, args.model, args.effort, case, args.add_dir)
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True)
    except OSError as exc:
        raise StageError(f"cannot run {args.claude}: {exc.strerror or exc}") from exc
    if proc.returncode != 0:
        raise StageError(f"claude exited {proc.returncode}: {proc.stderr.strip()[:500]}")
    try:
        answer = json.loads(proc.stdout)
    except ValueError as exc:
        raise StageError(f"claude stdout is not JSON: {exc}") from exc
    if not isinstance(answer, dict):
        raise StageError("claude stdout is not a JSON object")
    if answer.get("is_error"):
        raise StageError(f"claude reported an error: {str(answer.get('result'))[:500]}")
    if not isinstance(answer.get("result"), str):
        raise StageError("claude answer has no string result")
    findings = last_findings_block(answer["result"])
    if findings is None:
        raise StageError("no findings block in the answer")
    kept = [{k: v for k, v in f.items() if k in FINDING_FIELDS} if isinstance(f, dict) else f
            for f in findings]
    return {"findings": kept, "metrics": metrics_of(answer)}


def main() -> None:
    logging.basicConfig(stream=sys.stderr, format="%(name)s: %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--prompt", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--effort", required=True)
    p.add_argument("--add-dir", action="append", default=[], help="extra readable directory (repeatable)")
    p.add_argument("--claude", default="claude")
    args = p.parse_args()
    try:
        case = json.load(sys.stdin)["case"]
        print(json.dumps(review(args, case)))
    except StageError as exc:
        logging.getLogger("reviewer_stage").error("%s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()

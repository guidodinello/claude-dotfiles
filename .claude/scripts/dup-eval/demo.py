#!/usr/bin/env python3
"""Write a synthetic repository and the files to run the harness on it, into DIR.

    demo.py DIR

Creates DIR/repo (two commits; the second adds code that repeats code from the first),
DIR/cases.json, DIR/arms.json (one arm, the fake stage) and DIR/labels.json. Nothing
here is real: the tests build their fixture with the same function.
"""

import importlib.util
import json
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

dup_eval = load_sibling("dup_eval")
fake_stage = load_sibling("fake_stage")

BASE_FILES: dict[str, str] = {
    "lib/dates.py": 'DEFAULT_TZ = "UTC"\n\n\ndef format_day(value):\n    return value.strftime("%Y-%m-%d")\n',
    "lib/text.py": 'def slugify(text):\n    return "-".join(text.lower().split())\n',
    "lib/rules.py": ('"""Rules for what a calendar date means."""\n\n\ndef display_timezone(clinic):\n'
                     "    # A date is always shown in the clinic's timezone, never the viewer's.\n"
                     '    return clinic.timezone or "UTC"\n'),
}
HEAD_FILES: dict[str, str] = {
    "app/report.py": ('"""Monthly report."""\n\nREPORT_TZ = "UTC"\n\n\ndef format_date(value):\n'
                      '    return value.strftime("%Y-%m-%d")\n\n\ndef slugify_title(title):\n'
                      '    return "-".join(title.lower().split())\n\n\ndef report_timezone(clinic):\n'
                      "    # A date is always shown in the clinic's timezone, never the viewer's.\n"
                      '    return clinic.timezone or "UTC"\n\n\ndef clamp_value(value, low, high):\n'
                      "    return max(low, min(value, high))\n"),
    "app/helpers.py": "def clamp(value, low, high):\n    return max(low, min(value, high))\n",
}
CASE_ID = "demo-pr"

# One expected duplicate per kind of evidence: symbols, lines only, a constant, a rule with
# null symbols and no outside_diff key, and one whose original is inside the diff.
EXPECTED: list[dict[str, Any]] = [
    {"id": "fmt", "kind": "helper", "outside_diff": True, "source": "synthetic",
     "new_file": "app/report.py", "new_symbol": "format_date", "new_lines": [6, 7],
     "existing_file": "lib/dates.py", "existing_symbol": "format_day", "existing_lines": [4, 5]},
    {"id": "slug", "kind": "helper", "outside_diff": True,
     "new_file": "app/report.py", "new_symbol": "slugify_title",
     "existing_file": "lib/text.py", "existing_symbol": "slugify", "existing_lines": [1, 2]},
    {"id": "tz-const", "kind": "constant", "outside_diff": True,
     "new_file": "app/report.py", "new_symbol": "REPORT_TZ",
     "existing_file": "lib/dates.py", "existing_symbol": "DEFAULT_TZ"},
    {"id": "tz-rule", "kind": "rule", "note": "the same decision written twice",
     "new_file": "app/report.py", "new_symbol": None, "new_lines": [14, 16],
     "existing_file": "lib/rules.py", "existing_symbol": None, "existing_lines": [4, 6]},
    {"id": "clamp", "kind": "helper", "outside_diff": False,
     "new_file": "app/report.py", "new_symbol": "clamp_value",
     "existing_file": "app/helpers.py", "existing_symbol": "clamp", "existing_lines": [1, 2]},
]


def run_git(repo: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def write_files(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def build(target: str | Path) -> dict[str, Any]:
    """Create the fixture under `target`; returns {repo, base_sha, head_sha, cases, ...} paths."""
    target = Path(target).resolve()
    repo = target / "repo"
    repo.mkdir(parents=True)
    run_git(repo, "init", "-q", "-b", "main")
    write_files(repo, BASE_FILES)
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "base")
    base_sha = run_git(repo, "rev-parse", "HEAD")
    write_files(repo, HEAD_FILES)
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "head")
    head_sha = run_git(repo, "rev-parse", "HEAD")

    case = {"id": CASE_ID, "repo": str(repo), "base_sha": base_sha, "head_sha": head_sha,
            "pr": 1, "review_at": "synthetic", "expected": EXPECTED}
    arm = {"name": "fake", "needs_base": False,
           "stages": [{"command": ["{py}", "{harness}/fake_stage.py", "--mode", "demo"],
                       "timeout": 60}]}
    # Findings 4 and 6 of the demo arm get a label; the finding key is stable across runs.
    keys = [dup_eval.finding_key(f) for f in fake_stage.DEMO_FINDINGS]
    labels = {f"fake/{CASE_ID}/{keys[4]}": "real", f"fake/{CASE_ID}/{keys[6]}": "expected:tz-rule"}
    paths = {"cases": target / "cases.json", "arms": target / "arms.json",
             "labels": target / "labels.json"}
    paths["cases"].write_text(json.dumps({"cases": [case]}, indent=2) + "\n")
    paths["arms"].write_text(json.dumps({"arms": [arm]}, indent=2) + "\n")
    paths["labels"].write_text(json.dumps(labels, indent=2) + "\n")
    return {"repo": repo, "base_sha": base_sha, "head_sha": head_sha, "case": case, "arm": arm,
            "keys": keys, **paths}


def main(argv: list[str]) -> None:
    if len(argv) != 1:
        sys.exit("usage: demo.py DIR")
    target = Path(argv[0]).expanduser()
    if target.exists() and any(target.iterdir()):
        sys.exit(f"demo.py: {target} exists and is not empty")
    info = build(target)
    print(f"wrote {info['repo']}, {info['cases']}, {info['arms']}, {info['labels']}")


if __name__ == "__main__":
    main(sys.argv[1:])

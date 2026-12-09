#!/usr/bin/env python3
"""Replay past pull requests and score how well each arm finds the duplicates they added.

    dup_eval.py --cases F --arms F --out DIR [--runs N] [--case ID] [--arm NAME]
                [--labels F] [--allow-temp-out]

A case is one past pull request whose duplicates are known (`expected`). An arm is a
list of stages: commands that get the case on stdin (never `expected`) and print
findings as JSON. The harness checks the PR head out into a throwaway directory
without touching the source clone, runs the stages there, scores the findings and
writes `results.json` and `summary.md` to `--out`. See README.md for every format.

Exit status: 0 when the run finished (a stage that failed is data, recorded as an
error), 2 when an input file or an argument is invalid or there is nothing to evaluate.
"""

import argparse
import hashlib
import json
import logging
import math
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn, NotRequired, TypedDict, cast

HARNESS_DIR = Path(__file__).resolve().parent
ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
KINDS = ("helper", "constant", "type", "schema", "test-helper", "rule")
FINDING_FIELDS = {
    "new_file", "new_symbol", "new_lines", "existing_file", "existing_symbol",
    "existing_lines", "reason",
}
STAGE_OUTPUT_FIELDS = {"findings", "metrics"}
DEFAULT_TIMEOUT = 1800
SKIP_NO_BASE = "whole-repository mode not implemented"
TEMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders", "/dev/shm")
OUTSIDE_DIFF_GROUPS = ("true", "false", "absent")

log = logging.getLogger("dup_eval")


class Finding(TypedDict):
    """What a stage reports. Absent and null optional fields are the same: validation drops nulls."""

    new_file: str
    existing_file: str
    reason: str
    new_symbol: NotRequired[str]
    new_lines: NotRequired[list[int]]
    existing_symbol: NotRequired[str]
    existing_lines: NotRequired[list[int]]


class Expected(TypedDict):
    """A known duplicate in a case. Extra keys in the file are allowed and ignored."""

    id: str
    kind: str
    new_file: str
    existing_file: str
    new_symbol: NotRequired[str | None]
    new_lines: NotRequired[list[int] | None]
    existing_symbol: NotRequired[str | None]
    existing_lines: NotRequired[list[int] | None]
    outside_diff: NotRequired[bool | None]
    note: NotRequired[str | None]


class Case(TypedDict):
    """One past pull request. Extra keys in the file are allowed and ignored."""

    id: str
    repo: str
    head_sha: str
    expected: list[Expected]
    base_sha: NotRequired[str | None]


class StageSpec(TypedDict):
    command: list[str]
    timeout: float


class Arm(TypedDict):
    name: str
    needs_base: bool
    stages: list[StageSpec]


Labels = dict[tuple[str, str], dict[str, str]]  # (arm, case) -> {finding key: label}


class ValidationError(Exception):
    """An input file or argument is invalid; the message names the offender."""


class GitError(Exception):
    """A git call the harness needs failed."""


# --------------------------------------------------------------------------- git


def _git_env() -> dict[str, str]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    return env


def git(repo: str | Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run a read-only git command on `repo`; returns the CompletedProcess (bytes)."""
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        capture_output=True, env=_git_env(),
    )


def _git_text(proc: subprocess.CompletedProcess[bytes]) -> str:
    return proc.stderr.decode("utf-8", "replace").strip()[:300]


def is_commit(repo: str, sha: str) -> bool:
    return git(repo, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def path_in_tree(repo: str, sha: str, path: str) -> bool:
    return git(repo, "cat-file", "-e", f"{sha}:{path}").returncode == 0


def is_ancestor(repo: str, base: str, head: str) -> bool:
    proc = git(repo, "merge-base", "--is-ancestor", base, head)
    if proc.returncode not in (0, 1):
        raise GitError(_git_text(proc))
    return proc.returncode == 0


def _safe_members(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo | None:
    """tarfile 'data' filter, but a member it refuses (a link leaving the tree) is skipped."""
    try:
        return tarfile.data_filter(member, dest)
    except tarfile.FilterError:
        return None


def checkout(repo: str, sha: str, dest: Path) -> None:
    """Extract the tree of `sha` into `dest` with `git archive`: no .git, no refs, no worktree."""
    dest.mkdir(parents=True)
    with tempfile.TemporaryFile() as errfile:
        proc = subprocess.Popen(
            ["git", "--no-optional-locks", "-C", str(repo), "archive", "--format=tar", sha],
            stdout=subprocess.PIPE, stderr=errfile, env=_git_env(),
        )
        assert proc.stdout is not None  # stdout=PIPE above
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
                tar.extractall(dest, filter=_safe_members)
        except (tarfile.TarError, OSError) as exc:
            proc.kill()
            proc.wait()
            raise GitError(f"git archive {sha[:12]}: {exc}") from exc
        finally:
            proc.stdout.close()
        rc = proc.wait()
        if rc != 0:
            errfile.seek(0)
            raise GitError(f"git archive {sha[:12]} exited {rc}: "
                           f"{errfile.read().decode('utf-8', 'replace').strip()[:300]}")


def require_expected_paths(case: Case, head: Path) -> None:
    """`git archive` drops export-ignore paths; a case that needs one cannot be scored."""
    for exp in case["expected"]:
        for field in ("new_file", "existing_file"):
            path = exp[field]  # type: ignore[literal-required]
            if not os.path.lexists(head / path):
                raise GitError(f"expected {exp['id']}: {path} is missing from the checkout "
                               "(export-ignore in .gitattributes?)")


def history(case: Case) -> tuple[str, list[dict[str, str]]]:
    """The PR diff and changed files the way the review saw them (base...head)."""
    span = f"{case['base_sha']}...{case['head_sha']}"
    diff = git(case["repo"], "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-M", span)
    names = git(case["repo"], "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z",
                "-M", span)
    for proc in (diff, names):
        if proc.returncode != 0:
            raise GitError(f"git diff {span[:30]}: {_git_text(proc)}")
    changed: list[dict[str, str]] = []
    tokens = names.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(tokens) and tokens[i]:
        status = tokens[i]
        if status[0] in "RC" and i + 2 < len(tokens) + 1:
            changed.append({"status": status, "path": tokens[i + 2], "old_path": tokens[i + 1]})
            i += 3
        else:
            changed.append({"status": status, "path": tokens[i + 1]})
            i += 2
    return diff.stdout.decode("utf-8", "replace"), changed


# ------------------------------------------------------------------- validation


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def bad_lines(value: Any) -> str | None:
    if not (isinstance(value, list) and len(value) == 2 and all(_int(v) for v in value)):
        return "must be [start, end], two integers"
    if not 1 <= value[0] <= value[1]:
        return "must satisfy 1 <= start <= end"
    return None


def bad_rel_path(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return "must be a non-empty string"
    if value.startswith("/") or posixpath.normpath(value) != value or value.startswith("../") \
            or value == "..":
        return "must be a normalised relative posix path"
    return None


def bad_name(value: Any) -> str | None:
    if not isinstance(value, str) or not ID_RE.match(value):
        return "must match [A-Za-z0-9._-]+"
    return None


def load_json(path: str | Path, what: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValidationError(f"{what} file: cannot read {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise ValidationError(f"{what} file: {path} is not valid JSON: {exc}") from exc


def validate_case(raw: Any, index: int, seen: set[str]) -> Case:
    cid = raw.get("id") if isinstance(raw, dict) else None
    label = cid if isinstance(cid, str) and cid else f"#{index}"

    def fail(field: str, why: str) -> NoReturn:
        raise ValidationError(f"case {label}: field {field}: {why}")

    if not isinstance(raw, dict):
        fail("(case)", "must be an object")
    why = bad_name(cid)
    if why or not isinstance(cid, str):
        fail("id", why or "must be a string")
    if cid in seen:
        fail("id", "duplicate case id")
    seen.add(cid)

    repo = raw.get("repo")
    if not isinstance(repo, str) or not os.path.isabs(repo):
        fail("repo", "must be an absolute path")
    if not os.path.isdir(repo) or git(repo, "rev-parse", "--git-dir").returncode != 0:
        fail("repo", f"not a git repository: {repo}")

    head = raw.get("head_sha")
    if not isinstance(head, str) or not SHA_RE.match(head) or not is_commit(repo, head):
        fail("head_sha", "does not resolve to a commit in the repo")
    base = raw.get("base_sha")
    if base is not None:
        if not isinstance(base, str) or not SHA_RE.match(base) or not is_commit(repo, base):
            fail("base_sha", "does not resolve to a commit in the repo")
        try:
            if not is_ancestor(repo, base, head):
                fail("base_sha", "is not an ancestor of head_sha")
        except GitError as exc:
            fail("base_sha", f"cannot check ancestry: {exc}")

    expected = raw.get("expected")
    if not isinstance(expected, list):
        fail("expected", "must be a list")
    seen_expected: set[str] = set()
    for i, exp in enumerate(expected):
        validate_expected(exp, i, seen_expected, repo, head, fail)
    return cast(Case, dict(raw, repo=repo))


def validate_expected(exp: Any, i: int, seen: set[str], repo: str, head: str,
                      fail: Callable[[str, str], NoReturn]) -> None:
    where = f"expected[{i}]"
    if not isinstance(exp, dict):
        fail(where, "must be an object")
    why = bad_name(exp.get("id"))
    if why or not isinstance(exp["id"], str):
        fail(f"{where}.id", why or "must be a string")
    if exp["id"] in seen:
        fail(f"{where}.id", "duplicate expected id in this case")
    seen.add(exp["id"])
    for side in ("new", "existing"):
        field = f"{side}_file"
        value = exp.get(field)
        why = bad_rel_path(value)
        if why or not isinstance(value, str):
            fail(f"{where}.{field}", why or "must be a string")
        if not path_in_tree(repo, head, value):
            fail(f"{where}.{field}", f"{value} is not in the head tree")
        symbol = exp.get(f"{side}_symbol")
        if symbol is not None and (not isinstance(symbol, str) or not symbol):
            fail(f"{where}.{side}_symbol", "must be a non-empty string")
        lines = exp.get(f"{side}_lines")
        if lines is not None and bad_lines(lines):
            fail(f"{where}.{side}_lines", str(bad_lines(lines)))
    if exp.get("existing_symbol") is None and exp.get("existing_lines") is None:
        fail(where, "the existing side needs existing_symbol or existing_lines "
                    "(for a rule: existing_lines)")
    if exp.get("kind") not in KINDS:
        fail(f"{where}.kind", f"must be one of {', '.join(KINDS)}")
    if exp["kind"] == "rule" and exp.get("existing_lines") is None:
        fail(f"{where}.existing_lines", "a rule has no symbol to match on, so it needs existing_lines")
    if exp.get("note") is not None and not isinstance(exp["note"], str):
        fail(f"{where}.note", "must be a string")
    if exp.get("outside_diff") is not None and not isinstance(exp["outside_diff"], bool):
        fail(f"{where}.outside_diff", "must be true, false or null")


def validate_cases(data: Any) -> list[Case]:
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValidationError('cases file: field cases: must be a list under the key "cases"')
    seen: set[str] = set()
    return [validate_case(raw, i, seen) for i, raw in enumerate(data["cases"])]


def validate_arms(data: Any) -> list[Arm]:
    if not isinstance(data, dict) or not isinstance(data.get("arms"), list):
        raise ValidationError('arms file: field arms: must be a list under the key "arms"')
    arms: list[Arm] = []
    seen: set[str] = set()
    for index, raw in enumerate(data["arms"]):
        name = raw.get("name") if isinstance(raw, dict) else None
        label = name if isinstance(name, str) and name else f"#{index}"

        def fail(field: str, why: str, label: str = label) -> NoReturn:
            raise ValidationError(f"arm {label}: field {field}: {why}")

        if not isinstance(raw, dict):
            fail("(arm)", "must be an object")
        why = bad_name(name)
        if why or not isinstance(name, str):
            fail("name", why or "must be a string")
        if name in seen:
            fail("name", "duplicate arm name")
        seen.add(name)
        for key in raw:
            if key not in {"name", "needs_base", "stages"}:
                fail(key, "unknown field")
        needs_base = raw.get("needs_base", False)
        if not isinstance(needs_base, bool):
            fail("needs_base", "must be true or false")
        stages = raw.get("stages")
        if not isinstance(stages, list) or not stages:
            fail("stages", "must be a non-empty list")
        clean: list[StageSpec] = []
        for j, stage in enumerate(stages):
            where = f"stages[{j}]"
            if not isinstance(stage, dict):
                fail(where, "must be an object")
            for key in stage:
                if key not in {"command", "timeout"}:
                    fail(f"{where}.{key}", "unknown field")
            command = stage.get("command")
            if not (isinstance(command, list) and command
                    and all(isinstance(t, str) and t for t in command)):
                fail(f"{where}.command", "must be a non-empty list of non-empty strings (argv, no shell)")
            timeout = stage.get("timeout", DEFAULT_TIMEOUT)
            if not _number(timeout) or not timeout > 0 or not math.isfinite(timeout):
                fail(f"{where}.timeout", "must be a positive number of seconds")
            clean.append({"command": command, "timeout": timeout})
        arms.append({"name": name, "needs_base": needs_base, "stages": clean})
    return arms


def validate_labels(data: Any, cases: list[Case], arms: list[Arm],
                    warn: Callable[[str], None]) -> Labels:
    """Returns {(arm, case): {finding key: label}}; unknown arms/cases are dropped with a warning."""
    if not isinstance(data, dict):
        raise ValidationError("labels file: must be an object of <arm>/<case>/<key> -> label")
    by_case = {c["id"]: {e["id"] for e in c["expected"]} for c in cases}
    arm_names = {a["name"] for a in arms}
    out: Labels = {}
    for key, value in data.items():
        parts = key.split("/")
        if len(parts) != 3 or not all(parts):
            raise ValidationError(f"label {key}: key must be <arm>/<case>/<finding key>")
        arm, case, fkey = parts
        is_expected = isinstance(value, str) and value.startswith("expected:")
        if value not in ("real", "false") and not is_expected:
            raise ValidationError(f"label {key}: value must be real, false or expected:<id>")
        if arm not in arm_names or case not in by_case:
            warn(f"label {key}: unknown {'arm' if arm not in arm_names else 'case'}, ignored")
            continue
        if is_expected and value[len("expected:"):] not in by_case[case]:
            raise ValidationError(f"label {key}: case {case} has no expected id "
                                  f"{value[len('expected:'):]!r}")
        out.setdefault((arm, case), {})[fkey] = value
    return out


def repo_roots() -> list[Path]:
    """Folders --out may never be in: this harness's own repo."""
    roots = [HARNESS_DIR]
    proc = subprocess.run(["git", "-C", str(HARNESS_DIR), "rev-parse", "--show-toplevel"],
                          capture_output=True, env=_git_env())
    if proc.returncode == 0:
        roots.append(Path(proc.stdout.decode().strip()).resolve())
    return roots


def check_out(out: str | Path, cases: list[Case], allow_temp: bool) -> Path:
    resolved = Path(out).resolve()
    for root in repo_roots():
        if resolved.is_relative_to(root):
            raise ValidationError(f"--out {resolved} is inside this repo ({root}); "
                                  "outputs belong in a directory of your own")
    for case in cases:
        if resolved.is_relative_to(Path(case["repo"]).resolve()):
            raise ValidationError(f"--out {resolved} is inside the clone of case {case['id']}")
    if not allow_temp:
        temps = {Path(tempfile.gettempdir()).resolve()}
        temps.update(Path(t).resolve() for t in TEMP_ROOTS)
        if any(resolved.is_relative_to(t) for t in temps):
            raise ValidationError(f"--out {resolved} is under a temp directory, which gets wiped; "
                                  "pick a persistent one (--allow-temp-out is for tests and demos)")
    if resolved.exists() and (not resolved.is_dir() or any(resolved.iterdir())):
        raise ValidationError(f"--out {resolved} exists and is not an empty directory")
    return resolved


# --------------------------------------------------------------------- findings


def normalise_path(value: Any, roots: Sequence[str]) -> str:
    """Relative posix path from a finding path; absolute paths must sit under a known root."""
    if not isinstance(value, str) or not value:
        raise ValueError("must be a non-empty string")
    if value.startswith("/"):
        for root in sorted(roots, key=len, reverse=True):
            prefix = root.rstrip("/") + "/"
            if value.startswith(prefix):
                value = value[len(prefix):]
                break
        else:
            raise ValueError(f"absolute path outside the checkout: {value}")
    norm = posixpath.normpath(value)
    if norm in (".", "..") or norm.startswith("../") or norm.startswith("/"):
        raise ValueError(f"path escapes the repository root: {value}")
    return norm


def validate_finding(raw: Any, roots: Sequence[str]) -> Finding:
    if not isinstance(raw, dict):
        raise ValueError("a finding must be an object")
    for key in raw:
        if key not in FINDING_FIELDS:
            raise ValueError(f"unknown finding field {key!r}")
    out: dict[str, Any] = {}
    for field in ("new_file", "existing_file"):
        if raw.get(field) is None:
            raise ValueError(f"missing {field}")
        try:
            out[field] = normalise_path(raw[field], roots)
        except ValueError as exc:
            raise ValueError(f"{field}: {exc}") from exc
    reason = raw.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("reason must be a non-empty string")
    out["reason"] = reason
    for side in ("new", "existing"):
        symbol = raw.get(f"{side}_symbol")
        if symbol is not None:
            if not isinstance(symbol, str) or not symbol:
                raise ValueError(f"{side}_symbol must be a non-empty string")
            out[f"{side}_symbol"] = symbol
        lines = raw.get(f"{side}_lines")
        if lines is not None:
            if bad_lines(lines):
                raise ValueError(f"{side}_lines {bad_lines(lines)}")
            out[f"{side}_lines"] = list(lines)
    return cast(Finding, out)


def parse_stage_output(text: str, roots: Sequence[str]) -> tuple[list[Finding], dict[str, float]]:
    """stdout of a stage -> (findings, metrics); ValueError names what is wrong."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"stdout is not JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise ValueError('stdout must be an object with a "findings" list')
    for key in data:
        if key not in STAGE_OUTPUT_FIELDS:
            raise ValueError(f"unknown top-level field {key!r}")
    findings: list[Finding] = []
    for i, raw in enumerate(data["findings"]):
        try:
            findings.append(validate_finding(raw, roots))
        except ValueError as exc:
            raise ValueError(f"finding {i}: {exc}") from exc
    metrics = data.get("metrics", {})
    if not isinstance(metrics, dict) or not all(
            isinstance(k, str) and _number(v) and math.isfinite(v) for k, v in metrics.items()):
        raise ValueError("metrics must be an object of string -> finite number")
    return findings, dict(metrics)


def finding_key(f: Finding) -> str:
    parts = [f["new_file"], f.get("new_symbol", ""), f["existing_file"], f.get("existing_symbol", "")]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]


# ---------------------------------------------------------------------- scoring


def symbols_match(a: str, b: str) -> bool:
    """Equal, or one is the other's qualified suffix on a '.' or '::' boundary."""
    if a == b:
        return True
    for long, short in ((a, b), (b, a)):
        if long.endswith("." + short) or long.endswith("::" + short):
            return True
    return False


def lines_overlap(a: Sequence[int], b: Sequence[int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def matches(f: Finding, e: Expected) -> bool:
    """Does finding `f` catch expected duplicate `e`? Fails closed when evidence is missing."""
    if f["new_file"] != e["new_file"] or f["existing_file"] != e["existing_file"]:
        return False
    fs, es = f.get("existing_symbol"), e.get("existing_symbol")
    if fs and es:
        return symbols_match(fs, es)
    fl, el = f.get("existing_lines"), e.get("existing_lines")
    if fl and el:
        return lines_overlap(fl, el)
    return False


def assign(findings: Sequence[Finding], expected: Sequence[Expected]) -> dict[int, int]:
    """Maximum bipartite matching (augmenting paths), in input order. Returns {finding idx: expected idx}."""
    edges = [[j for j, e in enumerate(expected) if matches(f, e)] for f in findings]
    owner: dict[int, int] = {}  # expected idx -> finding idx

    def augment(i: int, seen: set[int]) -> bool:
        for j in edges[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or augment(owner[j], seen):
                owner[j] = i
                return True
        return False

    for i in range(len(findings)):
        augment(i, set())
    return {i: j for j, i in owner.items()}


def score_run(findings: Sequence[Finding], expected: Sequence[Expected],
              labels: dict[str, str]) -> dict[str, Any]:
    """Outcome of one ok run. `labels` maps finding key -> real | false | expected:<id>."""
    assigned = assign(findings, expected)
    caught_det = {expected[j]["id"] for j in assigned.values()}
    caught_adj: set[str] = set()
    redundant: dict[str, list[Finding]] = {}
    unmatched: dict[str, dict[str, Any]] = {}
    for i, f in enumerate(findings):
        key = finding_key(f)
        if i in assigned:
            continue
        label = labels.get(key)
        target = label[len("expected:"):] if label and label.startswith("expected:") else None
        if target is not None and target not in caught_det and target not in caught_adj:
            caught_adj.add(target)
        elif target is not None or any(matches(f, e) for e in expected):
            redundant.setdefault(key, []).append(f)
        else:
            entry = unmatched.setdefault(key, {"label": label if label in ("real", "false") else None,
                                               "findings": []})
            entry["findings"].append(f)
    order = [e["id"] for e in expected]
    return {
        "caught_deterministic": [i for i in order if i in caught_det],
        "caught_adjudicated": [i for i in order if i in caught_adj],
        "missed": [i for i in order if i not in caught_det and i not in caught_adj],
        "redundant": redundant,
        "unmatched": unmatched,
    }


# ------------------------------------------------------------------ stage running


def py_launcher() -> str:
    launcher = HARNESS_DIR.parent / "py"
    return str(launcher) if launcher.exists() else sys.executable


def expand(token: str, arms_dir: Path) -> str:
    return (token.replace("{harness}", str(HARNESS_DIR)).replace("{py}", py_launcher())
            .replace("{arms_dir}", str(arms_dir)))


def _kill_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_stage(argv: list[str], cwd: Path, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Run one stage; returns {exit_code, stdout, stderr, wall_seconds, error}."""
    started = time.monotonic()
    result: dict[str, Any] = {"exit_code": None, "stdout": b"", "stderr": b"", "error": None}
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        result["error"] = f"cannot start {argv[0]}: {exc.strerror or exc}"
        result["wall_seconds"] = time.monotonic() - started
        return result
    try:
        out, err = proc.communicate(json.dumps(payload).encode(), timeout=timeout)
        result.update(stdout=out, stderr=err, exit_code=proc.returncode)
        if proc.returncode != 0:
            result["error"] = f"exit code {proc.returncode}"
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        out, err = proc.communicate()
        result.update(stdout=out, stderr=err, error=f"timed out after {timeout:g}s")
    except BaseException:  # a signal arrives as SystemExit, Ctrl-C as KeyboardInterrupt
        _kill_group(proc)
        proc.wait()
        raise
    result["wall_seconds"] = time.monotonic() - started
    return result


def _write_stage_files(run_dir: Path, j: int, argv: list[str], res: dict[str, Any],
                       metrics: dict[str, float]) -> None:
    base = run_dir / f"stage-{j}"
    base.with_suffix(".stdout").write_bytes(res["stdout"])
    base.with_suffix(".stderr").write_bytes(res["stderr"])
    meta = {"argv": argv, "exit_code": res["exit_code"], "wall_seconds": round(res["wall_seconds"], 3),
            "error": res["error"], "metrics": metrics}
    base.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2) + "\n")


def execute_run(case: Case, arm: Arm, k: int, arms_dir: Path,
                out_dir: Path) -> tuple[dict[str, Any], list[Finding] | None]:
    """Run every stage of `arm` on `case` once. Returns (record, final findings or None)."""
    record: dict[str, Any] = {"run": k, "status": "ok", "stages": [], "wall_seconds": 0.0}
    run_dir = out_dir / "raw" / arm["name"] / case["id"] / f"run-{k}"
    tmp = Path(tempfile.mkdtemp(prefix="dup-eval-"))
    findings: list[Finding] | None = None
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        head = tmp / "head"
        checkout(case["repo"], case["head_sha"], head)
        require_expected_paths(case, head)
        base = None
        roots = {str(head), os.path.realpath(head)}
        if arm["needs_base"]:
            base = tmp / "base"
            checkout(case["repo"], str(case["base_sha"]), base)
            roots |= {str(base), os.path.realpath(base)}
        diff, changed = history(case)
        previous: list[Finding] | None = None
        for j, stage in enumerate(arm["stages"], 1):
            argv = [expand(t, arms_dir) for t in stage["command"]]
            case_in: dict[str, Any] = {
                "id": case["id"], "base_sha": case["base_sha"], "head_sha": case["head_sha"],
                "checkout": str(head), "diff": diff, "changed_files": changed}
            if base is not None:
                case_in["base_dir"] = str(base)
            res = run_stage(argv, head, {"case": case_in, "previous_findings": previous},
                            stage["timeout"])
            error = res["error"]
            stage_findings: list[Finding] | None = None
            metrics: dict[str, float] = {}
            if error is None:
                try:
                    stage_findings, metrics = parse_stage_output(res["stdout"].decode("utf-8", "replace"),
                                                                 sorted(roots))
                except ValueError as exc:
                    error = str(exc)
            res["error"] = error
            _write_stage_files(run_dir, j, argv, res, metrics)
            record["stages"].append({"metrics": metrics, "wall_seconds": round(res["wall_seconds"], 3)})
            record["wall_seconds"] += res["wall_seconds"]
            if error is not None:
                record.update(status="error", error=f"stage {j}: {error}")
                break
            previous = findings = stage_findings
        if record["status"] != "ok":
            findings = None
    except GitError as exc:
        record.update(status="error", error=f"checkout: {exc}")
    except OSError as exc:
        record.update(status="error", error=f"writing the run's files: {exc}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    record["wall_seconds"] = round(record["wall_seconds"], 3)
    return record, findings


# ---------------------------------------------------------------------- results


def expected_table(case: Case, runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per expected id: how many ok runs caught it, deterministically and by adjudication."""
    ok = [r for r in runs if r["status"] == "ok"]
    return {
        e["id"]: {
            "caught_deterministic": sum(e["id"] in r["caught_deterministic"] for r in ok),
            "caught_adjudicated": sum(e["id"] in r["caught_adjudicated"] for r in ok),
            "ok_runs": len(ok),
            "errors": len(runs) - len(ok),
            "kind": e["kind"],
            "outside_diff": e.get("outside_diff"),
        }
        for e in case["expected"]
    }


def outside_diff_group(expected: Expected) -> str:
    """null counts as absent: the case file did not say whether the duplicate is outside the diff."""
    flag = expected.get("outside_diff")
    return "absent" if flag is None else str(flag).lower()


def arm_totals(case_results: dict[str, dict[str, Any]], cases_by_id: dict[str, Case]) -> dict[str, Any]:
    """Caught, expected and unmatched count ok runs only. Wall time and metrics count every run,
    errored ones too: they are what the arm cost."""
    totals: dict[str, Any] = {
        "expected": 0, "caught_deterministic": 0, "caught_adjudicated": 0,
        "unmatched_real": 0, "unmatched_false": 0, "unmatched_unlabelled": 0,
        "ok_runs": 0, "errors": 0, "wall_seconds": 0.0, "metrics": {},
        "by_outside_diff": {name: {"expected": 0, "caught_deterministic": 0, "caught_adjudicated": 0}
                            for name in OUTSIDE_DIFF_GROUPS}}
    for cid, data in case_results.items():
        for run in data["runs"]:
            totals["wall_seconds"] += run["wall_seconds"]
            for stage in run["stages"]:
                for name, value in stage["metrics"].items():
                    totals["metrics"][name] = totals["metrics"].get(name, 0) + value
            if run["status"] != "ok":
                totals["errors"] += 1
                continue
            totals["ok_runs"] += 1
            totals["expected"] += len(cases_by_id[cid]["expected"])
            totals["caught_deterministic"] += len(run["caught_deterministic"])
            totals["caught_adjudicated"] += len(run["caught_adjudicated"])
            for e in cases_by_id[cid]["expected"]:
                group = totals["by_outside_diff"][outside_diff_group(e)]
                group["expected"] += 1
                group["caught_deterministic"] += e["id"] in run["caught_deterministic"]
                group["caught_adjudicated"] += e["id"] in run["caught_adjudicated"]
            for entry in run["unmatched"].values():
                name = {"real": "real", "false": "false"}.get(entry["label"], "unlabelled")
                totals[f"unmatched_{name}"] += len(entry["findings"])
    totals["wall_seconds"] = round(totals["wall_seconds"], 3)
    return totals


def _fmt(value: Any) -> str:
    return f"{value:.6g}" if isinstance(value, float) else str(value)


def render_summary(results: dict[str, Any], runs: int) -> str:
    arms = results["arms"]
    metric_names = sorted({m for a in arms.values() for m in a["totals"]["metrics"]})
    header = ["Arm", "Caught det. / expected", "Caught adj.", "Unmatched real", "Unmatched false",
              "Unmatched unlabelled", "Errors", "Wall time", *metric_names]
    lines = ["# dup-eval summary", ""]
    if not results["complete"]:
        lines += ["**Incomplete: the run was interrupted. These are the runs that finished.**", ""]
    lines += [f"Runs per case and arm: {runs}. Errored runs are excluded from caught and expected;"
              " their wall time and metrics still count, as they were spent.",
              "Adjudicated catches (from the labels file) are counted apart from deterministic ones.", ""]
    for skipped in results["cases_skipped"]:
        lines.append(f"- case {skipped['case']} skipped: {skipped['reason']}")
    if results["cases_skipped"]:
        lines.append("")
    lines += ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    for name, data in arms.items():
        t = data["totals"]
        row = [name, f"{t['caught_deterministic']} / {t['expected']}", t["caught_adjudicated"],
               t["unmatched_real"], t["unmatched_false"], t["unmatched_unlabelled"], t["errors"],
               f"{t['wall_seconds']:.1f}s", *[_fmt(t["metrics"].get(m, 0)) for m in metric_names]]
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    lines += ["", "## Caught by outside_diff", "",
              "Cell: `det caught / expected`, plus `+ k adj` for adjudicated catches. "
              "`absent` is a duplicate whose case does not say (missing or null).", "",
              "| Arm | outside_diff true | outside_diff false | outside_diff absent |",
              "|---|---|---|---|"]
    for name, data in arms.items():
        cells = []
        for group in OUTSIDE_DIFF_GROUPS:
            g = data["totals"]["by_outside_diff"][group]
            cells.append(f"{g['caught_deterministic']} / {g['expected']}"
                         + (f" + {g['caught_adjudicated']} adj" if g["caught_adjudicated"] else ""))
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    if runs > 1:
        lines += ["", "## Per expected duplicate", "",
                  "Cell: `det k1 + adj k2 / ok runs`, plus `e err` when runs errored.", "",
                  "| Expected duplicate | " + " | ".join(arms) + " |",
                  "|" + "|".join(["---"] * (len(arms) + 1)) + "|"]
        rows: dict[str, dict[str, str]] = {}
        for arm, data in arms.items():
            for cid, cdata in data["cases"].items():
                for eid, cell in cdata["expected"].items():
                    text = (f"det {cell['caught_deterministic']} + adj {cell['caught_adjudicated']}"
                            f" / {cell['ok_runs']}")
                    if cell["errors"]:
                        text += f", {cell['errors']} err"
                    rows.setdefault(f"{cid}/{eid}", {})[arm] = text
        for ident, cells_by_arm in rows.items():
            lines.append(f"| {ident} | " + " | ".join(cells_by_arm.get(a, "") for a in arms) + " |")
    return "\n".join(lines) + "\n"


def write_outputs(results: dict[str, Any], cases_by_id: dict[str, Case], out: Path, runs: int) -> str:
    """Fill in the derived numbers and write results.json and summary.md; works on a partial run."""
    for data in results["arms"].values():
        for cid, case_data in data["cases"].items():
            case_data["expected"] = expected_table(cases_by_id[cid], case_data["runs"])
        data["totals"] = arm_totals(data["cases"], cases_by_id)
    summary = render_summary(results, runs)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    (out / "summary.md").write_text(summary)
    return summary


# ------------------------------------------------------------------------- main


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Replay past PRs and score duplicate-finding arms.")
    p.add_argument("--cases", required=True)
    p.add_argument("--arms", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--case", action="append", help="only this case id (repeatable)")
    p.add_argument("--arm", action="append", help="only this arm name (repeatable)")
    p.add_argument("--labels")
    p.add_argument("--allow-temp-out", action="store_true",
                   help="accept an --out under a temp dir (tests and demos only)")
    return p.parse_args(argv)


def _on_signal(signum: int, frame: FrameType | None) -> NoReturn:
    sys.exit(128 + signum)  # unwinds through the finally blocks that kill stages and delete checkouts


def run(args: argparse.Namespace) -> int:
    if args.runs < 1:
        raise ValidationError("--runs must be at least 1")
    cases = validate_cases(load_json(args.cases, "cases"))
    arms = validate_arms(load_json(args.arms, "arms"))
    labels = (validate_labels(load_json(args.labels, "labels"), cases, arms, log.warning)
              if args.labels else {})
    for flag, wanted, known in (("--case", args.case, {c["id"] for c in cases}),
                                ("--arm", args.arm, {a["name"] for a in arms})):
        for name in wanted or []:
            if name not in known:
                raise ValidationError(f"{flag} {name}: no such id in the file")
    out = check_out(args.out, cases, args.allow_temp_out)

    arms_dir = Path(args.arms).resolve().parent
    cases_by_id = {c["id"]: c for c in cases}
    selected_cases = [c for c in cases if not args.case or c["id"] in args.case]
    selected_arms = [a for a in arms if not args.arm or a["name"] in args.arm]
    skipped = [{"case": c["id"], "reason": SKIP_NO_BASE} for c in selected_cases if not c.get("base_sha")]
    runnable = [c for c in selected_cases if c.get("base_sha")]
    if not runnable or not selected_arms:
        # fail closed: a "0 / 0" table is indistinguishable from a real result
        raise ValidationError(
            f"nothing to evaluate: {len(runnable)} runnable case(s) ({len(skipped)} skipped for lacking "
            f"base_sha) and {len(selected_arms)} arm(s) selected")
    out.mkdir(parents=True, exist_ok=True)

    results: dict[str, Any] = {"runs_per_case": args.runs, "complete": False,
                               "cases_skipped": skipped, "arms": {}}
    try:
        for arm in selected_arms:
            case_results: dict[str, dict[str, Any]] = {}
            results["arms"][arm["name"]] = {"cases": case_results}
            for case in runnable:
                runs: list[dict[str, Any]] = []
                case_results[case["id"]] = {"runs": runs}
                for k in range(1, args.runs + 1):
                    record, findings = execute_run(case, arm, k, arms_dir, out)
                    if record["status"] == "ok":
                        record.update(score_run(cast(list[Finding], findings), case["expected"],
                                                labels.get((arm["name"], case["id"]), {})))
                    log.info("%s / %s / run %d: %s%s", arm["name"], case["id"], k, record["status"],
                             f" ({record['error']})" if record["status"] == "error" else "")
                    runs.append(record)
        results["complete"] = True
    finally:
        # also on a signal or a crash: finished runs were paid for and must stay scorable
        summary = write_outputs(results, cases_by_id, out, args.runs)
        print(summary, end="")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s: %(message)s")
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _on_signal)
    try:
        return run(args)
    except ValidationError as exc:
        log.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())

"""Shared helpers for wstat.py, wwatch2.py and wplan.py: find a Claude Code session's
transcript from its working directory and read the worker's state out of it.
wlaunch.py and in-worktree's worker_plan.py read the worker's plan through it too.

Claude Code stores a session's transcripts in
  ${CLAUDE_CONFIG_DIR:-~/.claude}/projects/<cwd with every non-alphanumeric char as "-">/
and, when that name exceeds 200 chars, keeps the first 200 plus "-<hash>".
"""
import glob
import hashlib
import json
import os
import re

MAX_NAME = 200
ORCA_WORKSPACES = os.environ.get("ORCA_WORKSPACES", os.path.expanduser("~/orca/workspaces"))


def projects_dir():
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return os.path.join(config, "projects")


def sanitize(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def first_cwd(project):
    for f in glob.glob(os.path.join(project, "*.jsonl")):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        cwd = json.loads(line).get("cwd")
                    except (ValueError, AttributeError):
                        continue
                    if cwd:
                        return cwd
        except OSError:
            continue
    return None


def _for_path(path):
    base = projects_dir()
    name = sanitize(path)
    if len(name) <= MAX_NAME:
        return os.path.join(base, name)
    matches = glob.glob(os.path.join(base, glob.escape(name[:MAX_NAME]) + "-*"))
    for m in matches:
        if first_cwd(m) == path:
            return m
    return matches[0] if len(matches) == 1 else None


def resolve(arg):
    """Transcript dir for a worktree path, a transcript dir name, or a name relative to
    $ORCA_WORKSPACES (the old "<repo>-<worktree>" argument). May not exist yet."""
    base = projects_dir()
    looks_like_path = os.sep in arg or arg.startswith("~") or os.path.isdir(arg)
    if looks_like_path:
        path = os.path.abspath(os.path.expanduser(arg))
        candidates = [path, os.path.realpath(path)]
        for p in candidates:
            d = _for_path(p)
            if d and os.path.isdir(d):
                return d
        return _for_path(path) or os.path.join(base, sanitize(path))
    if os.path.isdir(os.path.join(base, arg)):
        return os.path.join(base, arg)
    return os.path.join(base, sanitize(ORCA_WORKSPACES) + "-" + arg)


def latest(project):
    """Newest main-session transcript in a project dir, or None before the first write."""
    files = glob.glob(os.path.join(project, "*.jsonl"))
    return max(files, key=os.path.getmtime) if files else None


def rows(transcript):
    out = []
    with open(transcript, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def state(transcript):
    """(pending tool_use block or None, last assistant text, row count)."""
    rs = rows(transcript)
    answered = set()
    for r in rs:
        content = (r.get("message") or {}).get("content")
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    answered.add(b.get("tool_use_id"))
    pending, last_text = None, ""
    for r in rs:
        m = r.get("message") or {}
        if m.get("role") != "assistant":
            continue
        for b in m.get("content") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and b.get("text", "").strip():
                last_text = b["text"]
            if b.get("type") == "tool_use" and b.get("id") not in answered:
                pending = b
    return pending, last_text, len(rs)


def plans_dir():
    return os.path.join(os.path.dirname(projects_dir()), "plans")


class PlanRefused(ValueError):
    """The session names a plan file that must not be read, so no plan text can be trusted."""


def is_plan_file(path):
    """A `.md` file under <config>/plans/, with symlinks and `..` resolved. A transcript
    names the path and its content is handed to another session, so nothing else counts."""
    if not isinstance(path, str) or not path:
        return False
    real = os.path.realpath(path)
    return real.endswith(".md") and real.startswith(os.path.realpath(plans_dir()) + os.sep)


def latest_plan(transcript):
    """The plan on the session's plan menu, or None. Raises PlanRefused.

    Claude Code keeps the plan in a file under <config>/plans/ and shows that file on the
    menu. The transcript is not a reliable copy of it: while the menu waits, the
    ExitPlanMode call has an empty input, and after a revision its `plan` field can still
    hold the previous plan. So the file wins whenever the transcript names one (an
    ExitPlanMode planFilePath, or a Write/Edit), read as it is now; only a path that
    is_plan_file accepts counts. A non-empty ExitPlanMode `plan` is the fallback, for
    transcripts without a plan file. A planFilePath that is not accepted refuses the plan
    until a later one is: the fallback could be the previous plan.
    """
    text, path, refused = None, None, None
    for r in rows(transcript):
        m = r.get("message") or {}
        if m.get("role") != "assistant":
            continue
        for b in m.get("content") or []:
            if not (isinstance(b, dict) and b.get("type") == "tool_use"):
                continue
            inp = b.get("input") or {}
            candidate = None
            if b.get("name") == "ExitPlanMode":
                text = inp.get("plan") or text
                candidate = inp.get("planFilePath")
                if candidate:
                    refused = None if is_plan_file(candidate) else candidate
            elif b.get("name") in ("Write", "Edit", "MultiEdit"):
                candidate = inp.get("file_path")
            if is_plan_file(candidate):
                path = candidate
    if refused:
        raise PlanRefused(
            f"the plan file {refused} is not a .md file under {plans_dir()} (is `plansDirectory` "
            "set?). It is not read, and the transcript's own copy of the plan can be older"
        )
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                content = fh.read()
            if content:
                return content
        except OSError:
            pass
    return text


def plan_sha(plan):
    """Short hash that names one version of a plan. wplan.py and worker_plan.py print it, and
    wlaunch.py and worker_plan.py refuse to act on a plan with another one."""
    return hashlib.sha256(plan.encode("utf-8")).hexdigest()[:12]


def subagent_mtime(transcript):
    subs = glob.glob(os.path.join(transcript[: -len(".jsonl")], "subagents", "*.jsonl"))
    return max((os.path.getmtime(x) for x in subs), default=0)


GH_PR_CREATE = re.compile(r"\bgh\s+pr\s+create\b")
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")


def _result_text(content):
    """A tool_result's content is a string or a list of text blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def own_pr_urls(transcript):
    """PR URLs printed by the worker's own `gh pr create` calls, in order, no duplicates.

    Reads the main transcript and its subagent transcripts (a writer subagent may open the
    PR). A URL that merely appears in text, a `gh pr view` result or a `pr-link` row does not
    count: a reviewer session sharing the worktree can show those.
    """
    subs = sorted(glob.glob(os.path.join(transcript[: -len(".jsonl")], "subagents", "*.jsonl")))
    urls = []
    for path in [transcript, *subs]:
        creates = set()
        for r in rows(path):
            content = (r.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if (
                    b.get("type") == "tool_use"
                    and b.get("name") == "Bash"
                    and GH_PR_CREATE.search((b.get("input") or {}).get("command") or "")
                ):
                    creates.add(b.get("id"))
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in creates:
                    for url in PR_URL.findall(_result_text(b.get("content"))):
                        if url not in urls:
                            urls.append(url)
    return urls

#!/usr/bin/env python3
"""Stage for dup_eval.py, filter: a small local model judges each candidate pair.

    ollama_judge_stage.py --model NAME [--api decision|chat] [--host URL] [--prompt FILE]
                          [--context-lines 0] [--min-same-probability X] [--max-code-lines N]

Takes `previous_findings` (the candidates of an earlier stage), reads both sides' code from the
checkout (the current directory) by file and line range, and asks one question of a local
Ollama model: do the two pieces of code define the same thing or encode the same decision, so
that one should reuse the other? It emits the findings judged "same", with the model's answer
appended to `reason`. A pair it cannot judge is kept, never silently dropped.

No `previous_findings` (the stage used first in an arm) is an error exit, and so is a server
that is unreachable, a model that is not pulled or lacks the capability `--api` needs, or an
HTTP error other than the 400 or 413 a too-long prompt gets. With the default --host nothing
leaves the machine; --host sends the code wherever it points.

--api decision (default): POST /v1/systemone, the "decision" capability. The model picks a
label and returns the probability of each, which is where --min-same-probability comes from.
--api chat: POST /api/chat with a JSON-schema `format`, for a model with the "completion"
capability.
"""

import argparse
import importlib.util
import json
import logging
import sys
import time
from dataclasses import dataclass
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

client = load_sibling("ollama_client")
FINDING_FIELDS: set[str] = load_sibling("dup_eval").FINDING_FIELDS
OllamaError = client.OllamaError
StageError = client.StageError

log = logging.getLogger("ollama_judge_stage")

QUESTION = ("Do these two pieces of code define the same thing or encode the same decision, "
            "so that one should reuse the other?")
CRITERIA = {
    "same": "One could replace the other with little or no change in behaviour: the same helper, "
            "constant, type, schema or rule written twice.",
    "different": "They only look alike, share vocabulary or shape, or do different things.",
}
VERDICTS = tuple(CRITERIA)
API_CAPABILITY = {"decision": "decision", "chat": "completion"}
CHAT_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)}, "reason": {"type": "string"}},
    "required": ["verdict", "reason"],
}
CHAT_RETRY_NOTE = "Answer only with the JSON object {verdict, reason}."
CHAT_SUFFIX = ('\n\nAnswer with a JSON object: "verdict" is "same" or "different", "reason" is one '
               "short sentence.")
CHAT_SEEDS = (42, 43)  # the retry gets a different, fixed seed
MIN_PAIRS_FOR_GUARD = 3
REASON_LIMIT = 300
# What a prompt over the model's limits gets: 400 over the token context, 413 over the request
# size (64 KiB of text and schema). Decided by the status, never by the error text.
TOO_LONG_STATUSES = (400, 413)

DEFAULT_PROMPT = """You compare two pieces of code from one repository. The first was added by a \
pull request; the second already existed.

{question}
Answer "same" only when one could replace the other with little or no change in behaviour. Code \
that merely looks alike or shares vocabulary is different.

New code ({new_file}, lines {new_lines}, symbol {new_symbol}):
```
{new_code}
```

Existing code ({existing_file}, lines {existing_lines}, symbol {existing_symbol}):
```
{existing_code}
```
"""
REQUIRED_PLACEHOLDERS = ("{new_code}", "{existing_code}")


class Malformed(Exception):
    """The model's answer parsed as JSON but is not the shape asked for. `p_same` is the
    probability when it was readable anyway."""

    def __init__(self, p_same: float | None = None) -> None:
        super().__init__("malformed answer")
        self.p_same = p_same


class Unreadable(Exception):
    """One side of a finding cannot be read; the message says why."""


@dataclass(frozen=True, slots=True)
class Outcome:
    kind: str  # same | different | unjudged | too_long
    suffix: str  # appended to the finding's reason


# ---------------------------------------------------------------------- reading the code


def read_side(root: Path, rel: Any, lines: Any, context: int, max_lines: int | None
              ) -> tuple[str, str, bool]:
    """(code, "start-end" as asked, whether it was cut) for one side of a finding. Raises
    Unreadable for: a path that is not a file inside the checkout, a non-UTF-8 file, lines
    missing or malformed, a start past the end of the file, a file over the size the embed
    stage reads."""
    if (not isinstance(rel, str) or not isinstance(lines, list) or len(lines) != 2
            or not all(isinstance(n, int) and not isinstance(n, bool) for n in lines)
            or not 1 <= lines[0] <= lines[1]):
        raise Unreadable(f"{rel}: lines missing or malformed ({lines!r})")
    root = root.resolve()
    path = (root / rel).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise Unreadable(f"{rel}: not a file inside the checkout")
    try:
        if path.stat().st_size > client.MAX_FILE_BYTES:
            raise Unreadable(f"{rel}: over {client.MAX_FILE_BYTES // 1024} KB, not read")
        # Bytes, not read_text: universal newlines would turn a lone \r into a line break and
        # number the lines differently from the embed stage, which splits on \n only.
        file_lines = client.split_lines(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise Unreadable(f"{rel}: cannot read as UTF-8 ({exc.__class__.__name__})") from exc
    if lines[0] > len(file_lines):
        raise Unreadable(f"{rel}: line {lines[0]} is past the end of the file ({len(file_lines)} lines)")
    first = max(1, lines[0] - context)
    picked = file_lines[first - 1:lines[1] + context]  # a slice past the end is clipped
    cut = max_lines is not None and len(picked) > max_lines
    if cut:
        assert max_lines is not None
        picked = [*picked[:max_lines], f"... ({len(picked) - max_lines} more lines cut)"]
    return "\n".join(picked), f"{lines[0]}-{lines[1]}", cut


# -------------------------------------------------------------------- asking the model


def add_tokens(tokens: dict[str, float], source: Any, names: tuple[str, ...]) -> None:
    if isinstance(source, dict):
        for name in names:
            if client.finite_number(source.get(name)):
                tokens[name] = tokens.get(name, 0) + source[name]


def p_same_of(answer: Any) -> float | None:
    probabilities = answer.get("probabilities") if isinstance(answer, dict) else None
    value = probabilities.get("same") if isinstance(probabilities, dict) else None
    return float(value) if client.finite_number(value) and 0 <= value <= 1 else None


def parse_decision(data: dict[str, Any], min_same: float | None) -> Outcome:
    """The /v1/systemone answer. Malformed: no answers.dup, a choice that is not a criterion,
    or no probability for "same" (every kept finding states it, so it is always required)."""
    answers = data.get("answers")
    answer = answers.get("dup") if isinstance(answers, dict) else None
    p = p_same_of(answer)
    if not isinstance(answer, dict) or answer.get("choice") not in VERDICTS or p is None:
        raise Malformed(p)
    same = p >= min_same if min_same is not None else answer["choice"] == "same"
    return Outcome("same" if same else "different", f"; judge: {'same' if same else 'different'} "
                                                    f"p(same)={p:.3f}")


def parse_chat(data: dict[str, Any]) -> Outcome:
    message = data.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    try:
        answer = json.loads(content)
    except (TypeError, ValueError):
        raise Malformed() from None
    if (not isinstance(answer, dict) or answer.get("verdict") not in VERDICTS
            or not isinstance(answer.get("reason"), str)):
        raise Malformed()
    reason = " ".join(answer["reason"].split())[:REASON_LIMIT]
    return Outcome(answer["verdict"], f"; judge: {answer['verdict']}" + (f": {reason}" if reason else ""))


def request_decision(args: argparse.Namespace, prompt: str, attempt: int, bad: str | None) -> dict[str, Any]:
    # No `options`: the model reads label probabilities, there is no sampling to seed.
    return client.post_json(args.host, "/v1/systemone", {
        "model": args.model, "state": prompt,
        "questions": {"dup": {"type": "choice", "instructions": QUESTION, "criteria": CRITERIA}}})


def request_chat(args: argparse.Namespace, prompt: str, attempt: int, bad: str | None) -> dict[str, Any]:
    messages = [{"role": "user", "content": prompt + CHAT_SUFFIX}]
    if attempt:
        if bad:
            messages.append({"role": "assistant", "content": bad})
        messages.append({"role": "user", "content": CHAT_RETRY_NOTE})
    return client.post_json(args.host, "/api/chat", {
        "model": args.model, "messages": messages, "stream": False, "format": CHAT_SCHEMA,
        "options": {"temperature": 0, "seed": CHAT_SEEDS[attempt]}})


def judge_pair(args: argparse.Namespace, prompt: str, tokens: dict[str, float],
               clock: list[float]) -> Outcome:
    """Ask once, and once more when the answer is malformed. A 400 or 413 means the prompt is
    over the model's limits: the pair is kept as "too long". Any other failure propagates."""
    chat = args.api == "chat"
    p_seen: float | None = None
    bad: str | None = None
    for attempt in (0, 1):
        started = time.monotonic()
        try:
            data = (request_chat if chat else request_decision)(args, prompt, attempt, bad)
        except OllamaError as exc:
            if exc.status in TOO_LONG_STATUSES:
                return Outcome("too_long", "; judge: too long")
            raise
        finally:
            clock[0] += time.monotonic() - started
        if chat:
            add_tokens(tokens, data, ("prompt_eval_count", "eval_count"))
        else:
            add_tokens(tokens, data.get("usage"), ("input_tokens", "output_tokens"))
        try:
            return parse_chat(data) if chat else parse_decision(data, args.min_same_probability)
        except Malformed as exc:
            p_seen = exc.p_same if exc.p_same is not None else p_seen
            message = data.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            bad = content if isinstance(content, str) else None
    return Outcome("unjudged", "; judge: unjudged" + (f" p(same)={p_seen:.3f}" if p_seen is not None else ""))


# ----------------------------------------------------------------------------- the stage


def load_template(path: str | None) -> str:
    if path is None:
        return DEFAULT_PROMPT
    try:
        template = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise StageError(f"cannot read --prompt {path}: {getattr(exc, 'strerror', None) or exc}") from exc
    missing = [p for p in REQUIRED_PLACEHOLDERS if p not in template]
    if missing:
        raise StageError(f"--prompt has no {' or '.join(missing)} placeholder")
    return template


def check_model(args: argparse.Namespace) -> None:
    """Before any pair: a model without the capability --api needs would answer every call with
    a 400, which this stage reads as "too long"."""
    needed = API_CAPABILITY[args.api]
    have = client.capabilities(args.host, args.model)
    if needed not in have:
        raise StageError(f"model {args.model} has no {needed!r} capability, which --api {args.api} "
                         f"needs (it has: {', '.join(have) or 'none'})")


def run(args: argparse.Namespace) -> dict[str, Any]:
    payload = client.read_payload()
    previous = payload.get("previous_findings")
    if not isinstance(previous, list):
        raise StageError("previous_findings is missing: this stage filters another stage's "
                         "candidates and cannot run first in an arm")
    template = load_template(args.prompt)
    check_model(args)

    root = Path.cwd()
    kept: list[dict[str, Any]] = []
    counts = {"dropped": 0, "unreadable": 0, "unjudged_kept": 0, "too_long": 0, "pairs_cut": 0}
    tokens: dict[str, float] = {}
    clock = [0.0]
    first_unreadable = ""
    for raw in previous:
        if not isinstance(raw, dict) or not isinstance(raw.get("reason"), str):
            raise StageError("a previous finding is not an object with a reason")
        try:
            new = read_side(root, raw.get("new_file"), raw.get("new_lines"), args.context_lines,
                            args.max_code_lines)
            old = read_side(root, raw.get("existing_file"), raw.get("existing_lines"),
                            args.context_lines, args.max_code_lines)
        except Unreadable as exc:
            log.warning("dropping an unreadable finding: %s", exc)
            first_unreadable = first_unreadable or str(exc)
            counts["unreadable"] += 1
            continue
        counts["pairs_cut"] += new[2] or old[2]
        prompt = client.fill(template, {
            "question": QUESTION,
            "new_file": raw["new_file"], "new_symbol": raw.get("new_symbol") or "(none)",
            "new_lines": new[1], "new_code": new[0],
            "existing_file": raw["existing_file"], "existing_symbol": raw.get("existing_symbol") or "(none)",
            "existing_lines": old[1], "existing_code": old[0]})
        outcome = judge_pair(args, prompt, tokens, clock)
        if outcome.kind == "different":
            counts["dropped"] += 1
            continue
        if outcome.kind == "unjudged":
            counts["unjudged_kept"] += 1
        elif outcome.kind == "too_long":
            counts["too_long"] += 1
        kept.append({**{k: v for k, v in raw.items() if k in FINDING_FIELDS},
                     "reason": raw["reason"] + outcome.suffix})

    judgeable = len(previous) - counts["unreadable"]
    if previous and judgeable == 0:
        raise StageError(f"none of the {len(previous)} previous findings could be read from the "
                         f"checkout (first: {first_unreadable}): a filter that read nothing is "
                         "not a result")
    if judgeable >= MIN_PAIRS_FOR_GUARD and counts["unjudged_kept"] + counts["too_long"] == judgeable:
        raise StageError(f"none of the {judgeable} pairs could be judged ({counts['too_long']} too "
                         f"long, {counts['unjudged_kept']} with no usable answer): a filter that "
                         "judged nothing is not a result")
    metrics: dict[str, float] = {
        "pairs_in": len(previous), "pairs_kept": len(kept), "pairs_dropped": counts["dropped"],
        "unreadable": counts["unreadable"], "unjudged_kept": counts["unjudged_kept"],
        "too_long": counts["too_long"], "pairs_cut": counts["pairs_cut"],
        "model_seconds": round(clock[0], 3), **tokens}
    return {"findings": kept, "metrics": metrics}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", required=True, help="a model already pulled")
    p.add_argument("--api", choices=sorted(API_CAPABILITY), default="decision")
    p.add_argument("--host", default=client.DEFAULT_HOST)
    p.add_argument("--prompt", help="replaces the default prompt; needs {new_code} and {existing_code}")
    p.add_argument("--context-lines", type=int, default=0, help="lines of context around each side")
    p.add_argument("--min-same-probability", type=float,
                   help="decision API only: keep a pair when p(same) >= X, instead of the model's choice")
    p.add_argument("--max-code-lines", type=int, help="keep only the first N lines of each side")
    args = p.parse_args()
    if args.context_lines < 0:
        p.error("--context-lines must be 0 or more")
    if args.max_code_lines is not None and args.max_code_lines < 1:
        p.error("--max-code-lines must be at least 1")
    if args.min_same_probability is not None:
        if args.api != "decision":
            p.error("--min-same-probability needs --api decision")
        if not 0 <= args.min_same_probability <= 1:
            p.error("--min-same-probability must be between 0 and 1")
    return args


if __name__ == "__main__":
    parsed = parse_args()
    client.run_main("ollama_judge_stage", lambda: run(parsed))

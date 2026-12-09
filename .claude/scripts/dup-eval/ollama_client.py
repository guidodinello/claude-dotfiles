"""Helpers shared by the two Ollama stages (ollama_embed_stage.py, ollama_judge_stage.py).

Not a stage itself. Standard library only. Every failure is an exception that `run_main` turns
into an error exit: a stage that cannot reach or understand the server must never print zero
findings, because the harness would score that as "the arm found nothing".
"""

import json
import logging
import math
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

DEFAULT_HOST = "http://localhost:11434"
ERROR_TEXT_LIMIT = 300
MAX_FILE_BYTES = 256 * 1024  # a bigger file is not source a stage should read

log = logging.getLogger("ollama")


class OllamaError(Exception):
    """The server could not be reached or answered something unusable.

    `status` is the HTTP status when there was one, as data: callers decide by it and never by
    parsing the message."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class StageError(Exception):
    """The stage cannot do its job (bad input, bad flag, bad file); the message goes to stderr."""


# One opener for every call. An empty ProxyHandler means no proxy at all: on macOS urllib would
# otherwise pick up the system proxy settings and send a localhost call through them.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _error_text(raw: bytes) -> str:
    """The `error` field of an Ollama error body, or the body itself, cut to a readable length."""
    text = raw.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("error"), str):
        text = data["error"]
    return text[:ERROR_TEXT_LIMIT]


def post_json(host: str, path: str, body: Mapping[str, Any], timeout: float = 600) -> dict[str, Any]:
    """POST `body` as JSON to host+path and return the decoded JSON object.

    Raises OllamaError for: server unreachable (status None), a model that is not there (404 on
    a request that names a model), any other HTTP error status, and a body that is not a JSON
    object. The stage never pulls a model itself, so the 404 message names the command to run."""
    url = host.rstrip("/") + path
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = _error_text(exc.read())
        model = body.get("model")
        if exc.code == 404 and isinstance(model, str):
            raise OllamaError(f"model {model} not found; run `ollama pull {model}` ({detail})",
                              404) from exc
        raise OllamaError(f"HTTP {exc.code} from {path}: {detail}", exc.code) from exc
    except ValueError as exc:  # an unknown URL scheme, for instance
        raise OllamaError(f"invalid Ollama host {host!r}: {exc}") from exc
    except TimeoutError as exc:
        raise OllamaError(f"no answer from {path} within {timeout:g}s") from exc
    except OSError as exc:  # URLError (refused, unreachable, DNS) and resets mid-read
        raise OllamaError(f"Ollama not reachable at {host} (is `ollama serve` running?): "
                          f"{getattr(exc, 'reason', exc)}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise OllamaError(f"malformed response from {path}: not JSON") from exc
    if not isinstance(data, dict):
        raise OllamaError(f"malformed response from {path}: not a JSON object")
    return data


def capabilities(host: str, model: str) -> list[str]:
    """The model's capability names from /api/show (`completion`, `embedding`, `decision`, ...)."""
    data = post_json(host, "/api/show", {"model": model})
    caps = data.get("capabilities")
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise OllamaError("malformed response from /api/show: no capabilities list")
    return caps


def finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def fill(template: str, values: Mapping[str, str]) -> str:
    """Replace {key} for every key in `values`, in one pass: inserted text is never rescanned, so
    braces in the inserted code (or in the rest of the template) stay as they are. This is why it
    is not str.format."""
    if not values:
        return template
    pattern = re.compile(r"\{(" + "|".join(re.escape(k) for k in values) + r")\}")
    return pattern.sub(lambda m: values[m[1]], template)


def split_lines(text: str) -> list[str]:
    """Lines the way git and editors number them: split on \\n only, a final newline does not
    start a new line, a trailing \\r is dropped. (str.splitlines also splits on form feeds and
    Unicode separators, which would shift every later line number.)"""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def read_payload() -> dict[str, Any]:
    """The stage protocol's stdin: {"case": {...}, "previous_findings": [...] | null}."""
    try:
        payload = json.load(sys.stdin)
    except ValueError as exc:
        raise StageError(f"stdin is not JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("case"), dict):
        raise StageError('stdin must be an object with a "case" object')
    return payload


def run_main(name: str, work: Callable[[], dict[str, Any]]) -> None:
    """Run the stage, print its result as JSON, and turn every known failure into exit 1."""
    logging.basicConfig(stream=sys.stderr, format="%(name)s: %(message)s")
    try:
        result = work()
    except (OllamaError, StageError) as exc:
        logging.getLogger(name).error("%s", exc)
        sys.exit(1)
    print(json.dumps(result))

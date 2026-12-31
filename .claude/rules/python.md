---
paths:
  - "**/*.py"
  - "**/pyproject.toml"
---

<!-- Sources and disagreements: docs/research/python.md in claude-dotfiles. -->
<!-- markdownlint-configure-file {
  "MD013": { "code_blocks": false, "tables": false }
} -->

# Python — Agent Code Guidelines

Checked 2026-12-31: Python 3.12 to 3.15, ruff 0.17, uv 0.13. For writing code
and for reviewing it. General advice and what ruff reports are left out.

## Read `requires-python` first

The oldest version it allows (the floor) decides what is right:

| Topic | Floor below 3.14 | Floor 3.14 or newer |
|---|---|---|
| Several exceptions | `except (A, B):`, or it is a syntax error | `ruff format` writes `except A, B:`; leave it. With `as e`, keep the parentheses |
| `from __future__ import annotations` | only if the code needs it, with a comment saying why | never: annotations are lazy already, and the import is deprecated |
| `Path.exists()`, `is_file()`, `is_dir()` | raise on a permission error | answer `False` |
| Worker processes on Linux | start as a copy of the parent (`fork`) | start clean (`forkserver`): pass them what they need |

- **Pass `encoding="utf-8"` whenever you open text,** until the floor is 3.15:
  before that, the default depends on the machine.
- **Run the tests on the floor too:** `uv run` may pick a newer Python.
  `uv run --isolated --python 3.12 pytest` leaves `.venv` alone.

## Errors that stay silent

Before you delete or overwrite something because a file "isn't there", make sure
an unreadable file can't look like a missing one:

- **Call `path.lstat()` and catch only `FileNotFoundError`.** `os.path.exists`
  answers `False` for every error on any version, and so does `Path` from 3.14.
- **List folders with `Path.walk(on_error=…)` or `os.walk(onerror=…)`.** Without
  it, both skip a folder they can't read, and so do `glob` and `rglob`, which
  have no such option.

```python
from pathlib import Path


def is_gone(path: Path) -> bool:
    """True only if nothing is there. Any other error is raised."""
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def _raise(error: OSError) -> None:
    raise error


def list_files(root: Path) -> list[Path]:
    """Every file under root, or an error. Never a partial list."""
    return [folder / name for folder, _, names in root.walk(on_error=_raise) for name in names]
```

## Types and data

- **Annotate the parameters and return type of every function,** and write
  containers in full: `list[Path]`, not `list`.
- **Run a type checker before you finish:** the project's own, or else
  `uv run --with pyright pyright src` (`uvx pyright` can't see the project's
  dependencies). Ruff does not check types.
- **Don't name a method `list`, `set`, `dict` or `type`** if the class also uses
  that type. If the API needs the name, write `builtins.list[…]` in every
  annotation of the class. From 3.14 nothing fails until something reads the
  annotations (`inspect.signature`, a web framework), and then methods above it
  fail too. Type checkers and ruff can miss it.
- **Use `@dataclass(slots=True)`, and add `frozen=True` if it never changes:**
  assigning to a misspelled field then raises `AttributeError`.
- For a deeper pass over the types, suggest `/type-health` to the user. You
  can't start it yourself.

## Command line and logging

- **Existing CLIs stay on `argparse`.** Turn `args` into one small typed
  dataclass at the start, and pass that on, not the `Namespace`. A new CLI with
  many commands may use Typer.
- **Use the shared [`logger`](https://github.com/guidodinello/logger) package**
  if the project can depend on it (it needs Python 3.14): `init_logging()` once
  in the entry point, `get_logger(__name__)` in each module.
- **Report progress and errors with `logging`, not `print`.** Print only what the
  program is for: a table, a report, JSON.
- **If that output goes to stdout, send the log to stderr:**
  `init_logging(stream=sys.stderr)`. The package writes to stdout by default.
- **Put values in the message (`"saved %s", path`), not in `extra=`,** unless the
  formatter prints those fields. `logger` and most formats don't.
- **Only the application sets up logging.** A library adds no handlers.

## Project and tools

- **Run everything with `uv run`.** It installs the project as editable first, if
  `pyproject.toml` has a `[build-system]`. No `uv pip install -e .`, and no
  `sys.path` edits.
- **Commit `uv.lock`,** and use `uv sync --locked` in CI: it fails if the file is
  out of date.
- **Extend ruff's defaults, don't replace them.** Since 0.16 they are about 400
  rules, and a `select` turns off every one it doesn't name. In an existing
  project, propose the change instead of making it on the side:

```toml
[dependency-groups]
dev = ["ruff~=0.17.0"]

[tool.ruff]
line-length = 100
required-version = "~=0.17.0"  # 0.18 can change the defaults: upgrade on purpose

[tool.ruff.lint]
extend-select = ["A003", "ASYNC", "B", "RUF006"]
ignore = ["TRY004"]  # wrong type in outside data is a ValueError
```

- **Don't list what is already on** (`F`, `I`, `BLE001`, `RUF100`), and leave out
  `target-version`: ruff reads `requires-python`.
- **Answer `ISC004` by reading the line:** two strings side by side in a list are
  often a missing comma. If they are one string, put parentheses around it.
- **The pre-commit hook is `ruff-check`** (`ruff` is the old name). Keep its `rev`
  on the ruff version in `uv.lock`, so both report the same.
- **Silence a rule by its code, with the reason:** `# noqa: BLE001 - plugin code`.

## Async

- **Use `asyncio.TaskGroup` for tasks that belong together:** no task is lost,
  and its errors reach you. One failure cancels the rest, so a worker that must
  go on catches its own job's errors.
- **Wrap blocking calls in `asyncio.to_thread`,** your own functions included:
  `ASYNC` knows only the common library calls. Cancelling the `await` does not
  stop the thread.

## Tests

Write and review tests with the `/write-tests` skill.

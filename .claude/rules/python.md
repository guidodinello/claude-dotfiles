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

Other things depend on the Python that **runs** the code, and `uv run` may pick
a newer one than the floor:

- **`Path.exists()`, `is_file()` and `is_dir()`** raise on a permission error up
  to 3.13, and answer `False` from 3.14.
- **Pass worker processes what they need,** whatever the version. Only Linux up
  to 3.13 starts them as a copy of the parent.
- **Pass `encoding="utf-8"` whenever you open text,** until the floor is 3.15:
  before that, the default depends on the machine.
- **Run the tests on the floor too:**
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
  `uv run --with pyright pyright` (`uvx pyright` can't see the project's
  dependencies). Ruff does not check types.
- **Don't name a method `list`, `set`, `dict` or `type`** if the class also uses
  that type. If the API needs the name, write `builtins.list[…]` in every
  annotation of the class. From 3.14 nothing fails until something reads the
  annotations (`inspect.signature`, a web framework), and then methods above it
  fail too. Type checkers and ruff can miss it.
- **Use `@dataclass(slots=True)`, and add `frozen=True` if it never changes:**
  assigning to a misspelled field then fails, unless a base class has no
  `__slots__` (any `Exception`). Before 3.13.14, `super()` in such a class raises
  `TypeError`: write `super(Name, self)`.
- **Use a `Protocol` for an interface,** and an abstract class only to share code.
  `@runtime_checkable` checks only that the members exist.
- For a deeper pass over the types, suggest `/type-health` to the user. You
  can't start it yourself.

## Command line and logging

- **Existing CLIs stay on `argparse`.** Turn `args` into one small typed
  dataclass at the start, and pass that on, not the `Namespace`. A new CLI with
  many commands may use Typer.
- **Use the shared [`logger`](https://github.com/guidodinello/logger) package**
  if the project can depend on it (it needs Python 3.14): `init_logging()` once
  in the entry point, `get_logger(__name__)` in each module. Install it with
  `uv add "logger @ git+https://github.com/guidodinello/logger"`: on PyPI, `logger`
  is a stranger's package.
- **Report progress and errors with `logging`, not `print`.** Print only what the
  program is for: a table, a report, JSON.
- **If that output goes to stdout, send the log to stderr:**
  `init_logging(stream=sys.stderr)`. The package writes to stdout by default.
- **Put values in the message (`"saved %s", path`), not in `extra=`,** unless the
  formatter prints those fields. `logger` and most formats don't.
- **Only the application sets up logging.** A library adds no handler
  except `NullHandler`.

## Project and tools

- **Standard library first, then a well-known package, your own code last.**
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
dev = ["ruff>=0.17"]

[tool.ruff]
line-length = 100

[tool.ruff.lint]
extend-select = ["A003", "ASYNC", "B", "F", "RUF006"]
```

- **Don't list what is already on** (`I001`, `BLE001`, `RUF100`), and leave out
  `target-version`: ruff reads `requires-python`.
- **Leave `TRY004` on.** Where outside data has a wrong type and a caller catches
  exactly `ValueError`, raise it with `# noqa: TRY004 - <reason>` on that line.
- **If the project bans imports (`banned-api`), add `TID251` to `extend-select`.**
  It isn't a default, and without it the ban stops working with no message. The
  same goes for `TID252` (relative imports) and `TID253` (module-level ones).
- **Read every fix that needs `--unsafe-fixes`:** it can change what the code does,
  even which exception it raises.
- **Answer `ISC004` by reading the line:** two strings side by side in a list are
  often a missing comma. If they are one string, put parentheses around it.
- **`uv.lock` fixes ruff's version in CI, and `rev` in the pre-commit hook.** Keep
  them equal: a new minor version can change the defaults.
- **The hook's id is `ruff-check`.** `ruff` is the old name.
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

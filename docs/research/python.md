# Sources for `python.md`

The reference behind [`.claude/rules/python.md`](../../.claude/rules/python.md), made with
[How research-backed guidance is made](../research-process.md).

## Purpose

Read by coding agents whenever they touch a `.py` file or a `pyproject.toml`, to write code or to
review it. The owner's active projects start at Python 3.14; other repos that load the rule start
lower.

**Run and checked 2026-12-31** on CPython 3.12.13, 3.13.14, 3.14.6 and 3.15.3, with ruff 0.17.8 and
uv 0.13.13, on macOS. An agent that had not written the notes matched the 34 sourced claims against the
raw text with `curl`: 31 held, 3 said more than their source, none was unsupported. Those 3 and three
others were reworded and checked again, and all held. One row was later dropped and one added, checked
the same way.

## Questions

Started from: which advice depends on the version, which errors stay silent, what the ruff set should
be, where log lines go, what annotations do at runtime, async, and which design principles still need
saying.

Added by the survey (release notes, tables of contents, ruff's breaking changes):

- ruff's default set grew from 59 rules to about 400, so a `select` list now removes rules
- `glob` and `walk` hide errors too, not only `Path.exists`
- the default text encoding changes in 3.15
- `from __future__ import annotations` is deprecated

Added after the baseline: running the tests on the oldest Python, and running a type checker.

## Claims

Each row says only what its source says. A directive that goes further has its own row, marked
reasoned. Strength is for judgments; a blank is a documented fact. Sources link to release tags,
except `logger` and GitHub's docs, which link to a commit, and the PEPs, which link to their default
branch.

### Versions

| Claim | Source | Tag | Strength |
|---|---|---|---|
| From 3.14, `except` can list several exceptions without brackets when there is no `as` | [What's New 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/whatsnew/3.14.rst) | `[V]` |  |
| `ruff format` removes those parentheses at target 3.14, and keeps them with `as` or at 3.12 | run below | none |  |
| `from __future__ import annotations` is deprecated, and may well be removable once you support only 3.14 and newer | [What's New 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/whatsnew/3.14.rst) | `[V]` |  |
| Never add it at floor 3.14; below that only if needed, with a comment | the owner's decision | none |  |
| `Path.exists` answers `False` for an invalid, inaccessible or missing path; `Path.stat` tells them apart | [pathlib 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/pathlib.rst) | `[V]` |  |
| In 3.14 `Path.exists`, `is_file` and `is_dir` call `os.path`, which returns `False` on any `OSError` | [pathlib 3.14 source](https://github.com/python/cpython/blob/v3.14.6/Lib/pathlib/__init__.py), [genericpath](https://github.com/python/cpython/blob/v3.14.6/Lib/genericpath.py) | `[V]` |  |
| In 3.12 they raise the `OSError` unless it is `ENOENT`, `ENOTDIR`, `EBADF` or `ELOOP` (or a listed Windows one) | [pathlib 3.12 source](https://github.com/python/cpython/blob/v3.12.13/Lib/pathlib.py) | `[V]` |  |
| From 3.14, `forkserver` replaces `fork` as the default start method on Unix other than macOS | [What's New 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/whatsnew/3.14.rst) | `[V]` |  |
| Pass worker processes what they need | reasoned: a worker that isn't a copy of the parent lacks what the parent set at runtime | none | Weak |
| From 3.15, I/O without an explicit encoding uses UTF-8 by default, not the locale's encoding, unless UTF-8 mode is turned off (`PYTHONUTF8=0`) | [What's New 3.15](https://github.com/python/cpython/blob/v3.15.3/Doc/whatsnew/3.15.rst) | `[V]` |  |
| In 3.14 the default encoding of `open` is platform dependent | [functions 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/functions.rst) | `[V]` |  |
| Pass `encoding="utf-8"` until the floor is 3.15 | reasoned: the same file otherwise reads differently on another machine | none | Weak |
| Run the tests on the floor | reasoned: a newer Python accepts syntax and calls that the floor lacks | none | Mixed |

### Errors that stay silent

| Claim | Source | Tag | Strength |
|---|---|---|---|
| `Path.glob` suppresses any `OSError` from scanning, permission errors included; before 3.13, in many cases but not all | [pathlib 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/pathlib.rst) | `[V]` |  |
| `Path.walk` ignores scan errors unless `on_error` is given | [pathlib 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/pathlib.rst) | `[V]` |  |
| `os.walk` ignores scan errors unless `onerror` is given | [os 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/os.rst) | `[V]` |  |
| Before deleting or overwriting, use `lstat` and catch only `FileNotFoundError` | reasoned: an unreadable file would otherwise count as gone. `lstat`, so that a broken link still counts as there | none | Weak |

### Types and data

| Claim | Source | Tag | Strength |
|---|---|---|---|
| `A003` flags a builtin shadowed by a method or attribute only where the class then refers to it | [ruff `A003`](https://github.com/astral-sh/ruff/blob/0.17.8/crates/ruff_linter/src/rules/flake8_builtins/rules/builtin_attribute_shadowing.rs) | `[V]` |  |
| On 3.14, `inspect.signature` fails on every method that uses the shadowed name, above it too; ruff, pyright and mypy can all miss it | run below | none |  |
| Use another name, or `builtins.list` | reasoned: nothing else resolves to the type inside that class | none | Weak |
| `slots=True` generates `__slots__` and returns a new class | [dataclasses 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/dataclasses.rst) | `[V]` |  |
| Without `__dict__`, assigning a name not in `__slots__` raises `AttributeError` | [data model 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/reference/datamodel.rst) | `[V]` |  |
| Use `slots=True` | the owner's decision, for typos | none | Weak |
| Annotate every function, with full container types | the owner's decision; reviews in the repos cite it often | none | Weak |
| Ruff is a linter, not a type checker | [ruff FAQ](https://github.com/astral-sh/ruff/blob/0.17.8/docs/faq.md) | `[V]` |  |
| Run a type checker before finishing | reasoned: the baseline left two type errors behind | none | Mixed |

### Command line and logging

| Claim | Source | Tag | Strength |
|---|---|---|---|
| `argparse` stays, `args` becomes one typed dataclass, Typer is allowed for a new CLI with many commands | the owner's decision | none |  |
| `logger` needs Python 3.14 or newer and logs to stdout unless given a stream | [logger README](https://github.com/guidodinello/logger/blob/45e63020bcab7418f661ba90f0e209632d45bffe/README.md) | `[V]` |  |
| `extra` fills attributes of the record, which a format string can then name | [logging 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/logging.rst) | `[V]` |  |
| `logger`'s formats don't name any | [logger source](https://github.com/guidodinello/logger/blob/45e63020bcab7418f661ba90f0e209632d45bffe/logger/_core.py) | `[V]` |  |
| A library should add no handler other than `NullHandler` | [logging HOWTO](https://github.com/python/cpython/blob/v3.14.6/Doc/howto/logging.rst) | `[V]` | Weak |
| Log to stderr when stdout is the output | reasoned: another program reads stdout | none | Weak |

### Project and tools

| Claim | Source | Tag | Strength |
|---|---|---|---|
| `uv run` locks and syncs before it runs the command | [uv sync](https://github.com/astral-sh/uv/blob/0.13.13/docs/concepts/projects/sync.md) | `[V]` |  |
| Syncing installs the project as editable, but not if it defines no build system | [uv sync](https://github.com/astral-sh/uv/blob/0.13.13/docs/concepts/projects/sync.md) | `[V]` |  |
| `uv.lock` should be checked into version control | [uv layout](https://github.com/astral-sh/uv/blob/0.13.13/docs/concepts/projects/layout.md) | `[V]` | Weak |
| `--locked` raises an error instead of updating an outdated lockfile | [uv sync](https://github.com/astral-sh/uv/blob/0.13.13/docs/concepts/projects/sync.md) | `[V]` |  |
| Ruff 0.16 raised the default set from 59 rules to 413, and dropped 18 `E` and `F` rules from it | [breaking changes](https://github.com/astral-sh/ruff/blob/0.17.8/BREAKING_CHANGES.md) | `[V]` |  |
| `select` replaces the default set; `extend-select` adds to it | [ruff options](https://github.com/astral-sh/ruff/blob/0.17.8/crates/ruff_workspace/src/options.rs) | `[V]` |  |
| Keep the defaults and add with `extend-select` | the owner's decision, after the measurements below | none | Mixed |
| Stable rules enter or leave the default set in minor versions | [versioning](https://github.com/astral-sh/ruff/blob/0.17.8/docs/versioning.md) | `[V]` |  |
| Dependabot supports version updates for `uv` and for `pre-commit` | [Dependabot ecosystems](https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/data/reusables/dependabot/supported-package-managers.md) | `[V]` |  |
| Fix ruff's version in `uv.lock` and the hook's `rev`, not in the config | the owner's decision: a new default set then arrives in a pull request, and CI fails there only if it finds something. `required-version` would need an edit by hand in every repo at each minor | none | Weak |
| Without `target-version`, ruff infers it from `requires-python` in the `pyproject.toml` beside the config it finds, but not for a config passed directly | [ruff configuration](https://github.com/astral-sh/ruff/blob/0.17.8/docs/configuration.md) | `[V]` |  |
| `TRY004` wants `TypeError` after a type check | [ruff `TRY004`](https://github.com/astral-sh/ruff/blob/0.17.8/crates/ruff_linter/src/rules/tryceratops/rules/type_check_without_type_error.rs) | `[V]` |  |
| Ignore `TRY004` | reasoned: in the 6 hits below the content is wrong, not the caller's argument | none | Mixed |
| `ISC004`: strings side by side in a collection are often a missing comma | [ruff `ISC004`](https://github.com/astral-sh/ruff/blob/0.17.8/crates/ruff_linter/src/rules/flake8_implicit_str_concat/rules/collection_literal.rs) | `[V]` | Weak |
| The hook id is `ruff-check`; `ruff` is a legacy alias | [ruff-pre-commit](https://github.com/astral-sh/ruff-pre-commit/blob/v0.17.8/.pre-commit-hooks.yaml) | `[V]` |  |

### Async

| Claim | Source | Tag | Strength |
|---|---|---|---|
| The event loop keeps only weak references to tasks, so an unreferenced one may be collected before it is done | [asyncio 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/asyncio-task.rst) | `[V]` |  |
| `TaskGroup` waits for its tasks, cancels the rest when one fails, and raises the errors as an exception group (`KeyboardInterrupt` and `SystemExit` come out bare) | [asyncio 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/asyncio-task.rst) | `[V]` |  |
| `to_thread` runs a function in another thread, mainly for I/O that would block the loop | [asyncio 3.14](https://github.com/python/cpython/blob/v3.14.6/Doc/library/asyncio-task.rst) | `[V]` |  |
| Cancelling the `await` doesn't stop the thread | run below | none |  |
| Prefer `TaskGroup` for tasks that belong together | reasoned: no reference to keep, and no error goes unseen | none | Weak |

## Checked by running

On 3.12, 3.13, 3.14 and 3.15 unless a line names a version:

- **A file inside an unreadable folder:** `Path.exists` and `is_file` raise `PermissionError` on 3.12
  and 3.13, and answer `False` on 3.14 and 3.15. `os.path.exists` answers `False` on all four.
- **An unreadable subfolder:** `rglob`, `Path.walk` and `os.walk` skip it in silence on all four.
  `walk` with an `on_error` that raises stops.
- **Default encoding under an ISO 8859-1 locale:** `é` is written as one byte up to 3.14, and as UTF-8
  on 3.15.
- **A method named `list`, with `list[…]` in other annotations:** on 3.12 and 3.13 the class fails to
  build if a later method uses it. On 3.14 and 3.15 it builds, and `inspect.signature` then fails for
  methods above and below. With `list` as the last method, ruff's `A003`, pyright and mypy report
  nothing.
- **Slots:** a misspelled field raises `AttributeError` when it is assigned, not when the class is
  defined.
- **Cancelling an `await asyncio.to_thread(…)`** returns at once; the thread runs to its end, and
  `asyncio.run` waits for it.
- **`ruff format`** writes `except A, B:` at target 3.14, and keeps the parentheses with `as` and at
  target 3.12.
- **`uv run --isolated --python 3.12`** leaves `.venv` on its own version; without `--isolated` it is
  rebuilt.
- **`uv sync --locked`** exits 1 on an outdated lockfile.
- **`uvx pyright`** reports the project's dependencies as missing imports; `uv run --with pyright
  pyright` finds them and leaves `uv.lock` alone.
- **The Python block in the rule** runs on all four versions and passes ruff with the rule's config,
  pyright, and mypy in strict mode.
- **The TOML block** parses with 3.12's `tomllib`, and `uv run --locked ruff check` runs the version in
  `uv.lock`. Ruff itself doesn't check the version: with this config 0.17.0 and 0.17.8 turn on 423
  rules, 0.16.0 turns on 429, and 0.15.12 only 115, all without a warning.
- **The rule loads** once, when `pyproject.toml` is read, and not for a `.txt`. No run tested the
  `*.py` pattern alone; it is unchanged from the old file.

### Choosing the ruff set

Ruff 0.17.8 has 407 rules on by default. The `select` that most of the owner's repos share turns on
178, and leaves out `PLW1510` (`subprocess.run` without `check`) and the default `ASYNC` rules. The
rule's config turns on 423. What each extra adds:

| Extra | Why |
|---|---|
| `ASYNC` | ten of its rules are defaults; the group adds the rest |
| `B` | most are defaults; the group adds `B904` and `B905`, among others |
| `RUF006` | a task nobody keeps a reference to; not a default |
| `A003` | a shadowed builtin inside a class; not a default |

`F`, `I`, `BLE001` and `RUF100` are defaults already (from `F` and `I`, only `F403`, `F405`, `F722`
and `I002` are not). `E`, `SIM` and `UP` would add style rules, among them the `SIM108` that the
repos ignore, so they are left out.

On copies of eight of the owner's public repos, `extend-select` with these four gave 132 findings:

| Rule | Findings | Verdict |
|---|---|---|
| `ISC004` | 35 | keep. All the ones read were long strings split on purpose, but a missing comma looks the same. Parentheses settle it |
| `FURB167` | 20 | keep. `re.I` becomes `re.IGNORECASE`, with a safe automatic fix |
| `PLC0414` | 15 | keep. All in one test file that re-exports fixtures: a per-file ignore there |
| `LOG015` | 8 | keep. Logging on the root logger is what the rule tells you not to do |
| `TRY004` | 6 | **ignore.** Five check parsed outside data and one a syntax tree in a test. In each the content is wrong, not the caller's argument, so `ValueError` fits |

`RUF006`, `A003` and `B905` found nothing there. `RUF006` did find the lost task planted in the
review task below; `A003` is kept for a trap it only partly sees.

## Curating

The old file had 966 lines and three links. Sections cut, and why:

| Cut | Reason |
|---|---|
| Single source of truth, named constants | the baseline review reported each planted case |
| Broad `except`, mutable defaults, `assert` for validation | the baseline review reported each; ruff's defaults also catch the first two |
| Raise low and catch high, a base exception per package | the baseline client did both |
| Keeping a reference to a task | the baseline did it; `RUF006` catches it. `TaskGroup` stays |
| Import order, old typing syntax | ruff's defaults (`I`, `UP`) |
| `pathlib` over `os.path` | the baseline folder sync used `Path`. No rule in the config reports `os.path` |
| Settings bundled into a dataclass | the baseline folder sync did it. The command-line case stays, as the owner's decision |
| Tests | `/write-tests` owns them |
| Project-specific table | a global rule has no project values |
| YAGNI, KISS, DRY, single responsibility, locality, fail fast, the philosophy | judged, not measured |
| Protocols, the standard library tour, idioms, `property` and friends, custom decorators, generators, star imports, `asyncio.Queue`, `timeit`, the other code smells, `pydantic-settings` | judged, not measured |

"Judged, not measured" means general advice that no run put to the test. If reviews start missing
one of these, it can come back as one line.

Wrong or out of date in the old file:

- Slots were said to catch a misspelled field when the class is defined. It is on assignment.
- `extra=` was required everywhere, but `logger` and most formats never print those fields.
- The logging section promised a rotating file and built a plain `FileHandler`.
- The `timed` example logged nothing if its body raised.
- `uv pip install -e .` isn't needed: `uv run` and `uv sync` install the project.
- `run_in_executor` was the only way shown to leave the event loop; `asyncio.to_thread` is shorter.
- Python 3.13, ruff `v0.11.6` and the hook id `ruff` had all moved on.

## Trying it

Four tasks, each once without the rule and once with it, in headless sessions (`claude-opus-5-6`)
that saw no other instructions. The checklist was written before the first run. One run per cell is
little evidence: read the table as examples, not as rates.

| | Without the rule | With the rule |
|---|---|---|
| Folder sync (3.14): an unreadable folder or manifest deletes nothing | yes | yes |
| Folder sync: progress and errors | `print` to stderr | `logger` to stderr |
| Folder sync: dataclasses with slots | none of 4 | all |
| Async consumer (3.12): blocking handler in threads, clean stop | yes | yes |
| Consumer: tests run on 3.12 by the agent | no, and it said so | yes |
| Consumer: type errors left | 2 | 0 |
| Consumer: tasks | loose, all kept | `TaskGroup` |
| API client (3.14): signatures readable at runtime despite a method named `list` | yes | yes |
| Client: ruff config | a `select` narrower than the defaults | the rule's block |
| Client: type checker | configured, not run | run, 0 errors |
| Review (3.12): planted problems found | 18 of 18 | 18 of 18 |

What limits the comparison:

- The runs with the rule were also allowed to run pyright and pytest on 3.12, which the runs without
  it would have been refused. The consumer without the rule never tried either; the client tried mypy.
- In three tasks the rule was loaded at the start, without its `paths:`, because agents often read
  files with `cat`, which may not trigger it. The client task kept `paths:`, and it loaded before the
  first edit.
- The folder sync, the client's signatures and the review were right without the rule. Those lines
  stay because the failure is silent and loses data, or because no tool reports it, not because the
  runs showed a need.
- The rule changed after the runs: `uvx pyright` became `uv run --with pyright`, which they prompted,
  and the ruff config lost its version pin.

## Disagreements

- **`select` or `extend-select`** (ruff 0.17.8). The
  [linter page](https://github.com/astral-sh/ruff/blob/0.17.8/docs/linter.md) prefers `select`, to
  make the set explicit; the
  [options reference](https://github.com/astral-sh/ruff/blob/0.17.8/crates/ruff_workspace/src/options.rs)
  prefers `extend-select` for adding to the defaults. The rule takes the second. What the first
  is for, a set that doesn't change by itself, comes from the version in `uv.lock` and the hook's
  `rev`: a new set arrives only with the pull request that raises them.
- **Relative imports.** The old file wanted them inside a package.
  [PEP 8](https://github.com/python/peps/blob/main/peps/pep-0008.rst) recommends absolute ones and
  accepts explicit relative ones. The rule says nothing: follow the project.
- **`TypeError` or `ValueError`** for a wrong type in parsed data. `TRY004` follows the Python docs,
  which are about arguments. The rule treats outside data as a value.

## Not used

- **Google's Python style guide**: read, but it adds house style rather than traps.
- **Blog posts**: leads only.

## Known gaps

- Not covered: packaging for PyPI, web frameworks, numerical code, multiprocessing beyond the start
  method, free-threaded Python.
- Everything ran on macOS. The `forkserver` row rests on the docs alone, and nothing ran on Windows.
- Most judgments rest on one source, and the reasoned ones on none.
- One model, one run per cell. What was cut because the baseline got it right may still be needed by
  a weaker model or a bigger task.
- No run changed an existing project's ruff config.

## Look again

Ruff 0.18, Python 3.16, a rule that proves wrong, or else 2027-12.

---
paths:
  - "**/*.rs"
  - "**/Cargo.toml"
---

<!-- Sources and disagreements: docs/research/rust.md in claude-dotfiles. -->
<!-- markdownlint-configure-file {
  "MD013": { "code_blocks": false, "tables": false }
} -->

# Rust — Agent Code Guidelines

Checked 2026-12-31: Rust 1.101 (edition 2024), PyO3 0.30, maturin 1.17, uv 0.13.

## Errors

- **Return `Result` when failure is expected** (bad input, missing file): the
  caller can then decide what to do.
- **Panic only for a bug** (a broken invariant or contract), and document it
  under `# Panics`: no caller can recover from wrong code.
- **Write `expect("why this cannot fail")`, not `unwrap()`,** outside tests: the
  message is what you read when the assumption breaks.
- **Give a library its own error type that implements `Error`** (`thiserror`
  writes it), and keep `anyhow` for binaries: callers can tell failures apart.

## Ownership in signatures

- **Borrow to read (`&str`, `&[T]`, `&Path`),** not `String` or `&Vec<T>`: any
  caller can pass them without allocating.
- **Take the owned type to keep or consume it:** the caller can hand the value
  over, and you don't clone a borrowed one.
- **Don't `.clone()` to quiet the borrow checker** before trying a borrow or a
  move (`into_iter`, `std::mem::take`): cloning heap data usually allocates.

## Iterators, indexing and strings

- **Index only when positions are the algorithm** (a matrix, two cursors), and
  iterate otherwise: there is then no index to get wrong.
- **Remember `s.len()` and `&s[..n]` count bytes, not characters:** slicing
  inside a multi-byte character panics.
- **Don't rely on `HashMap` order:** unlike a Python `dict` it is arbitrary, so
  sort, or use `BTreeMap`, where order shows.

## Types

- **Use an `enum` with data, not flags and `Option`s:** a state you cannot
  write cannot be a bug.
- **Wrap IDs and units in a newtype with a private field** (`UserId(u64)`):
  mixing two up stops compiling, and its constructor can validate.
- **Match your own enums with no catch-all arm** (`_` or a binding): a new
  variant then makes the compiler list every place to update.
- **Convert outside numbers with `TryFrom` and `checked_*`:** `as` truncates
  silently, and release builds wrap on integer overflow.

```rust
// Bad — what is `paid: false` with a receipt?
pub struct LooseOrder {
    pub paid: bool,
    pub receipt: Option<String>,
}

// Good — a receipt exists exactly when the order is paid
pub enum Order {
    Pending,
    Paid { receipt: String },
}
```

## Tests and doc tests

Write and review tests with the `/write-tests` skill.

- **Unit tests go in `#[cfg(test)] mod tests`; `tests/` is for the public API.**
- **Give public functions a `///` example that asserts:** `cargo test` runs it,
  so the docs can't silently go stale.
- **Use `?` in those examples, not `unwrap`,** ending with a hidden
  `# Ok::<(), MyError>(())`: people copy them, and `?` needs a `Result`.
- **Add `"rlib"` to a `cdylib`-only `crate-type`:** otherwise doc tests are
  skipped silently and `tests/` can't import the crate.

## Lints, format, CI

```toml
[lints.rust]
unsafe_code = "forbid"          # no safe way? "deny" + `#[expect(unsafe_code, reason = "…")]`

[lints.clippy]
unwrap_used = "warn"            # say why it can't fail, with `expect`
needless_pass_by_value = "warn" # owned argument that is only read
unnecessary_wraps = "warn"      # private fn whose `Result` is never `Err`
undocumented_unsafe_blocks = "warn" # each block says why, in `// SAFETY:`
```

- **Add `allow-unwrap-in-tests = true` to `clippy.toml`:** tests fail by panic.
- **Never enable `restriction` as a whole** (its lints can contradict each
  other), and pick from `pedantic`: some of it fires on good code.
- **Silence a lint with `#[expect(lint, reason = "…")]`, not `#[allow]`:** it
  warns once the exception is no longer needed.
- **Commit `Cargo.lock` and run these in CI;** `--locked` fails if it is stale:

```sh
cargo fmt --check
CARGO_BUILD_WARNINGS=deny cargo clippy --all-targets --locked  # Cargo 1.97+
cargo test --locked
```

## Dependencies

- **Move to edition 2024:** run `cargo fix --edition` first, then set
  `edition = "2024"`. Edition changes only reach crates that opt in.
- **Set `rust-version`, the oldest Rust you support:** Cargo prefers dependency
  versions that fit it (edition 2024 default), and an older toolchain is told
  the version it needs, unless its Cargo can't read your edition at all.
- **Run `cargo deny check advisories` in CI,** unless Dependabot alerts are on:
  either one reports dependencies with known vulnerabilities.

## Python extensions (PyO3)

Write the current names; older code and model memory use the old ones.

| Old | Current |
|---|---|
| `Python::with_gil`, `py.allow_threads` | `Python::attach`, `py.detach` |
| `.downcast()`, `GILOnceCell` | `.cast()`, `PyOnceLock` |
| `extension-module` feature | remove it (maturin 1.9.4 or newer) |

- **Keep logic in plain Rust; `#[pyfunction]` only converts and calls:** Rust
  tests then cover it. Clippy and `cargo test` both need a Python, so set one up
  in CI (`uv run` hands Cargo the project's). On Linux, if the test binary can't
  load `libpython`, set `LD_LIBRARY_PATH` to that Python's `sysconfig` `LIBDIR`.
- **Take Rust types and a whole batch per call:** arguments are converted, and
  many small calls take longer than one large one.
- **Turn errors into exceptions** with `impl From<MyError> for PyErr`: a panic
  raises `PanicException`, which `except Exception` does not catch.
- **Wrap pure-Rust work over a few milliseconds in `py.detach(|| …)`:** other Python
  threads keep running.
- **Assume many threads call you:** PyO3 0.28+ marks modules free-threading
  safe unless you write `gil_used = true`.
- **Return `list`, `tuple` or `dict` by default, a `#[pyclass]` for named fields
  or methods:** read the callers first, since `a, b = result` can break.
- **Ship a `<module>.pyi` stub** for type checkers. Pure Rust project: put it
  next to `pyproject.toml`, or the wheel omits it (maturin adds `py.typed`).
  Crate in a subfolder: the sdist omits it unless `[tool.maturin]` has
  `include = [{ path = "<module>.pyi", format = "sdist" }]`.
  Mixed project: put it in the Python package and add `py.typed` yourself.
- **With uv, set `cache-keys` under `[tool.uv]`:** by default a `.rs` edit
  rebuilds nothing, so `uv run pytest` tests the old binary. Replace that with
  `[{ file = "pyproject.toml" }, { file = "Cargo.*" }, { file = "src/**/*.rs" }]`
  (crate in a subfolder: prefix its folder to `Cargo.*` and `src`).
- **`abi3-pyXY` gives one wheel per platform,** but free-threaded Python can't
  load it (`abi3t` needs 3.15).
- **Test both sides:** `cargo test` for logic, then `maturin develop` and
  pytest for the boundary.
- **With a pure-Python fallback, fail the tests when the compiled module is
  missing,** don't skip them: `except ImportError` hides a broken build.
- **Time only release builds** (`maturin develop --release`): the default debug
  build is far slower and misleads.

```rust
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[derive(Debug, thiserror::Error)]
#[error("min_len must be at least 1")]
pub struct ZeroLength;

impl From<ZeroLength> for PyErr {
    fn from(error: ZeroLength) -> PyErr {
        PyValueError::new_err(error.to_string())
    }
}

/// Plain Rust, so `cargo test` reaches it directly.
/// ```
/// let words = ["alpha".to_string(), "be".to_string()];
/// assert_eq!(wordstats::count_long(&words, 5)?, 1);
/// # Ok::<(), wordstats::ZeroLength>(())
/// ```
pub fn count_long(words: &[String], min_len: usize) -> Result<usize, ZeroLength> {
    if min_len == 0 {
        return Err(ZeroLength);
    }
    let long = words.iter().filter(|w| w.chars().count() >= min_len);
    Ok(long.count())
}

#[pymodule]
mod wordstats {
    use super::ZeroLength;
    use pyo3::prelude::*;

    #[pyfunction]
    #[pyo3(signature = (words, min_len = 5))]
    #[expect(clippy::needless_pass_by_value, reason = "PyO3 rejects &[String]")]
    fn count_long(words: Vec<String>, min_len: usize) -> Result<usize, ZeroLength> {
        super::count_long(&words, min_len)
    }
}
```

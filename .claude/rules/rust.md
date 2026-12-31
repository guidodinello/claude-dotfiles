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

Rust-specific rules only; general engineering advice is in `python.md`.
Checked 2026-12-31: Rust 1.101 (edition 2024), PyO3 0.30, maturin 1.17.

## Errors

- **Return `Result` when failure is expected** (bad input, missing file): the
  caller can then decide what to do.
- **Panic only for a bug** (a broken invariant or contract), and document it
  under `# Panics`: no caller can recover from wrong code.
- **Write `expect("why this cannot fail")`, not `unwrap()`,** outside tests: the
  message is what you read when the assumption breaks.
- **Give a library its own error type that implements `Error`** (`thiserror`
  writes it), and keep `anyhow` for binaries: callers can match on an `enum`.

## Ownership in signatures

- **Borrow to read (`&str`, `&[T]`, `&Path`),** not `String` or `&Vec<T>`: any
  caller can pass them without allocating.
- **Take the owned type to keep or consume it:** the caller can hand the value
  over, and you don't clone a borrowed one.
- **Don't `.clone()` to quiet the borrow checker** before trying a borrow or a
  move (`into_iter`, `std::mem::take`): a clone usually allocates.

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

- **Put unit tests in the file** (`#[cfg(test)] mod tests`) and public-API tests
  in `tests/`: the second kind sees only what users see.
- **Give public functions a `///` example that asserts:** `cargo test` runs it,
  so the docs can't silently go stale.
- **Use `?` in those examples, not `unwrap`:** people copy them as written.
- **Add `"rlib"` to a `cdylib`-only `crate-type`:** without a library target,
  doc tests are skipped silently and `tests/` can't import the crate.

## Lints, format, CI

```toml
[lints.rust]
unsafe_code = "forbid"          # remove only if the crate needs `unsafe`

[lints.clippy]
unwrap_used = "warn"            # say why it can't fail, with `expect`
needless_pass_by_value = "warn" # owned argument that is only read
unnecessary_wraps = "warn"      # `Result` that is never `Err`
undocumented_unsafe_blocks = "warn"
```

- **Add `allow-unwrap-in-tests = true` to `clippy.toml`:** a panic is how a test
  fails.
- **Pick single lints, never all of `restriction` or `pedantic`:** some
  contradict each other or fire on good code.
- **Silence a lint with `#[expect(lint, reason = "…")]`, not `#[allow]`:** it
  warns once the exception is no longer needed.
- **Keep rustfmt's defaults:** every Rust project then reads alike.
- **Run these three in CI;** `--locked` fails if `Cargo.lock` is out of date:

```sh
cargo fmt --check
CARGO_BUILD_WARNINGS=deny cargo clippy --all-targets --locked  # Cargo 1.97+
cargo test --locked
```

## Dependencies and `unsafe`

- **Set `edition = "2024"`** (`cargo fix --edition` helps migrate): edition
  changes only reach crates that opt in.
- **Commit `Cargo.lock`:** CI and your machine then build the same versions.
- **Set `rust-version` in `[package]`:** an older toolchain then says why it
  fails.
- **Run `cargo deny check advisories` in CI:** it reports dependencies with
  known vulnerabilities.
- **Avoid `unsafe`** unless no safe API can do the job: inside it, you make the
  guarantees the compiler used to check.
- **Give each `unsafe` block a `// SAFETY:` comment:** reviewers can only check
  a reason that is written down.

## Python extensions (PyO3)

Write the current names; older code and model memory use the old ones.

| Old | Current |
|---|---|
| `Python::with_gil`, `py.allow_threads` | `Python::attach`, `py.detach` |
| `.downcast()`, `GILOnceCell` | `.cast()`, `PyOnceLock` |
| `extension-module` feature | remove it (maturin 1.9.4 or newer) |

- **Keep logic in plain Rust; `#[pyfunction]` only converts and calls:** the
  logic is then testable without Python.
- **Take Rust types and a whole batch per call:** converting copies, and a call
  per item can cost more than the work.
- **Turn errors into exceptions** with `impl From<MyError> for PyErr`: a panic
  raises `PanicException`, which `except Exception` does not catch.
- **Wrap pure-Rust work over a few milliseconds in `py.detach`:** other Python
  threads keep running.
- **Assume many threads call you:** PyO3 0.28+ marks modules free-threading
  safe unless you write `gil_used = true`.
- **Return `list`, `tuple` or `dict` by default, a `#[pyclass]` for named fields
  or methods:** read the callers first, since `a, b = result` can break.
- **Ship a `<module>.pyi` stub** so type checkers can see into the module. In a
  pure Rust project it goes next to `pyproject.toml`, or the wheel omits it.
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

// Plain Rust: `cargo test` reaches it without Python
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
    #[expect(clippy::needless_pass_by_value, reason = "PyO3 needs a Vec")]
    fn count_long(py: Python, words: Vec<String>, min_len: usize) -> Result<usize, ZeroLength> {
        py.detach(|| super::count_long(&words, min_len))
    }
}
```

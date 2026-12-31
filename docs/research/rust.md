# Sources for `rust.md`

The reference behind [`.claude/rules/rust.md`](../../.claude/rules/rust.md), made with
[How research-backed guidance is made](../research-process.md).

## Purpose

Read by coding agents whenever they touch a `.rs` file or a `Cargo.toml`, for an owner who is
learning Rust and whose Rust is mostly Python extensions.

**Compiled and checked 2026-12-31** for Rust 1.101.0 (edition 2024), PyO3 0.30.1 (needs Rust 1.85)
and maturin 1.17.3. A second agent, given only the claims and the URLs, matched each against the raw
text with `curl`: of 59 claims, 51 held and 8 said more than their source did (one only in which page
it cited). None was wrong, and the 8 were reworded, re-cited or removed.

## Questions

Started from: errors and `unwrap`, ownership in signatures, iterators or indexing, types that rule
out bad states, tests and doc tests, lints and CI, dependencies, `unsafe`, and Python extensions.

Added by the survey (tables of contents, default lints, recent changes), none in the first outline:

- integer overflow and `as` casts (a Python `int` does neither)
- `len()` and slicing count bytes, not characters
- `HashMap` iteration order (a Python `dict` keeps insertion order)
- debug versus release builds when timing

Added after the baseline, which left the crate on edition 2021: moving to the current edition.

## Claims

Tags are those of the process page. Strength is given for judgments only; a blank is a documented
fact. The rule was checked against the raw files; the links show the same files.

### Errors

| Claim | Source | Tag | Strength |
|---|---|---|---|
| `Result` for expected failure | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md) | `[V]` |  |
| Panic only for a bug | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md), [MS M-PANIC-ON-BUG](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/correctness/M-PANIC-ON-BUG.md) | `[V]` |  |
| Document panics under `# Panics` | [API C-FAILURE](https://github.com/rust-lang/api-guidelines/blob/master/src/documentation.md) | `[V]` |  |
| `expect` with the reason, not `unwrap` | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md) | `[V]` | Weak |
| Public errors implement `Error` | [API C-GOOD-ERR](https://github.com/rust-lang/api-guidelines/blob/master/src/interoperability.md) | `[V]` |  |
| Own error type in libraries, `anyhow` in binaries | [MS M-APP-ERROR](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/apps/M-APP-ERROR.md) | `[V]` | Weak |

### Ownership, strings, collections, types

| Claim | Source | Tag | Strength |
|---|---|---|---|
| Read through `&str`, not `&String` | [Book 4.3](https://github.com/rust-lang/book/blob/main/src/ch04-03-slices.md) | `[V]` |  |
| Take ownership when you need it | [API C-CALLER-CONTROL](https://github.com/rust-lang/api-guidelines/blob/master/src/flexibility.md) | `[V]` |  |
| A clone usually allocates | [Perf Book](https://github.com/nnethercote/perf-book/blob/master/src/heap-allocations.md) | `[V]` |  |
| Iterate; index when positions matter | [Perf Book](https://github.com/nnethercote/perf-book/blob/master/src/bounds-checks.md) | `[V]` | Weak |
| `len` and slicing count bytes | [Book 8.2](https://github.com/rust-lang/book/blob/main/src/ch08-02-strings.md) | `[V]` |  |
| `HashMap` order is arbitrary, `BTreeMap` sorted | [std HashMap](https://github.com/rust-lang/rust/blob/master/library/std/src/collections/hash/map.rs), [std BTreeMap](https://github.com/rust-lang/rust/blob/master/library/alloc/src/collections/btree/map.rs) | `[V]` |  |
| Types over `bool` and `Option` flags | [API C-CUSTOM-TYPE](https://github.com/rust-lang/api-guidelines/blob/master/src/type-safety.md) | `[V]` | Weak |
| Newtypes with private fields | [API C-NEWTYPE](https://github.com/rust-lang/api-guidelines/blob/master/src/type-safety.md), [API C-STRUCT-PRIVATE](https://github.com/rust-lang/api-guidelines/blob/master/src/future-proofing.md) | `[V]` | Weak |
| No catch-all arm on your own enums | [Book 6.2](https://github.com/rust-lang/book/blob/main/src/ch06-02-match.md) | `[V]` | Weak |
| `as` truncates | [Reference](https://github.com/rust-lang/reference/blob/master/src/expressions/operator-expr.md) | `[V]` |  |
| Release builds wrap on overflow | [Book 3.2](https://github.com/rust-lang/book/blob/main/src/ch03-02-data-types.md) | `[V]` |  |

### Tests, lints, dependencies, `unsafe`

| Claim | Source | Tag | Strength |
|---|---|---|---|
| Unit tests beside code, `tests/` for the public API | [Book 11.3](https://github.com/rust-lang/book/blob/main/src/ch11-03-test-organization.md) | `[V]` |  |
| `cargo test` runs doc examples of a library | [cargo test](https://github.com/rust-lang/cargo/blob/master/doc/book/src/commands/cargo-test.md) | `[V]` |  |
| `?` in examples | [API C-QUESTION-MARK](https://github.com/rust-lang/api-guidelines/blob/master/src/documentation.md) | `[V]` |  |
| A `cdylib`-only crate skips doc tests | [Cargo source, `doctestable`](https://github.com/rust-lang/cargo/blob/master/src/workspace/manifest.rs) | `[V]` |  |
| `[lints]` table | [Cargo manifest](https://github.com/rust-lang/cargo/blob/master/doc/book/src/reference/manifest.md) | `[V]` |  |
| Pick single lints | [Clippy README](https://github.com/rust-lang/rust-clippy/blob/master/README.md) | `[V]` |  |
| `allow-unwrap-in-tests` | [Clippy config](https://github.com/rust-lang/rust-clippy/blob/master/book/src/lint_configuration.md) | `[V]` |  |
| `#[expect]` over `#[allow]` | [Reference](https://github.com/rust-lang/reference/blob/master/src/attributes/diagnostics.md) | `[V]` |  |
| rustfmt defaults are the Style Guide | [rustfmt](https://github.com/rust-lang/rustfmt/blob/main/README.md) | `[V]` |  |
| `--locked`, `CARGO_BUILD_WARNINGS` | [cargo test](https://github.com/rust-lang/cargo/blob/master/doc/book/src/commands/cargo-test.md), [Cargo config](https://github.com/rust-lang/cargo/blob/master/doc/book/src/reference/config.md) | `[V]` |  |
| Edition changes are opt-in; `cargo fix --edition` | [Editions](https://github.com/rust-lang/edition-guide/blob/master/src/editions/index.md), [Transitioning](https://github.com/rust-lang/edition-guide/blob/master/src/editions/transitioning-an-existing-project-to-a-new-edition.md) | `[V]` |  |
| Commit `Cargo.lock` | [Cargo guide](https://github.com/rust-lang/cargo/blob/master/doc/book/src/guide/cargo-toml-vs-cargo-lock.md) | `[V]` |  |
| `rust-version` | [Cargo reference](https://github.com/rust-lang/cargo/blob/master/doc/book/src/reference/rust-version.md) | `[V]` |  |
| `cargo deny check advisories` | [cargo-deny](https://github.com/EmbarkStudios/cargo-deny/blob/main/docs/src/checks/advisories/README.md) | `[V]` |  |
| `unsafe` moves the guarantees to you | [Nomicon](https://github.com/rust-lang/nomicon/blob/master/src/safe-unsafe-meaning.md) | `[V]` |  |
| `// SAFETY:` comments (a standard library convention) | [std dev guide](https://github.com/rust-lang/std-dev-guide/blob/master/src/policy/safety-comments.md) | `[V]` | Weak |

### PyO3 and maturin

| Claim | Source | Tag | Strength |
|---|---|---|---|
| 0.26 and 0.27 names (`PyOnceLock` is a new type, not a rename) | [Migration](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/migration.md) | `[V]` |  |
| `extension-module` is deprecated | [FAQ](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/faq.md) | `[V]` |  |
| Glue only translates | [MS M-FFI-TRANSLATES](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/ffi/M-FFI-TRANSLATES.md) | `[V]` | Weak |
| Converting arguments costs; batch calls | [Conversion tables](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/conversions/tables.md) | `[V]` | Weak |
| `From<MyError> for PyErr` | [Error handling](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/function/error-handling.md) | `[V]` |  |
| `PanicException` is a `BaseException` | [panic.rs](https://github.com/PyO3/pyo3/blob/v0.30.1/src/panic.rs) | `[V]` |  |
| Detach for work of several milliseconds | [Performance](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/performance.md) | `[V]` |  |
| Free-threading is the default since 0.28 | [Migration](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/migration.md), [Free-threading](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/free-threading.md) | `[V]` |  |
| `.pyi` stub and `py.typed` | [maturin layout](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/project_layout.md) | `[V]` |  |
| `abi3` and free-threaded Python | [Building](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/building-and-distribution.md) | `[V]` |  |
| `maturin develop` builds in debug | [Local development](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/local_development.md), [Perf Book](https://github.com/nnethercote/perf-book/blob/master/src/build-configuration.md) | `[V]` |  |

## Checked by running

On macOS with the versions above:

- `unsafe_code = "forbid"` compiles with PyO3's macros.
- `cargo test` links without the `extension-module` feature.
- A failing doc test in a `cdylib`-only crate never runs; adding `rlib` runs it.
- Every code block in the rule compiles, is `rustfmt`-clean and passes Clippy with the rule's
  `[lints]` table. The PyO3 block builds with maturin, passes a Rust test that unwraps and passes
  pytest.
- The stub reaches the wheel from the folder of `pyproject.toml`, and is left out without a warning
  from a crate folder below it.
- The rule loads for `.rs` and `Cargo.toml` and not for `.txt`.

## Curating

Cut because the baseline already did it unaided: rescanning a string with `chars().nth`, moving
values instead of cloning them (and its code example), `#[pyclass(frozen)]`. Cut because a default or
listed lint enforces it: looping over a range to index, a missing `# Safety` section, a needless
`PyResult`. Cut for space: a second error-handling example.

## Trying it

The same prompt ("improve it") on two copies of one consumer, a small PyO3 fuzzy matcher, each in a
fresh headless session (`claude-opus-5-6`), one without the rule and one with it.

| | Without the rule | With the rule |
|---|---|---|
| `chars().nth` rescan, `unwrap`, default argument | fixed | fixed |
| deprecated `extension-module` feature | kept | removed |
| `rlib` beside `cdylib` | no | yes |
| edition 2024, `rust-version`, `[lints]` | no | yes |
| `.pyi` stub | no | yes |
| Python test when the compiled module is missing | skips | fails |
| `py.detach` | not needed | not needed |
| CI runs fmt, clippy and tests | no | no, offered |

`py.detach` was not needed: a call over 300 short names takes 157 µs in a release build, far under
the rule's few milliseconds. The run with the rule opened `rust.md` as a file before
any `.rs` file, so it says nothing about the path trigger, which was tested on its own. Its Python
tests could not run in that session; run afterwards, 26 passed, and the built wheel carried the stub.

## Disagreements

- **Lint against `unwrap`.** The Book calls `unwrap` fine in examples, prototypes and tests; the lint
  is off by default. The rule turns it on outside tests. Cost: noise while prototyping. Weak.
- **Typed errors or `anyhow`.** Typed errors let callers match; `anyhow` is less code. The rule splits
  by library and binary, as Microsoft's guidelines do. Weak.
- **Overflow.** "Release builds wrap" has an exception: the
  [Reference](https://github.com/rust-lang/reference/blob/master/src/expressions/operator-expr.md) says `MIN / -1` panics in release too.
- **Clippy in CI** (docs on `master`, 2026-12-31). The
  [CI page](https://github.com/rust-lang/rust-clippy/blob/master/book/src/continuous_integration/github_actions.md) says `-Dwarnings` through
  `RUSTFLAGS`; the [usage page](https://github.com/rust-lang/rust-clippy/blob/master/book/src/usage.md) recommends `CARGO_BUILD_WARNINGS=deny`
  since Cargo 1.97. The rule takes the second.
- **2024 style edition** (`master`, 2026-12-31). The
  [Style Guide](https://github.com/rust-lang/rust/blob/master/src/doc/style-guide/src/editions.md) still calls it nightly-only; the
  [1.85.0 announcement](https://github.com/rust-lang/blog.rust-lang.org/blob/main/content/Rust-1.85.0.md) says it
  stabilized the 2024 edition. It is stable.
- **Free-threaded stable ABI** (PyO3 0.30.1): the example on the process page. `abi3t` exists.

## Not used

- **Rust Design Patterns**: unofficial, and adds nothing the API Guidelines lack. Don't add it without
  a reason.
- **Blog posts and "awesome" lists**: leads only.

## Known gaps

- Not covered: async, threads inside Rust, traits and generics, macros, FFI other than PyO3, profiling.
- No source for three rules, reasoned from the one consumer looked at: return plain types or a class,
  test both sides of the boundary, and fail tests on the pure-Python fallback.
- Several judgments rest on one source; the process page asks for two.
- One baseline and one rerun, one model, one crate. A rule cut because the baseline got it right may
  still be needed by a weaker model or a bigger task.
- None of the judgments has an outcome measurement behind it.

## Look again

A new edition, a new PyO3 minor version, a rule that proves wrong, or else 2027-12.

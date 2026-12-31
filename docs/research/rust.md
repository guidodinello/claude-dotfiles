# Sources for `rust.md`

The reference behind [`.claude/rules/rust.md`](../../.claude/rules/rust.md), made with
[How research-backed guidance is made](../research-process.md).

## Purpose

Read by coding agents whenever they touch a `.rs` file or a `Cargo.toml`, for an owner who is
learning Rust and whose Rust is mostly Python extensions.

**Compiled and checked 2026-12-31** for Rust 1.101.0 (edition 2024), PyO3 0.30.1 (needs Rust 1.85),
maturin 1.17.3 and uv 0.13.13. Agents that had not written the notes matched the claims against the raw text
with `curl`. At the first compile, a first pass over 68 rows found 52 held and 16 said more than their source, none
unsupported. Those 16 were reworded, and the reworded and added rows were checked again until all held.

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

Each row says only what its source says. A directive that goes further has its own row, marked
reasoned. Strength is for judgments; a blank is a documented fact. Rust, Cargo, Clippy, PyO3,
maturin, uv, thiserror and Python link to release tags; the rest link to their default branch.

### Errors

| Claim | Source | Tag | Strength |
|---|---|---|---|
| `Result` is a good default for a function that might fail | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md) | `[V]` | Weak |
| Returning `Result` leaves the caller to decide what to do | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md) | `[V]` | Weak |
| A broken contract is a bug the caller can't recover from: panic | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md), [MS M-PANIC-ON-BUG](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/correctness/M-PANIC-ON-BUG.md) | `[V]` | Weak |
| Panic only for a bug | reasoned: a caller may want to handle any other failure | none | Weak |
| Panic conditions go under `# Panics` | [API C-FAILURE](https://github.com/rust-lang/api-guidelines/blob/master/src/documentation.md) | `[V]` | Weak |
| Production code mostly uses `expect`, not `unwrap` | [Book 9.2](https://github.com/rust-lang/book/blob/main/src/ch09-02-recoverable-errors-with-result.md) | `[V]` | Weak |
| The `expect` message is what the panic shows | [Book 9.2](https://github.com/rust-lang/book/blob/main/src/ch09-02-recoverable-errors-with-result.md) | `[V]` |  |
| `expect` is appropriate when you know it can't fail; say why in its message | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md) | `[V]` | Weak |
| `unwrap` and `expect` suit examples, prototypes and tests | [Book 9.3](https://github.com/rust-lang/book/blob/main/src/ch09-03-to-panic-or-not-to-panic.md) | `[V]` | Weak |
| Public error types implement `Error` | [API C-GOOD-ERR](https://github.com/rust-lang/api-guidelines/blob/master/src/interoperability.md) | `[V]` | Weak |
| `thiserror` derives `Error` | [thiserror 2.0.28](https://github.com/dtolnay/thiserror/blob/2.0.28/README.md) | `[V]` |  |
| Applications may use `anyhow`; libraries follow the library error guideline | [MS M-APP-ERROR](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/apps/M-APP-ERROR.md) | `[V]` | Weak |
| Callers of a library should be able to tell failures apart | reasoned: they may want to handle each one differently | none | Weak |

### Ownership, strings, collections

| Claim | Source | Tag | Strength |
|---|---|---|---|
| A `&str` parameter accepts `&String`, string slices and literals | [Book 4.3](https://github.com/rust-lang/book/blob/main/src/ch04-03-slices.md) | `[V]` |  |
| Borrow an argument the function doesn't need to own | [API C-CALLER-CONTROL](https://github.com/rust-lang/api-guidelines/blob/master/src/flexibility.md) | `[V]` | Weak |
| Borrow as `&str`, `&[T]` and `&Path` | reasoned: any caller can lend them without allocating | none | Weak |
| `ptr_arg`, on by default, flags `&String`, `&Vec` and `&PathBuf` parameters | [Clippy `ptr_arg`](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/ptr/mod.rs) | `[V]` |  |
| Take ownership when the function needs it, not borrow and clone | [API C-CALLER-CONTROL](https://github.com/rust-lang/api-guidelines/blob/master/src/flexibility.md) | `[V]` | Weak |
| Cloning heap data usually allocates | [Perf Book](https://github.com/nnethercote/perf-book/blob/master/src/heap-allocations.md) | `[V]` |  |
| Try a borrow or a move (`into_iter`, `std::mem::take`) before `.clone()` | reasoned: a clone added to satisfy the compiler hides who owns the value | none | Weak |
| `needless_range_loop`, on by default, flags indexing over `0..len` | [Clippy](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/loops/mod.rs) | `[V]` |  |
| Index only when positions are the algorithm | reasoned: an iterator has no index to get wrong, and the lint only sees range loops | none | Weak |
| `len` and slices count bytes; slicing inside a character panics | [Book 8.2](https://github.com/rust-lang/book/blob/main/src/ch08-02-strings.md) | `[V]` |  |
| `HashMap` order is arbitrary; `BTreeMap` iterates by key | [std HashMap](https://github.com/rust-lang/rust/blob/1.101.0/library/std/src/collections/hash/map.rs), [std BTreeMap](https://github.com/rust-lang/rust/blob/1.101.0/library/alloc/src/collections/btree/map.rs) | `[V]` |  |
| A Python `dict` keeps insertion order | [Python 3.14 types](https://github.com/python/cpython/blob/v3.14.3/Doc/library/stdtypes.rst) | `[V]` |  |
| Sort, or use `BTreeMap`, where order shows | reasoned: output and tests would otherwise change between runs | none | Weak |

### Types

| Claim | Source | Tag | Strength |
|---|---|---|---|
| States encoded as types make invalid states compile errors | [Book 18.3](https://github.com/rust-lang/book/blob/main/src/ch18-03-oo-design-patterns.md) | `[V]` | Weak |
| An `enum` with data, not flags and `Option`s | reasoned: it is the smallest way to do that: each variant holds only what is valid in it | none | Weak |
| A newtype keeps values of one underlying type from being mixed up | [API C-NEWTYPE](https://github.com/rust-lang/api-guidelines/blob/master/src/type-safety.md) | `[V]` | Weak |
| Wrap IDs and units in a newtype with a private field | reasoned: mixing two up stops compiling, and a constructor can validate | none | Weak |
| Private fields let a type keep its invariants | [API C-STRUCT-PRIVATE](https://github.com/rust-lang/api-guidelines/blob/master/src/future-proofing.md) | `[V]` | Weak |
| A `match` must cover every value | [Book 6.2](https://github.com/rust-lang/book/blob/main/src/ch06-02-match.md) | `[V]` |  |
| A `_` arm can miss variants added by library updates | [Clippy `wildcard_enum_match_arm`](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/matches/mod.rs) | `[V]` | Weak |
| No catch-all arm, `_` or a binding, on your own enums | reasoned: the compiler then lists every `match` to update | none | Weak |
| `as` truncates when casting to a smaller integer | [Reference](https://github.com/rust-lang/reference/blob/master/src/expressions/operator-expr.md) | `[V]` |  |
| Release builds wrap on integer overflow by default | [Book 3.2](https://github.com/rust-lang/book/blob/main/src/ch03-02-data-types.md) | `[V]` |  |
| `TryFrom` is a conversion that may fail | [std `convert`](https://github.com/rust-lang/rust/blob/1.101.0/library/core/src/convert/mod.rs) | `[V]` |  |
| `checked_*` arithmetic returns `None` on overflow | [std integers](https://github.com/rust-lang/rust/blob/1.101.0/library/core/src/num/int_macros.rs) | `[V]` |  |
| Convert outside numbers with `TryFrom` and `checked_*` | reasoned: a Python `int` has no size limit, and `as` reports nothing | none | Weak |

### Tests and doc tests

| Claim | Source | Tag | Strength |
|---|---|---|---|
| Unit tests sit beside the code; `tests/` uses the public API only | [Book 11.3](https://github.com/rust-lang/book/blob/main/src/ch11-03-test-organization.md) | `[V]` |  |
| `cargo test` runs a library's doc examples | [cargo test](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/commands/cargo-test.md) | `[V]` |  |
| Doc tests make sure examples are up to date and working | [rustdoc](https://github.com/rust-lang/rust/blob/1.101.0/src/doc/rustdoc/src/write-documentation/documentation-tests.md) | `[V]` |  |
| Public functions should have a rustdoc example, within reason | [API C-EXAMPLE](https://github.com/rust-lang/api-guidelines/blob/master/src/documentation.md) | `[V]` | Weak |
| Examples use `?`, not `unwrap`: users copy them | [API C-QUESTION-MARK](https://github.com/rust-lang/api-guidelines/blob/master/src/documentation.md) | `[V]` | Weak |
| A public example should assert | reasoned: without it the doc test only shows that the code runs | none | Weak |
| A doc test using `?` needs a `Result` to return, as with a hidden `Ok::<(), E>(())` | [rustdoc](https://github.com/rust-lang/rust/blob/1.101.0/src/doc/rustdoc/src/write-documentation/documentation-tests.md) | `[V]` |  |
| Only a `lib`, `rlib` or `proc-macro` library gets doc tests | [Cargo source, `doctestable`](https://github.com/rust-lang/cargo/blob/rust-1.101.0/src/workspace/manifest.rs) | `[V]` |  |
| `tests/` can't import a `cdylib`-only crate; the fix is `cdylib` and `rlib` | [PyO3 FAQ](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/faq.md) | `[V]` |  |

### Lints, format, CI

| Claim | Source | Tag | Strength |
|---|---|---|---|
| Lint levels can be set in `Cargo.toml` under `[lints]` | [Cargo manifest](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/reference/manifest.md) | `[V]` |  |
| `unwrap_used` flags `unwrap`; off by default | [Clippy](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/methods/mod.rs) | `[V]` |  |
| `needless_pass_by_value` flags an owned argument that isn't consumed; off by default | [Clippy](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/needless_pass_by_value.rs) | `[V]` |  |
| `unnecessary_wraps` flags private functions that only return `Ok` or `Some`; off by default | [Clippy](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/unnecessary_wraps.rs) | `[V]` |  |
| `undocumented_unsafe_blocks` flags `unsafe` blocks and impls without `// SAFETY:`; off by default | [Clippy](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/undocumented_unsafe_blocks.rs) | `[V]` |  |
| Turn those four on, and forbid `unsafe` until needed | reasoned: each catches a learner's mistake that no default reports | none | Weak |
| A `forbid` lint can't be lowered by a later attribute: trying is an error, except `deny`, which is ignored | [rustc lint levels](https://github.com/rust-lang/rust/blob/1.101.0/src/doc/rustc/src/lints/levels.md) | `[V]` |  |
| `allow-unwrap-in-tests` permits `unwrap` in tests | [Clippy config](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/book/src/lint_configuration.md) | `[V]` |  |
| A test fails when something in it panics | [Book 11.1](https://github.com/rust-lang/book/blob/main/src/ch11-01-writing-tests.md) | `[V]` |  |
| Set `allow-unwrap-in-tests` | reasoned: a panic is how a test fails | none | Weak |
| Don't enable `restriction` as a whole: its lints may contradict others | [Clippy README](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/README.md) | `[V]` | Weak |
| `pedantic` is rather strict or has occasional false positives | [Clippy README](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/README.md) | `[V]` |  |
| Pick from `pedantic` | reasoned: the README also offers the whole group, but a learner should get warnings worth fixing | none | Weak |
| `#[expect]` takes a `reason` and warns when its lint no longer fires | [Reference](https://github.com/rust-lang/reference/blob/master/src/attributes/diagnostics.md) | `[V]` |  |
| Clippy can flag `#[allow]` and suggest `#[expect]` | [Clippy `allow_attributes`](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/clippy_lints/src/attrs/mod.rs) | `[V]` | Weak |
| `rustfmt --check` exits with 1 and prints the differences when code isn't formatted | [rustfmt](https://github.com/rust-lang/rustfmt/blob/main/README.md) | `[V]` |  |
| `--locked` fails when `Cargo.lock` would change | [cargo test](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/commands/cargo-test.md) | `[V]` |  |
| `--all-targets` also checks tests, examples and benches | [cargo check](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/commands/cargo-check.md) | `[V]` |  |
| `CARGO_BUILD_WARNINGS=deny` fails on lint warnings in your own packages (Cargo 1.97+) | [Cargo config](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/reference/config.md) | `[V]` |  |
| Run the three commands in CI | reasoned: a check nobody runs stops holding | none | Weak |

### Dependencies and `unsafe`

| Claim | Source | Tag | Strength |
|---|---|---|---|
| A new edition applies only to crates that opt in | [Editions](https://github.com/rust-lang/edition-guide/blob/master/src/editions/index.md) | `[V]` |  |
| Run `cargo fix --edition` first, then change the `edition` field | [Transitioning](https://github.com/rust-lang/edition-guide/blob/master/src/editions/transitioning-an-existing-project-to-a-new-edition.md) | `[V]` |  |
| Move to edition 2024 | reasoned: current docs and examples assume it | none | Weak |
| When in doubt, commit `Cargo.lock`, which records exact versions | [Cargo guide](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/guide/cargo-toml-vs-cargo-lock.md) | `[V]` | Weak |
| `rust-version` makes Cargo report an unsupported toolchain clearly | [Cargo reference](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/reference/rust-version.md) | `[V]` |  |
| With resolver 3, the default in edition 2024, the resolver prefers dependency versions whose Rust version fits yours | [Cargo resolver](https://github.com/rust-lang/cargo/blob/rust-1.101.0/doc/book/src/reference/resolver.md) | `[V]` |  |
| Set `rust-version` | reasoned: edition 2024 and new libraries raise the minimum toolchain | none | Weak |
| `cargo deny check advisories` reports crates with security advisories, from RustSec by default | [cargo-deny](https://github.com/EmbarkStudios/cargo-deny/blob/main/docs/src/checks/advisories/README.md) | `[V]` |  |
| By default an unmaintained advisory fails it only for a direct dependency of a workspace crate, and a yanked crate only warns | [config](https://github.com/EmbarkStudios/cargo-deny/blob/main/docs/src/checks/advisories/cfg.md), [cfg.rs](https://github.com/EmbarkStudios/cargo-deny/blob/main/src/advisories/cfg.rs) | `[V]` |  |
| Dependabot scans the default branch and alerts on new advisories and changed dependencies, for GitHub-reviewed advisories (and, on Enterprise Cloud, your enterprise's own) | [Dependabot alerts](https://github.com/github/docs/blob/main/content/code-security/concepts/supply-chain-security/dependabot-alerts.md) | `[V]` |  |
| With `Cargo.lock`, Dependabot can find vulnerable direct and indirect dependencies | [Supported ecosystems](https://github.com/github/docs/blob/main/content/code-security/reference/supply-chain-security/dependency-graph-supported-package-ecosystems.md) | `[V]` |  |
| Run it in CI unless Dependabot alerts are on | reasoned: either reports known vulnerabilities as they appear or on the next run | none | Weak |
| In `unsafe` code you uphold contracts the compiler can't check | [Nomicon](https://github.com/rust-lang/nomicon/blob/master/src/safe-unsafe-meaning.md) | `[V]` |  |
| Avoid `unsafe` unless no safe API can do the job | reasoned: every block is a place where the guarantee rests on you | none | Weak |
| The standard library's policy: each `unsafe` block should have a `// SAFETY:` comment | [std dev guide](https://github.com/rust-lang/std-dev-guide/blob/master/src/policy/safety-comments.md) | `[V]` | Weak |
| Give your own `unsafe` blocks a `// SAFETY:` comment | reasoned: a reviewer can only check a reason that is written down | none | Weak |

### PyO3 and maturin

| Claim | Source | Tag | Strength |
|---|---|---|---|
| 0.26 and 0.27 renamed or replaced these APIs (`PyOnceLock` is a new type) | [Migration](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/migration.md) | `[V]` |  |
| Write the current names | reasoned: older code and model answers use the old ones | none | Weak |
| `extension-module` is deprecated: remove it and use maturin 1.9.4 or newer | [FAQ](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/faq.md) | `[V]` |  |
| FFI glue translates and holds no logic | [MS M-FFI-TRANSLATES](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/ffi/M-FFI-TRANSLATES.md) | `[V]` | Analogy |
| Keep the logic in plain Rust | reasoned: Rust tests can then call it without conversions | none | Weak |
| PyO3 takes `PYO3_PYTHON`, else the active virtualenv or Conda environment (neither if both are set), else `python` or `python3` | [Building](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/building-and-distribution.md), [impl_.rs](https://github.com/PyO3/pyo3/blob/v0.30.1/pyo3-build-config/src/impl_.rs) | `[V]` |  |
| By default PyO3 links `libpython`; with no usable interpreter it still attempts stable ABI extension modules, with a warning | [Building](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/building-and-distribution.md), [impl_.rs](https://github.com/PyO3/pyo3/blob/v0.30.1/pyo3-build-config/src/impl_.rs) | `[V]` |  |
| Since Rust 1.90, `x86_64-unknown-linux-gnu` links with LLD by default | [Rust 1.90.0](https://github.com/rust-lang/blog.rust-lang.org/blob/main/content/Rust-1.90.0.md) | `[V]` |  |
| On Linux, set `LD_LIBRARY_PATH` to the Python's `LIBDIR` if the test binary can't load `libpython` | reasoned: the loader doesn't search a uv-managed Python; run below | none | Mixed |
| Taking Rust library types as arguments incurs a conversion cost | [Conversion tables](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/conversions/tables.md) | `[V]` |  |
| For most PyO3 use the conversion cost of Rust types is worth paying | [Conversion tables](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/conversions/tables.md) | `[V]` | Weak |
| Pass a whole batch per call | reasoned: measured below: many small calls take longer than one | none | Weak |
| `From<MyError> for PyErr` turns a returned error into an exception | [Error handling](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/function/error-handling.md) | `[V]` |  |
| A panic reaches Python as `PanicException`, which derives from `BaseException` | [panic.rs](https://github.com/PyO3/pyo3/blob/v0.30.1/src/panic.rs) | `[V]` |  |
| `except Exception` matches only `Exception` and its subclasses; `BaseException` is above it | [Python 3.14 errors](https://github.com/python/cpython/blob/v3.14.3/Doc/tutorial/errors.rst) | `[V]` |  |
| Detaching likely pays for work of multiple milliseconds | [Performance](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/performance.md) | `[V]` | Weak |
| Detaching lets the interpreter proceed during Rust-only work | [Performance](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/performance.md) | `[V]` |  |
| Since 0.28 PyO3 marks modules free-threading safe unless `gil_used = true` | [Migration](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/migration.md), [Free-threading](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/free-threading.md) | `[V]` |  |
| Assume many threads call you | reasoned: PyO3 marks the module safe whether or not your code is | none | Weak |
| Return `list`, `tuple` or `dict` unless fields or methods are wanted, after reading the callers | reasoned: a caller that unpacks breaks when the return type changes | none | Weak |
| A pure Rust project's `<module>.pyi` goes in the project root; maturin adds `py.typed` | [maturin layout](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/project_layout.md) | `[V]` |  |
| Distributing type information takes `py.typed` and stubs or inline types | [maturin layout](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/project_layout.md) | `[V]` |  |
| In a mixed project the stub goes in the Python package, and you add `py.typed` yourself | [maturin layout](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/project_layout.md) | `[V]` |  |
| An sdist has the files of `cargo package`, and `include` with `format = "sdist"` adds others | [maturin distribution](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/distribution.md) | `[V]` |  |
| maturin adds `pyproject.toml` and the Python sources to them | [source_distribution](https://github.com/PyO3/maturin/blob/v1.17.3/src/source_distribution/mod.rs) | `[V]` |  |
| By default uv rebuilds a local project only when `pyproject.toml`, `setup.py` or `setup.cfg` changes, or `src` is added or removed; one named on the command line is always rebuilt | [uv caching](https://github.com/astral-sh/uv/blob/0.13.13/docs/concepts/cache.md) | `[V]` |  |
| `tool.uv.cache-keys` replaces those defaults and takes globs | [uv caching](https://github.com/astral-sh/uv/blob/0.13.13/docs/concepts/cache.md) | `[V]` |  |
| Relative `cache-keys` paths resolve from the folder of `pyproject.toml` | [cache_info.rs](https://github.com/astral-sh/uv/blob/0.13.13/crates/uv-cache-info/src/cache_info.rs) | `[V]` |  |
| List the Rust sources and `Cargo.*` in it | reasoned: otherwise tests run the old binary | none | Weak |
| `abi3` gives one wheel per platform for several versions; free-threaded Python can't load it; `abi3t` needs 3.15 | [Building](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/building-and-distribution.md) | `[V]` |  |
| Test both sides | reasoned: conversions and exceptions exist only at the boundary | none | Weak |
| Fail the tests when the compiled module is missing | reasoned: a fallback behind `except ImportError` passes them with a broken build | none | Weak |
| `maturin develop` builds in debug by default, which is far slower than release | [Local development](https://github.com/PyO3/maturin/blob/v1.17.3/guide/src/local_development.md), [Perf Book](https://github.com/nnethercote/perf-book/blob/master/src/build-configuration.md) | `[V]` |  |
| Time only release builds | reasoned: debug timings don't show what users get | none | Weak |

## Checked by running

On macOS with the versions above:

- `unsafe_code = "forbid"` compiles with PyO3's macros.
- `cargo test` links without the `extension-module` feature.
- A failing doc test in a `cdylib`-only crate never runs, `cargo test` exits 0 and says nothing;
  adding `rlib` runs it.
- PyO3 0.30 rejects a `&[String]` argument, so the example takes a `Vec` and expects the lint.
- `cargo fmt --check` exits 1 on unformatted code.
- `wildcard_enum_match_arm` flags a binding catch-all as well as `_`.
- Every code block in the rule compiles, is `rustfmt`-clean and passes Clippy with the rule's
  `[lints]` table. The PyO3 block passes a Rust test that unwraps and its doc test, builds with
  maturin and passes pytest.
- The stub reaches the wheel from the folder of `pyproject.toml`, and is left out without a warning
  from a crate folder below it.
- The rule loads for `.rs` and `Cargo.toml` and not for `.txt`.
- sdists from four layouts, and a wheel built from each: a stub beside `pyproject.toml` stays when
  the crate is there too, is lost when the crate is in a subfolder, and returns with the rule's
  `include`. A mixed project keeps the stub in its Python package.
- uv without `cache-keys` rebuilt after neither an `.rs` edit nor a `Cargo.toml` edit; with the
  rule's line, after both.
- With no Python on `PATH`, `cargo check`, `build`, `clippy` and `test` fail with "no Python 3.x
  interpreter found", and `test` with `abi3` too. `uv run cargo test` used the project's 3.12, not
  the system's 3.15.
- With the crate in a subfolder, uv rebuilt after an edit only with the folder prefixed to
  `Cargo.*` and `src`. Both inline tables in the rule parse with Python 3.12's `tomllib`.
- With `rust-version = "1.102"`, Cargo 1.101 names it. Cargo 1.84 on an edition 2024 crate stops on
  "feature `edition2024` is required"; on an edition 2021 crate it names the version.
- Under `forbid`, a local `#[expect(unsafe_code)]` is error E0453; under `deny` it compiles.
- Matching 300 short names: one call takes 162 µs, 300 calls of one name 227 µs (best runs, on a
  loaded machine).

`uv run cargo test` in Linux containers (`rust:1.101-slim-bookworm` with no system Python, uv
0.13.13, managed CPython 3.14.10; x86_64 emulated):

| Tests | aarch64 | x86_64 |
|---|---|---|
| plain Rust only | `libpython` not found | pass: the binary doesn't depend on it |
| plain Rust only, `-C linker-features=-lld` | not run | `libpython` not found |
| one calls Python | `libpython` not found | `libpython` not found |

`LD_LIBRARY_PATH` set to `LIBDIR` fixed every failure. An image with its own Python of the same
minor version (`uv:python3.14-bookworm`) hid it: the binary loaded the image's `libpython`, and a
managed 3.12 failed there. A system Python needs `python3-dev`, or linking fails.

## Curating

Cut because the baseline did it unaided: rescanning a string with `chars().nth`, the code example on
moving instead of cloning, `#[pyclass(frozen)]`. Cut because a lint reports it: a missing `# Safety`
section, and a needless `PyResult` (`unnecessary_wraps`, in the `[lints]` table, private functions
only). Cut: a second error example, for space, and `py.detach` in the example, which would have
detached on tiny inputs.

Dropped after the first use, to make room: keeping rustfmt's defaults, and the separate
`Cargo.lock`, `unsafe` and `// SAFETY:` bullets, now in the CI line and the `[lints]` comments.
Nothing enforces the defaults now: `cargo fmt --check` follows the project's own config. It is style
only.

Stayed although something else covers part of it:

- not cloning to quiet the borrow checker: the baseline got it right once, and no lint sees it
- indexing only when positions matter: the lint sees range loops only
- `&[T]` and `&Path`: `ptr_arg` reports `&Vec` and `&PathBuf`, not an owned `Vec` that is only read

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

The first use on real code, [`scripts` #75](https://github.com/guidodinello/scripts/pull/75),
reported five things the rule got wrong or left out.

## Disagreements

- **Lint against `unwrap`.** The Book calls `unwrap` fine in examples, prototypes and tests; the lint
  is off by default. The rule turns it on outside tests. Cost: noise while prototyping.
- **Typed errors or `anyhow`.** Typed errors let callers tell failures apart; `anyhow` is less code.
  The rule splits by library and binary, as Microsoft's guidelines do.
- **Shape of a library's error.** Microsoft wants a
  [struct per situation](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/libs/ux/M-ERRORS-CANONICAL-STRUCTS.md) with helper methods, and no
  inner kind `enum` exposed: it can grow without breaking callers, and it is more code. A public
  `enum` is shorter and callers can match it, but a new variant can break them. The rule picks
  neither.
- **Dependabot or `cargo deny`.** Dependabot needs no job, but it alerts on GitHub-reviewed
  advisories and scans only the default branch, so a pull request is not checked. `cargo deny` runs on
  every CI run, and also fails on an unmaintained direct dependency (its
  [README](https://github.com/EmbarkStudios/cargo-deny/blob/main/docs/src/checks/advisories/README.md) says any; the source says
  direct) and warns on a yanked one, but says nothing between runs. The rule takes either.
- **`unsafe` for speed.** Microsoft [also accepts it](https://github.com/microsoft/rust-guidelines/blob/main/src/guidelines/correctness/M-UNSAFE.md), after
  benchmarking. The rule does not: a hot loop may stay slower, and the owner can't yet review the
  alternative.
- **Overflow.** "Release builds wrap" has an exception: the
  [Reference](https://github.com/rust-lang/reference/blob/master/src/expressions/operator-expr.md) says `MIN / -1` panics in release too.
- **Clippy in CI** (1.101.0). The
  [CI page](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/book/src/continuous_integration/github_actions.md) says `-Dwarnings` through
  `RUSTFLAGS`; the [usage page](https://github.com/rust-lang/rust-clippy/blob/rust-1.101.0/book/src/usage.md) recommends `CARGO_BUILD_WARNINGS=deny`
  since Cargo 1.97. The rule takes the second.
- **2024 style edition** (1.101.0). The
  [Style Guide](https://github.com/rust-lang/rust/blob/1.101.0/src/doc/style-guide/src/editions.md) still calls it nightly-only; the
  [1.85.0 announcement](https://github.com/rust-lang/blog.rust-lang.org/blob/main/content/Rust-1.85.0.md) says it
  stabilized the 2024 edition. It is stable.
- **Free-threaded stable ABI** (PyO3 0.30.1): the example on the process page. `abi3t` exists.

## Not used

- **Rust Design Patterns**: unofficial, and adds nothing the API Guidelines lack. Don't add it without
  a reason.
- **Blog posts and "awesome" lists**: leads only.

## Known gaps

- Not covered: async, threads inside Rust, traits and generics, macros, FFI other than PyO3, profiling.
- Most judgments rest on one source, and the reasoned ones on none, where the process page asks for
  two. None has an outcome measurement behind it.
- The Linux runs used containers only: no desktop distribution, no Windows, and a system Python
  on Debian only.
- No source found for batching calls; PyO3's performance guide says nothing about it.
- One baseline and one rerun, one model, one crate. A rule cut because the baseline got it right may
  still be needed by a weaker model or a bigger task.

## Refresh log

**2026-12-31**, because the first use found gaps. Every source loaded. An agent that had not written
the notes checked 13 new source claims: 9 held and 4 said more than their source. The reworded and
added rows were checked again, and all held.

| Rule | Old | New |
|---|---|---|
| uv | no rule | set `cache-keys` |
| `.pyi` stub | beside `pyproject.toml` | also `include` it when the crate is in a subfolder |
| advisories | `cargo deny` in CI | unless Dependabot alerts are on |
| plain Rust | testable without Python | Clippy and `cargo test` need one; on Linux maybe `LD_LIBRARY_PATH` |
| `rust-version` | an older toolchain says why it fails | unless its Cargo can't read the edition |
| needing `unsafe` | remove the `forbid` line | `deny` plus a local `#[expect]` |

## Look again

A new edition, a new PyO3 minor version, a rule that proves wrong, or else 2027-12.

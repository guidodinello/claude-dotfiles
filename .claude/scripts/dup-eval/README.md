# dup-eval

Measures how well different approaches ("arms") catch one review defect: a pull request adds
a helper, constant, type, schema, test helper or rule that the repository already has, usually
in a file outside the diff. The harness replays past pull requests whose duplicates are known,
runs each arm on them, and counts what it caught.

It builds no detector. An arm is a list of stages, each a command that reads the case on stdin
and prints findings as JSON on stdout. The shipped `reviewer_stage.py` is the first stage: a
read-only headless `claude -p` reviewer. The jscpd, embedding and judge stages ship here too
(see their sections); a stage needs nothing from the harness but stdin, stdout and the working directory.

| File | What it is |
|---|---|
| `dup_eval.py` | The harness CLI |
| `reviewer_stage.py` | Stage: a read-only `claude -p` session reviews the PR |
| `jscpd_stage.py` | Stage: the copy-paste detector jscpd, filtered to lines the PR added |
| `demo.py` | Writes a synthetic repository, cases, arms and labels (also the tests' fixture) |
| `fake_stage.py` | Stage that prints fixed findings, for the demo and the tests |
| `ollama_embed_stage.py` | Stage: candidate generator, nearest neighbours over local embeddings |
| `ollama_judge_stage.py` | Stage: filter, a small local model judges each candidate pair |
| `ollama_client.py` | Helpers the two Ollama stages share (not a stage) |

Plain scripts, Python standard library only, run through the launcher `.claude/scripts/py`.
Tests: `tests/test_dup_eval.py`, `tests/test_dup_eval_jscpd.py`, `tests/test_dup_eval_ollama.py`.

## Try it

```bash
.claude/scripts/py .claude/scripts/dup-eval/demo.py ~/dup-eval-demo
.claude/scripts/py .claude/scripts/dup-eval/dup_eval.py \
  --cases ~/dup-eval-demo/cases.json --arms ~/dup-eval-demo/arms.json \
  --labels ~/dup-eval-demo/labels.json --out ~/dup-eval-demo/out
```

This prints the summary table. `--out` must not exist or must be empty.

## Command

```text
dup_eval.py --cases F --arms F --out DIR [--runs N] [--case ID]... [--arm NAME]...
            [--labels F] [--allow-temp-out]
```

Exit status 0 when the run finished (a failed stage is data), 2 when a file or argument is
invalid (the message names the case, arm or label and the field) or when there is nothing to
evaluate: no case with a `base_sha`, no case, or no arm. A `0 / 0` table would look like a real
result, so that case fails closed. Progress, warnings and errors go to stderr through `logging`;
the summary is the only thing on stdout.

`--out` is refused when it is inside this repo, inside the clone of any case, under a temp
directory (including `/dev/shm`), or an existing non-empty directory. Outputs are results, so they belong somewhere
that survives a reboot. `--allow-temp-out` lifts the temp rule and is for tests and demos only.

SIGTERM, SIGHUP (a dropped terminal) and Ctrl-C stop the stage process group and delete the
checkout before exiting. `results.json` and `summary.md` are written even then, with
`"complete": false` and an "Incomplete" line, so the runs that finished (each one a paid model
call) stay scorable. A rerun starts from scratch into a new `--out`; there is no resume.

## Cases file

```json
{"cases": [{
  "id": "pr-1",
  "repo": "/abs/path/to/a/local/clone",
  "base_sha": "<sha>",
  "head_sha": "<sha>",
  "expected": [{
    "id": "fmt", "kind": "helper", "outside_diff": true,
    "new_file": "app/report.py", "new_symbol": "format_date", "new_lines": [6, 7],
    "existing_file": "lib/dates.py", "existing_symbol": "format_day", "existing_lines": [4, 5],
    "note": "free text"
  }]
}]}
```

- A case is one past pull request: `head_sha` is the PR head before the review that found the
  duplicates. `id` is unique and matches `[A-Za-z0-9._-]+`. Two cases may be the same pull
  request at two commits; they are scored as separate cases.
- `base_sha` is optional. Without it the case is valid but skipped and listed under
  `cases_skipped` (whole-repository mode is not implemented). With it, it must be an ancestor
  of `head_sha`.
- `expected[].id` is unique within the case. `new_file` and `existing_file` are required,
  relative posix paths that exist in the head tree (a typo fails loudly rather than reading as
  "missed" forever). `kind` is one of `helper`, `constant`, `type`, `schema`, `test-helper`,
  `rule`. The existing side needs `existing_symbol` or `existing_lines`; a `rule` has no symbol
  to match on, so it always needs `existing_lines`. Lines are `[start, end]`, 1-based, inclusive.
- `outside_diff` (true, false, or absent/null) says whether the original lies outside the PR
  diff. The harness copies it and `kind` into `results.json` and splits the summary by it.
- A `null` symbol or lines value means the same as a missing key, in cases and in findings.
- Other keys (`pr`, `review_at`, `source`, ...) are allowed and ignored.

## Checkout

`git archive <head_sha>` is extracted into a fresh temp directory and the stage runs there. No
worktree is used. A worktree shares the clone's object database and refs, so an arm with git
access could run `git log --all` and read the later fix commit. The archive has no `.git`. The
clone's working tree, index, HEAD, refs and stash are never touched, and every git call on it is
read-only (`--no-optional-locks`). The directory is removed after each run, on success, on a
failing or timed-out stage, and on SIGTERM.

The history an arm needs comes from the harness on stdin: the PR diff
(`git diff base...head`) and the changed files. An arm with `"needs_base": true` also gets the
base tree in `base_dir`.

Limits: no submodules; LFS files stay pointers; tar members that would leave the tree (links)
are skipped. `export-ignore` paths are missing from the archive: when an expected path is, the
run is an error (naming the path) rather than a silent miss.

## Arms file and stage protocol

```json
{"arms": [{"name": "reviewer-haiku", "needs_base": false,
  "stages": [{"command": ["{py}", "{harness}/reviewer_stage.py",
                          "--prompt", "/abs/prompt.md", "--model", "haiku", "--effort", "low"],
              "timeout": 1800}]}]}
```

- `command` is an argv list, no shell. In each token `{harness}` (this folder), `{py}` (the
  launcher) and `{arms_dir}` (the arms file's folder) are replaced. `timeout` is seconds,
  default 1800; on timeout the stage's whole process group is killed.
- The stage runs with the head checkout as its working directory and gets this on stdin:

  ```json
  {"case": {"id": "...", "base_sha": "...", "head_sha": "...", "checkout": "/tmp/dup-eval-x/head",
            "base_dir": "(only when needs_base)", "diff": "...",
            "changed_files": [{"status": "A", "path": "a.py"},
                              {"status": "R100", "path": "new.py", "old_path": "old.py"}]},
   "previous_findings": null}
  ```

  `previous_findings` is the previous stage's findings (null for the first). The stage never
  sees `expected` or the clone's path.
- It prints `{"findings": [...], "metrics": {"name": number}}` on stdout. `metrics` is optional.
- A run is an **error**, never zero findings, when the stage exits non-zero, times out, prints
  something that is not JSON, has the wrong shape, returns an invalid finding, or returns
  `metrics` that are not string to finite number. Later stages of that run are skipped. The
  score is that of the last stage's findings.
- Raw files per stage: `<out>/raw/<arm>/<case>/run-<k>/stage-<j>.stdout`, `.stderr` and
  `.meta.json` (argv, exit code, wall seconds, error, metrics).

## Finding

```json
{"new_file": "app/report.py", "new_symbol": "format_date", "new_lines": [6, 7],
 "existing_file": "lib/dates.py", "existing_symbol": "format_day", "existing_lines": [4, 5],
 "reason": "why these are the same thing"}
```

Required: `new_file`, `existing_file`, `reason`. Unknown fields are an error. Paths are
normalised before anything else: an absolute path under the checkout becomes relative to it,
`./` and `a/../b` are collapsed, an absolute path outside the checkout or one escaping the root
is an error. Paths are case-sensitive.

## Scoring

Deterministic, no model. A finding **matches** an expected duplicate when all hold:

1. the same `new_file`;
2. the same `existing_file`;
3. on the existing side: if both name `existing_symbol`, the symbols decide (equal, or one is the
   other's qualified suffix on a `.` or `::` boundary, so `utils.formatDate` matches
   `formatDate`) and lines are ignored; otherwise both must have `existing_lines` and they must
   overlap.

Missing evidence is no match (fail closed). Edge cases:

| Case | Result |
|---|---|
| symbol on the finding, only lines on the expected, finding has no lines | no match |
| same symbol, different `existing_file` (a re-export) | no match |
| the two sides swapped | no match |
| symbols equal, lines differ | match |
| symbols differ, lines overlap | no match |
| `rule`, lines only on both sides | overlap decides |

Findings are assigned to expected duplicates by maximum bipartite matching (augmenting paths,
input order), so two expected duplicates in one file pair are both caught when one finding
overlaps both and another only the first. One finding catches at most one duplicate and each
duplicate is caught at most once. Per finding: `caught`, `redundant` (matches a duplicate that
another finding took), `adjudicated` (see Labels), or `unmatched`.

The **finding key** is the first 12 hex characters of the sha256 of `new_file`, `new_symbol`,
`existing_file`, `existing_symbol` (missing is empty) after path normalisation. Lines and
`reason` are left out because they drift between runs. When two findings of one run share a key,
`results.json` keeps both under it.

## Labels

`--labels F`: `{"<arm>/<case>/<finding key>": "real" | "false" | "expected:<expected id>"}`.

`unmatched` is not "false": it may be a real duplicate nobody logged. `real` and `false` sort
unmatched findings in the summary; no label means unlabelled. `expected:<id>` records that the
finding does catch that expected duplicate even though the rule missed it (a re-export, swapped
sides, a symbol with no lines). It catches that duplicate if the run has not caught it already,
and any further finding with the same label is redundant. A deterministic catch is never
replaced. Deterministic and adjudicated catches are separate numbers everywhere. An unknown id
for the case is an error; an unknown arm or case is ignored with a warning.

## Results

- `results.json`: `runs_per_case`, `complete`, `cases_skipped`, and per arm and case the runs (`status`,
  `error`, wall seconds, per-stage `metrics`, `caught_deterministic`, `caught_adjudicated`,
  `missed`, `redundant`, `unmatched` with its label) and, per expected id, `caught_deterministic`,
  `caught_adjudicated`, `ok_runs`, `errors`, `kind`, `outside_diff`. Per arm, `totals` including
  the summed `metrics` and `by_outside_diff`.
- Errored runs are excluded from caught, expected and missed, so a crashing arm never looks like
  one that misses. They count in the errors column, and their wall time and metrics still count
  in the totals, because that was spent.
- `summary.md` (also printed): one row per arm, with caught over expected, adjudicated catches,
  unmatched real, false and unlabelled, errors, wall time and one column per metric. A second
  table splits caught over expected by `outside_diff` (true, false, absent). With `--runs N > 1`
  a third table gives, per expected duplicate, `det k1 + adj k2 / ok runs` for each arm.

## Reviewer stage

```text
reviewer_stage.py --prompt FILE --model M --effort E [--add-dir DIR]... [--claude PATH]
```

The prompt file is the caller's. It must contain `{diff}`; it may use `{changed_files}`
(`STATUS path` per line), `{base_sha}`, `{head_sha}` and `{checkout}`. They are replaced in one
pass, so other braces in the prompt and braces inside the diff are left alone. The stage appends
only the output contract: end with one fenced `json` block holding `{"findings": [...]}`, paths
relative to the repo root, `new_lines` and `existing_lines` on every finding. The last such block
of the answer is the result; no block is an error, `{"findings": []}` is a valid zero.

It runs `claude -p` with the prompt on stdin, in the checkout, with:

```text
--restricted --tools Read,Grep,Glob --allowedTools Read,Grep,Glob
--permission-mode dontAsk --permission-prompts none --strict-mcp-config
--no-session-persistence --output-format json
```

- `--tools` leaves only Read, Grep and Glob; there is no Bash, Edit or Write.
- `--restricted` removes command-running tools and WebFetch, loads no user, project or local
  settings file (so the checkout's own `.claude/settings.json` hooks and rules never run) and
  confines file tools to the working directories.
- `dontAsk` with `--permission-prompts none` denies anything that would prompt.
- `--strict-mcp-config` without `--mcp-config` means no MCP servers.
- Not `--bare`: it needs `ANTHROPIC_API_KEY`; this uses the subscription login.

`--add-dir` (repeatable) is passed through, because `--restricted` confines the file tools to the
working directories and a prompt may point at reference files outside the checkout. The base tree
of a `needs_base` arm is added too.

Metrics come from the `claude -p` JSON: `total_cost_usd`, `num_turns`, `duration_ms`,
`duration_api_ms`, and from `usage` the `input_tokens`, `output_tokens`,
`cache_creation_input_tokens` and `cache_read_input_tokens`.

Known difference between machines: `--restricted` skips settings files, not memory. The user's
`~/.claude/CLAUDE.md` still loads, so arms run on different machines can differ. The checkout's
own `CLAUDE.md` loads too, which is realistic for a review.

## jscpd stage

```text
jscpd_stage.py [--min-tokens N] [--min-lines N] [--ignore GLOB]... [--no-default-ignores]
               [--jscpd CMD...]
```

Runs [jscpd](https://github.com/kucherenko/jscpd), a token-based clone detector, over the head
checkout and keeps the clone pairs that concern the pull request. It needs no model and no
network once jscpd is cached. Tests: `tests/test_dup_eval_jscpd.py`.

**Invocation and requirements.** The default command is `npx --yes jscpd@5.4.3` (`JSCPD_VERSION`
in the script is the one place to bump). It needs Node 18 or newer, and npm network access the
first time (then the npm cache). `--jscpd CMD...` replaces the command; it takes the rest of the
line, so it goes last: `--jscpd npx --yes jscpd@5.4.3`. jscpd runs from a temporary directory,
not the checkout, with `--config` pointing at an empty file, so the case repository's own
`.jscpd.json`, `package.json` or `.npmrc` cannot change the arm. It gets `--no-gitignore`
because the checkout is a `git archive` (tracked files only) and `--reporters json`.

The scan target is a symlink to the checkout inside that temp directory, passed as the relative
path `src`. jscpd matches `--ignore` globs against the whole path of a file, ancestors included,
when the target is absolute: a checkout under any directory named `build`, `out` or `dist` (for
example `TMPDIR=/x/build/tmp`) would be ignored whole, and the stage would fail with "scanned no
file". With a relative target jscpd names files relative to the scan root and the globs only see
the path below it (checked with jscpd 5.4.3, both ways). The temp directory (`jscpd-stage-*`) is
removed when the stage ends; if the harness kills the stage with SIGKILL (a timeout, or after
SIGTERM or SIGHUP of the harness) it stays behind, with only the empty config file in it.

**Errors, never zero findings.** Exit 1 with the reason on stderr when: the command cannot be
started (Node or the package missing, no network on a cold cache), jscpd exits non-zero, writes
no report or one that is not the expected JSON, names a file outside the checkout, scanned no
file (`statistics.total.sources` is 0: every file is ignored, or too small for the thresholds, or
has no supported format; the message names the thresholds used), or the case diff does not parse
or disagrees with `changed_files`. Exit 2 for a bad argument: `--min-tokens`
below 1 (see below) or an `--ignore` glob with a comma (jscpd splits that option on commas).

**Thresholds.** `--min-tokens` and `--min-lines` are passed to jscpd as given; left out, jscpd's
own defaults apply (50 tokens, 5 lines). Checked on the demo repository with jscpd 5.4.3:

- `--min-tokens 0` is accepted by jscpd but then it reports no clone at all, exit 0. That would
  read as an arm that found nothing, so the stage refuses it (exit 2); the smallest value is 1.
  `--min-lines 0` works: it reports clones of one line, and is passed through.
- `--min-lines N` keeps clones of **more than** N lines: a 2-line helper needs `--min-lines 1`,
  a 1-line one `--min-lines 0`. `--min-tokens N` keeps clones of at least N tokens.
- Very small values are unreliable. At `--min-tokens 1` jscpd reports 3-token clones as noise and
  missed a real 10-token pair. At 2 it still pairs the `slugify_title` lines with another helper
  and so misses `slug`. On the demo repository with `--min-lines 1`: 3 finds `fmt`, `slug`,
  `tz-rule` and `clamp` (plus 3-token noise); 10 finds `fmt`, `tz-rule` and `clamp`; the defaults
  (50, 5) find nothing. The one-token constant pair (`tz-const`) is found at no value.
- `statistics.total.sources`, which is the `files_scanned` metric, is not the number of files on
  disk: it falls as either threshold rises. Demo repository: 5 files at `--min-tokens 1` with
  `--min-lines` 0 to 2 and 3 files with `--min-lines` 3 to 5; with `--min-lines 0` it is 5 up to
  `--min-tokens` 15 and 1 at 30. When it reaches 0 the stage exits 1, so a high-threshold arm on
  a small repository can fail this way although jscpd read every file.

**Default ignores** (`DEFAULT_IGNORES`): `node_modules`, `vendor`, `dist`, `build`, `out`,
`target`, `coverage`, `.venv`, `venv` and `__pycache__` folders, and `*.min.js`, `*.min.css`,
`*.map`, `*.lock`, `package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `poetry.lock`, `uv.lock`,
`composer.lock`, `Cargo.lock`, `go.sum`. `--ignore GLOB` (repeatable) adds to them;
`--no-default-ignores` drops the defaults. Globs are matched against the path from the checkout
root (see the scan root above), so `lib/**` and `**/lib/**` both work.

**Clone groups.** jscpd 5.4.3 does not list every pair of a clone group: three identical blocks
come as two pairs, each later copy against the first path in sort order. Taken as listed, the
same code added as `aaa.py` would be paired with both existing copies and as `zzz.py` with only
one, so recall would depend on file names. The stage therefore joins the listed pairs into groups
(two pairs share a group when a side of one overlaps a side of the other: same file, at least one
line in common, transitively) and takes every pair of sides of a group, listed or not, through
the filter below. A pair jscpd did not list is *derived*: its tokens and lines come from the first
listed pair of the group that has one of its sides, and its `reason` adds `derived from a clone
group of N`. Because overlap is what joins sides, two different ranges of one file that overlap
(1 to 5 and 3 to 8) are one group and can give two findings against that file. A group of more
than 50 sides (`MAX_GROUP_SIDES`; the pairs grow with the square of the sides) is not expanded:
jscpd's own pairs are kept for it and `groups_not_expanded` counts it.

The expansion costs precision where thresholds are tiny: tiny clones overlap a lot, so they merge
into big groups. On the demo repository at `--min-tokens 3 --min-lines 1` it turns 8 listed pairs
into 25 kept ones (21 derived, 17 unmatched findings instead of 4) with the same 4 of 5 caught; at
`--min-tokens 10` nothing is derived. Count unmatched findings with that in mind, and with
`pairs_derived` next to them.

**Which pairs become findings.** The stage reads the added line ranges per file from the case's
unified diff (`+` lines; a renamed file counts under its new path; deleted and binary files add
nothing). The parser does not depend on the `a/` `b/` prefix git printed, and it fails closed:
a diff block for a file `changed_files` does not list is an error, and so is a changed file with
status A, C, M or R that the diff does not contain (D and T files are not checked). A clone
side is *new* when its line range overlaps an added line.

- one side new: one finding, that side as `new_file` / `new_lines`, the other as `existing_*`;
- no side new, or both sides the same lines of one file: dropped;
- **both sides new** (the pull request wrote the same thing twice): two findings, one per
  orientation, each with a `reason` ending in `(both sides new, mirrored)`. The harness matches
  on an equal `new_file`, and which copy a cases file calls new is arbitrary, so one orientation
  would be a coin flip. The price: the orientation that matches nothing is counted as an
  unmatched finding. `mirrored_findings` counts these pairs, which is also the number of extra
  findings (one per pair): subtract it from the unmatched count.

`new_lines` and `existing_lines` are jscpd's full clone ranges, not clipped to the added lines.
There are no symbols, so scoring on the existing side is by overlapping lines. `reason` reads
`jscpd clone: T tokens, L lines (format F)`, plus the derived and mirrored notes above.

**Metrics.** `detector_seconds` (wall time of the jscpd process; on a cold npm cache the first
case includes the `npx` download), `clone_pairs_total` (pairs jscpd listed), `pairs_derived`
(pairs added by the group expansion, before the filter), `groups_not_expanded`,
`clone_pairs_kept` (listed and derived pairs that gave findings; pairs, not findings),
`mirrored_findings` (see above), `files_scanned`.

**Arms-file entry**, one arm per threshold pair for a sweep:

```json
{"arms": [{"name": "jscpd-10-1", "needs_base": false,
  "stages": [{"command": ["{py}", "{harness}/jscpd_stage.py", "--min-tokens", "10", "--min-lines", "1"],
              "timeout": 600}]}]}
```

Things the stage does not do: it reads no symbols from the clones, so an expected duplicate that
names only symbols (no `existing_lines`, like `tz-const` in the demo) can never be matched by it,
so give the cases that this arm should be scored on lines on both sides; and it scans only the
head tree, so a duplicate whose original sits in a path the ignores cover is missed by design.

## Ollama stages

Two stages that use only a local Ollama server (default `http://localhost:11434`): with the
default `--host` nothing leaves the machine (`--host` sends the code wherever it points).
Standard library only. They never pull a model: a model that is not
there is an error exit whose message names the `ollama pull` command to run. An unreachable
server, an HTTP error or a malformed answer is an error exit too, never zero findings.

```text
ollama_embed_stage.py --model NAME --cache DIR [--top-k 3] [--min-similarity 0.80]
                      [--prefix TEXT] [--max-chunks N] [--host URL] [--ignore GLOB]...
                      [--allow-temp-cache]
ollama_judge_stage.py --model NAME [--api decision|chat] [--host URL] [--prompt FILE]
                      [--context-lines 0] [--min-same-probability X] [--max-code-lines N]
```

`--top-k` and `--min-similarity` are defaults to tune per model: cosine values are not
comparable between embedding models. A cold cache on a big repository can need a stage
`timeout` above the default 1800.

`--prefix TEXT` puts a task instruction in front of every chunk before it is embedded. Some
embedding models are trained with one (see the model's card), and Ollama's template for them
is the bare prompt, so the caller has to add it. The trailing space is part of the prefix:

```text
--prefix "task: sentence similarity | query: "    # embeddinggemma
--prefix "search_document: "                      # nomic-embed-text
```

Both sides of a
pair get the same prefix. It is part of the cache key, so runs with different prefixes share
a cache directory without mixing vectors.

### Endpoints

Checked against Ollama 0.40.21 and its API docs. "Verified" means a real call to the local
server; "docs only" means no model that could answer was installed.

| Endpoint | Use | Status |
|---|---|---|
| `POST /api/show` `{model}` | `capabilities` list (the judge's preflight) | verified |
| `POST /api/embed` `{model, input: [str], truncate}` | `{embeddings: [[float]], prompt_eval_count, ...}`; the count is one total per request | docs only |
| `POST /v1/systemone` `{model, state, questions}` | the "decision" capability: `{answers: {q: {choice, probabilities}}, usage: {input_tokens, output_tokens}}` | verified |
| `POST /api/chat` `{model, messages, stream: false, format, options}` | the answer is a JSON string in `message.content`; `prompt_eval_count`, `eval_count` | docs only |

Errors: a model that is not pulled is a 404 `{"error": "model 'X' not found"}` on every
endpoint; a prompt over the model's context on `/v1/systemone` is a 400 (decision models
here have 2048 tokens and never truncate) and a request body over 64 KiB (text and schema) is
a 413; a model without the capability is a 400 on the other endpoints. The tests' fake server reproduces these shapes.

### Embed stage

It walks the checkout (every regular file, except `node_modules`, `dist`, `build`, `.next`,
`coverage`, `vendor`, `*.min.js`, `*.map`, lock files, binary files, files over 256 KB, files
that are not UTF-8, and the `--ignore` globs, matched with `fnmatch` on the relative posix
path), splits it into chunks, embeds them, and for every chunk that overlaps a line the PR
added or changed, emits a finding for each of its `--top-k` nearest neighbours at or above
`--min-similarity`: new side from the new chunk, existing side from the neighbour, the
cosine in `reason` (`cosine 0.934 (model M)`). Ties go to file and line order, so the output
is deterministic. A chunk is never its own neighbour; a chunk of a renamed file never matches
the same lines, with the same content, of its old path (it only matters when the old path is
still in the checkout). Identical code in another file stays a
candidate.

**Chunks.** Plain-text chunker, no parser; lines are 1-based and inclusive.

| Source | Chunk |
|---|---|
| TS/JS: `function`, `const`, `let`, `var`, `class`, `interface`, `type`, `enum` at the top level | one chunk, symbol = the name. A statement ends where its brackets close and a line ends it (`;`, or a line the next one does not continue); strings, comments, regex and template literals are skipped when counting brackets |
| a class | `Class` (header plus the fields before the first method), `Class.method` per method, `Class.field` per field after the first method; with no method, the whole class as `Class` |
| Python: `def`, `async def`, `class`, top-level `NAME =` | one chunk (decorators included), methods as `Class.method`; a function nested in a function is part of it |
| imports | no chunk (they would all look alike) |
| anything else, and any stretch of 3 or more non-blank lines that no definition covers in a source file | fixed 40-line windows, no symbol |

The chunker reads lines, so regular expressions or JSX with unbalanced quotes and brackets can
shift a boundary; the failure is a worse chunk, not a wrong file or path.

**Cache.** `--cache` is required: a directory of yours, never inside the checkout (the harness
deletes it) and, without `--allow-temp-cache`, never under a temp directory. Entries are keyed
by `sha256(model + text sent)`, so a second case on the same repository embeds only what
changed, and the model name never appears in a path. The cache is a derived copy: an entry
that does not parse, whose model or key differs, or whose vector has the wrong length or a
value that is not finite, is recomputed and overwritten with a warning. Writes are atomic.

**`truncate`.** Every request sends `"truncate": true` explicitly. A chunk longer than the
model's context is embedded from its start (signature and first lines), instead of one long
chunk making the server refuse the whole batch. The response gives one `prompt_eval_count` per
request, not per input, so truncated chunks cannot be told apart and there is no metric for
them.

**Both sides new.** When the neighbour is itself a new chunk, both orientations are emitted
(each once) and every such `reason` ends with `(both sides new, mirrored)`, the same convention
as the jscpd stage, so the arms are counted alike. `mirrored_findings` counts the findings
that exist only because of the mirroring.

**What was added.** The new chunks come from the diff on stdin. A file the walker embeds whose
diff block is `Binary files ... differ` (a `-diff` gitattribute makes a text file look like that)
is an error exit: the stage could not see what was added. Mode-only changes, empty new files,
deletions and files the walker skips give an honest zero.

Metrics: `chunks_total`, `chunks_embedded` (computed now), `chunks_cached`, `chunks_new`,
`pairs_emitted` (findings, mirrored ones included), `mirrored_findings`, `embed_seconds`,
`files_skipped` (files skipped one by one; files inside a skipped folder are not counted).

Limits on what it will take in: a file over 256 KB is skipped without being read, and a
checkout that gives more than `--max-chunks` chunks (default 50,000) is an error exit, since
the comparison holds one vector per chunk in memory. Narrow the checkout with `--ignore` or
raise the limit. The judge stage reports a side in a file over 256 KB as unreadable.

### Judge stage

It needs `previous_findings` (an earlier stage's candidates); without them it is an error exit.
For each finding it reads both sides from the checkout by file and line range (widened by
`--context-lines`, clipped to the file) and asks one question: do the two pieces of code
define the same thing or encode the same decision, so that one should reuse the other? It
emits the findings judged "same", unchanged except that the answer is appended to `reason`.

- **`--api decision`** (default) uses `/v1/systemone`, for a model with the `decision`
  capability: it picks `same` or `different` and returns both probabilities, appended as
  `; judge: same p(same)=0.912` to every emitted finding. There is no sampling, so there are no
  `options`. `--min-same-probability X` replaces the choice with `p(same) >= X`, so a threshold
  can be studied from the raw output.
- **`--api chat`** uses `/api/chat`, for a model with the `completion` capability, with a JSON
  schema in `format` (`verdict`: `same`/`different`, `reason`), `temperature 0` and `seed 42`.
  The reason is appended as `; judge: same: <reason>`. The stage appends one answer-format
  line to the filled prompt (also to a custom `--prompt`), so the prompt is not sent exactly as
  written; the retry adds a further turn.
- **Preflight.** Before any pair, `/api/show` must list the capability the chosen `--api` needs;
  otherwise it is an error exit naming it (a model without it would answer every call with a
  400).
- **`--prompt FILE`** replaces the default prompt. It must contain `{new_code}` and
  `{existing_code}`; it may use `{question}`, `{new_file}`, `{new_symbol}`, `{new_lines}`,
  `{existing_file}`, `{existing_symbol}`, `{existing_lines}`. Filled in one pass, like the
  reviewer's prompt: other braces, and braces in the code, stay as they are.
- **`--max-code-lines N`** (off by default) keeps the first N lines of each side and adds
  `... (K more lines cut)`; a pair that was cut is counted in `pairs_cut`.

What is not dropped: a finding the model answered badly (not the shape asked for) is retried
once (the chat retry adds a turn and uses `seed 43`), then **kept** with `; judge: unjudged`,
so the filter never hides a candidate it could not judge. A 400 or 413 on one pair (the
prompt is over the model's context or the request over 64 KiB; decided by the status, never by
the text) is kept with `; judge: too long`. A finding that cannot be read (missing file, not UTF-8, path outside the checkout, no
`*_lines`, a start past the end of the file, a file over 256 KB) is dropped and counted, unless none of the
previous findings can be read: that is an error exit naming the count and the first reason.
A 404, a 5xx, an
unreachable server or a body that is not JSON is an error exit. And when a run has 3 or more
readable pairs and every one of them ended `too long` or `unjudged`, the stage exits with an
error: a filter that judged nothing is not a result.

Metrics: `pairs_in`, `pairs_kept`, `pairs_dropped` (judged different), `unreadable`,
`unjudged_kept`, `too_long`, `pairs_cut`, `model_seconds`, and the token counts the API returns,
summed: `input_tokens`, `output_tokens` (decision) or `prompt_eval_count`, `eval_count` (chat).

### Arms

Arm names match `[A-Za-z0-9._-]+`. Paths in the commands are the caller's; `--cache` is the
vector cache.

```json
{"arms": [
  {"name": "embeddings-only", "needs_base": false,
   "stages": [{"command": ["{py}", "{harness}/ollama_embed_stage.py",
                           "--model", "EMBED_MODEL", "--cache", "/abs/cache"],
               "timeout": 3600}]},
  {"name": "embeddings-then-judge", "needs_base": false,
   "stages": [{"command": ["{py}", "{harness}/ollama_embed_stage.py",
                           "--model", "EMBED_MODEL", "--cache", "/abs/cache"],
               "timeout": 3600},
              {"command": ["{py}", "{harness}/ollama_judge_stage.py",
                           "--model", "JUDGE_MODEL", "--api", "decision"],
               "timeout": 1800}]}
]}
```

Both arms share the cache, so the second one embeds nothing the first did not.

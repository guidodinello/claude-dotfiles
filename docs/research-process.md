# How research-backed guidance is made

Some skills here were researched first and written second: find the best sources, check them,
curate, and only then write the short guidance. This page is that process.

Each step is marked **observed** (already done here, with where) or **added** (new on this page).
What was observed comes from:

- [`test-philosophy.md`](../.claude/skills/write-tests/references/test-philosophy.md), behind
  `/write-tests` and `/test-health` (PRs #52 and #92)
- [`metacognition-philosophy.md`](../.claude/skills/metacognition/references/metacognition-philosophy.md),
  behind `/metacognition` (PR #132)
- the three `meta-skill-*-audit-improver` skills, which refresh the audit references

[`type-philosophy.md`](../.claude/skills/type-health/references/type-philosophy.md) is not a model
for this. It has a lineage table, but no provenance line, tags, source URLs or disagreements.

## When research is worth it (added)

Research it when most of these hold:

- the guidance loads often, so a wrong line is paid for many times
- you can't judge the answer yourself (a new language or field)
- the facts move: versions, APIs, regulations
- the sources are known to disagree

Skip it for a local convention, a one-off, or anything a linter already enforces (configure the
linter instead).

## Choosing sources

Write the list before reading: each URL and what to take from it (observed: the improvers' tables).

In order of authority (added):

1. The spec or official docs, for the exact version in use.
2. The changelog and source code, which settle it when the docs lag.
3. Peer-reviewed papers and maintainers' books.
4. Guides from large organisations.
5. Practitioner posts.

A search snippet is a lead, not evidence (observed: both references tag it apart, as `[S]`). One
run of the HIPAA improver shows why it matters: every direct fetch returned 403, so its content came
from search snippets
([update log](../.claude/skills/hipaa-audit/references/update-log.md)).

How many are enough (added): one primary source for what a tool does, two independent ones for a
judgment call. Stop when a new source changes no rule.

## Two passes

1. **Notes** (observed: `test-philosophy.md` was built from research notes). One claim at a time,
   with its URL.
2. **Check** (observed: #92, #132). Fetch each source's raw text with `curl` and string-match every
   quote and number against it. Downgrade what fails. A tool that summarises pages paraphrases them,
   so its output doesn't pass.
   - A number keeps its denominator and its source (observed: `test-philosophy.md`, "Corrections the
     notes require": Google's test-mix ratio turned out to be three ratios from three places).
   - Code examples are compiled or run (added).

## Tags

Tags are assigned in the check pass, one meaning each:

| Tag | Meaning |
|---|---|
| `[V]` | Matched against the raw text of the primary source. Quoted wording is verbatim. |
| `[V~]` | Read, but not matched against the primary's raw text: a secondary page, a summarising fetch, or not reached by the check pass. Check again before quoting. |
| `[B]` | Book with no free full text. Paraphrase, never quote. |
| `[S]` | Search snippet or someone else's summary. Paraphrase, never quote. |

The two references differ. `test-philosophy.md` set tags per research note, so the same book can
carry two tags. `metacognition-philosophy.md` sets `[V]` by what the second pass checked. This page
takes the second meaning, because a tag should say what was checked about this claim, not which note
it came from. Existing files keep their own legends.

## What goes where

- **Short guidance** (the rule or `SKILL.md`): what to do, one line of why, an example only where it
  helps. No history and no source list (added).
- **Reference file**: provenance line, sources, tags and disagreements (observed: both references),
  plus strength and known gaps (observed: `metacognition-philosophy.md`).

A skill's reference goes in its `references/` folder (observed). A rule's goes in
`docs/research/<topic>.md` (added), never under `.claude/rules/`: a rules file without `paths:`
[loads at launch](https://code.claude.com/docs/en/memory) in every project, and subfolders are read
too.

## Disagreements and thin evidence

- State both sides, what each costs, and which one you pick (observed: `test-philosophy.md`, "Four
  disagreements that are real").
- Say what you looked for and did not find (observed: both references).
- Keep a "Known gaps" list (observed: `metacognition-philosophy.md`).
- A documented tool fact needs a primary source, a version and a tag, and no strength (added).
- A judgment also gets a strength (observed: `metacognition-philosophy.md`): **Strong** (direct
  evidence in the target setting, consistent), **Mixed** (evidence both ways, or from a neighbouring
  setting), **Weak** (expert opinion, no measurement), **Analogy** (solid in another field).

Official docs contradict each other too, so check the changelog. Found on 2026-12-31:

- PyO3 0.30.1's free-threading page says free-threaded Python has no equivalent of the limited API
  yet. Its building page and the 0.29.0 changelog document one, `abi3t`, for Python 3.15 and later.
- Clippy's CI pages say `-Dwarnings`. Its usage page recommends `CARGO_BUILD_WARNINGS=deny` since
  Cargo 1.97.
- The Rust Style Guide still calls the 2024 style edition nightly-only.

## Try it

Before merging, run the guidance on one real case and say what it changed (observed: #132's trial
runs). If it changes nothing, it is too vague (added).

## Date it and look again

- A provenance line with the date (observed: both references) and the versions covered (added).
- On a refresh, log which sources loaded and which failed, write old → new for every changed value,
  and mark `[unverified]` what you could not confirm (observed: the improvers).
- Look again when there is a new major version or edition, a source moves, or a rule proves wrong.
  Otherwise once a year for tool facts (added).

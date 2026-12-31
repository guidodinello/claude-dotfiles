# How research-backed guidance is made

Some skills and rules here are researched first and written second. These are the steps, in order.

## When research is worth it

Research it when most of these hold: the guidance loads often, so a wrong line is paid for many
times; you can't judge the answer yourself; the facts move (versions, APIs, regulations); the
sources are known to disagree. Skip it for a local convention, a one-off, or what a linter enforces.

## 1. State the purpose

One or two lines: who reads the guidance, when it loads, and what they will be doing. No list of
questions yet.

## 2. Run a baseline

Do one real task without the guidance, in a fresh session, and keep the task, its input and the
result. Don't judge it yet: a beginner can't see what is wrong before reading.

## 3. Survey the field

Wide and shallow: tables of contents of the main sources, what linters check, what experts warn
about, what changed lately. Note the topics that several sources stress, above all the ones you
didn't expect.

## 4. Write the questions

They come from the survey and stay open. Nothing is dropped for not matching one before step 7.

## 5. Read the sources in depth

Write the list before reading: each URL and what to take from it. In order of authority: the spec or
official docs for the exact version in use; the changelog and source code, which settle it when the
docs lag; peer-reviewed papers and maintainers' books; guides from large organisations; practitioner
posts. A search snippet is a lead, not evidence. You need one primary source for what a tool does,
and two independent ones for a judgment call, or say so under Known gaps. Stop when a new source
changes no rule.

## 6. Take notes, then have them checked

Note one claim at a time, with its URL. The check is done by someone who didn't write the notes: a
fresh session or agent that gets the claims and the URLs, not your reasoning. It fetches each
source's raw text with `curl`, string-matches quotes and numbers, asks whether the source says as
much as the claim, and downgrades what fails. A summarising tool's output doesn't pass.

- A number keeps its denominator and its source.
- Code examples are compiled or run.
- Each claim gets one tag: the first row below that applies.

| Ask, in this order | Tag | What you may write |
|---|---|---|
| Does it match the raw text of the primary source? | `[V]` | Quote it verbatim. |
| Was the primary read, but not matched? | `[V~]` | Check again before quoting. |
| Is it from a book with no free full text? | `[B]` | Paraphrase only. |
| Is it from anything else: a snippet, a summary, a secondary page? | `[S]` | Paraphrase only. |

A claim that fails its check is corrected to what the source says, moved to the tag that now fits,
or removed. A judgment no source states gets no tag: write "reasoned", why, and a strength.

## 7. Curate

This is the point of the process. First judge the baseline against what you read. Then a rule
stays only if all three hold:

- it changes what the reader does (the baseline shows what already comes out right)
- a tool can't enforce it
- it isn't already written somewhere the reader loads

When two rules compete for space, keep the one whose mistake costs more.

## 8. Split guidance from reference

- **Short guidance** (the rule or `SKILL.md`): what to do, one line of why, an example only where it
  helps. No history and no source list.
- **Reference file**: the purpose, the questions (and which ones came up on the way), a provenance
  line, sources, tags, strength, disagreements and known gaps.

A skill's reference goes in its `references/` folder. A rule's goes in `docs/research/<topic>.md`,
never under `.claude/rules/`: a rules file without `paths:` [loads at
launch](https://code.claude.com/docs/en/memory) in every project, and subfolders are read too.

**Disagreements and thin evidence** go in the reference:

- State both sides, what each costs, and which one you pick.
- Say what you looked for and did not find, under "Known gaps".
- A documented tool fact needs a primary source, a version and a tag, and no strength.
- A judgment also gets a strength: **Strong** (direct evidence in the target setting, consistent),
  **Mixed** (evidence both ways, or from a neighbouring setting), **Weak** (expert opinion, no
  measurement), **Analogy** (solid in another field).

Official docs contradict each other too, so check the changelog. In PyO3 0.30.1, the [free-threading
page](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/free-threading.md) says free-threaded
Python has no equivalent of the limited API yet. The [building
page](https://github.com/PyO3/pyo3/blob/v0.30.1/guide/src/building-and-distribution.md) and the
[0.29.0 changelog](https://github.com/PyO3/pyo3/blob/v0.30.1/CHANGELOG.md) document one, `abi3t`,
for Python 3.15 and later. The changelog settles it: `abi3t` exists.

## 9. Try it

Repeat the baseline task with the guidance. If nothing changes, it is too vague or was not needed.

## 10. Date it and look again

- A provenance line with the date and the versions covered.
- On a refresh, log which sources loaded and which failed, write old → new for every changed value,
  and retag what you could not confirm.
- Look again when there is a new major version or edition, a source moves, or a rule proves wrong.
  Otherwise once a year for tool facts.

## Where this comes from

Parts of this were done before, none of them everywhere. The tags and disagreement sections come from
the references behind [`/write-tests`](../.claude/skills/write-tests/references/test-philosophy.md)
and [`/metacognition`](../.claude/skills/metacognition/references/metacognition-philosophy.md), the
strength scale from the second, and the refresh log from the `meta-skill-*-audit-improver` skills.
Only one heuristic had its quotes checked in PR 92 (T40), the second pass of PR 132 left some details
out, only the db-scalability improver logs old → new for every change and marks what it could not
confirm, and two of the four disagreements in `test-philosophy.md` pick no side. The rest is new
here. Existing files keep their own tags.

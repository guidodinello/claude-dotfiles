# How research-backed guidance is made

Some skills and rules here are researched first and written second. These are the steps, in order.

## When research is worth it

Research it when most of these hold: the guidance loads often, so a wrong line is paid for many
times; you can't judge the answer yourself; the facts move (versions, APIs, regulations); the sources
are known to disagree. Skip it for a local convention, a one-off, or anything a linter already enforces (configure the
linter instead).

## 1. State the purpose

One or two lines: who reads the guidance, when it loads, and what they will be doing. No list of
questions yet.

## 2. Run a baseline

Do one real task without the guidance, in a fresh session, and keep the task, its input and the
result. Don't judge it yet: a beginner can't see what is wrong before reading.

## 3. Survey the field

Wide and shallow, so the field says what matters: tables of contents of the main sources, what
linters check, what experts warn about, what changed lately. Note the topics that several sources
stress, above all the ones you didn't expect.

## 4. Write the questions

They come out of the survey and stay open: reading adds, changes and drops them. Nothing is dropped
for not matching one; dropping happens only in step 7.

## 5. Read the sources in depth

Write the list before reading: each URL and what to take from it. In order of authority:

1. The spec or official docs, for the exact version in use.
2. The changelog and source code, which settle it when the docs lag.
3. Peer-reviewed papers and maintainers' books.
4. Guides from large organisations.
5. Practitioner posts.

A search snippet is a lead, not evidence. You need one primary source for what a tool does, and two
independent ones for a judgment call. Stop when a new source changes no rule.

## 6. Take notes, then have them checked

Note one claim at a time, with its URL. The check is done by someone who didn't write the notes: a fresh session or agent that gets the
claims and the URLs, not your reasoning. It fetches each source's raw text with `curl`,
string-matches every quote and number, and downgrades what fails. A tool that summarises pages
paraphrases them, so its output doesn't pass.

- A number keeps its denominator and its source.
- Code examples are compiled or run.
- Each claim gets one tag:

| Tag | Meaning |
|---|---|
| `[V]` | Matched against the raw text of the primary source. Quoted wording is verbatim. |
| `[V~]` | Read, but not matched against the primary's raw text: a secondary page, a summarising fetch, or not reached by the check. Check again before quoting. |
| `[B]` | Book with no free full text. Paraphrase, never quote. |
| `[S]` | Search snippet or someone else's summary. Paraphrase, never quote. |

## 7. Curate

This is the point of the whole process. First judge the baseline against what you read. Then a rule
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
never under `.claude/rules/`: a rules file without `paths:`
[loads at launch](https://code.claude.com/docs/en/memory) in every project, and subfolders are read
too.

**Disagreements and thin evidence** go in the reference:

- State both sides, what each costs, and which one you pick.
- Say what you looked for and did not find, under "Known gaps".
- A documented tool fact needs a primary source, a version and a tag, and no strength.
- A judgment also gets a strength: **Strong** (direct evidence in the target setting, consistent),
  **Mixed** (evidence both ways, or from a neighbouring setting), **Weak** (expert opinion, no
  measurement), **Analogy** (solid in another field).

Official docs contradict each other too, so check the changelog. PyO3 0.30.1's free-threading page
says free-threaded Python has no equivalent of the limited API yet, while its building page and the
0.29.0 changelog document one, `abi3t`, for Python 3.15 and later.

## 9. Try it

Repeat the baseline task with the guidance. If nothing changes, it is too vague or was not needed.

## 10. Date it and look again

- A provenance line with the date and the versions covered.
- On a refresh, log which sources loaded and which failed, write old → new for every changed value,
  and mark `[unverified]` what you could not confirm.
- Look again when there is a new major version or edition, a source moves, or a rule proves wrong.
  Otherwise once a year for tool facts.

## Where this comes from

The tags, disagreements, strength scale and refresh log come from the references behind
[`/write-tests`](../.claude/skills/write-tests/references/test-philosophy.md) and
[`/metacognition`](../.claude/skills/metacognition/references/metacognition-philosophy.md), and from
the `meta-skill-*-audit-improver` skills. Where the two references define a tag differently, this
page uses what the check matched, not which note the claim came from. Existing files keep their own
legends.

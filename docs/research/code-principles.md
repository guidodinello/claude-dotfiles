# Sources for `code-principles.md`

The reference behind [`.claude/rules/code-principles.md`](../../.claude/rules/code-principles.md), made
with [How research-backed guidance is made](../research-process.md).

## Purpose

Read by coding agents together with a language rule, whenever they write or review a code file. It
holds, once, the design principles that the Python, JavaScript, PHP and shell rules each spelled out.

**Compiled and checked 2026-12-31.** Keeping the advice is the owner's decision. **No run has measured
the effect of this rule.** The nearest evidence comes from the trial for the `python.md` rewrite
([PR #216](https://github.com/guidodinello/claude-dotfiles/pull/216)): without any rule, one review
found all 18 planted problems, the single-source-of-truth ones among them. No run tested the other six
principles. The run with the rewritten rule, which leaves the principles out, also found 18. That was
one run each, one model (`claude-opus-5-6`), Python only.

## Questions

Started from: for each principle, what an agent can do, what shows it is broken and when not to apply
it; which sources say so; and which lines of the language rules are really about the language.

Came up on the way:

- The Pragmatic Programmer's DRY is single source of truth: where does the third-repeat limit apply?
- Which old lines contradict a language rule or a skill?
- May an error message carry the value that caused it?
- `push-guidelines.sh` creates no files and `select.sh` links one at a time: how does someone with a
  language rule learn about this one?

## Claims

Each row says only what its source says. A line or sign that goes further has its own row, marked
reasoned. All are judgments, so all have a strength, and none is better than Weak: it is expert opinion
without measurement.

Of the signs, three come from a source (renaming that needs a second edit, a shared function gaining
flags, a default returned for a missing value). Two are our reading of one (two unrelated requests,
jumping between files). The rest are ours.

### Build only what the task needs

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| the line | Solve the problem that is known now, not one that might come | [Google review guide](https://github.com/google/eng-practices/blob/master/review/reviewer/looking-for.md) | `[V]` | Weak |
| sign: every caller passes the default | A value nobody varies is a capability nobody uses | reasoned | none | Weak |
| sign: one implementation | An interface nobody swaps is a layer built for later; a test double or a published API is a use now | reasoned | none | Weak |
| not a reason to skip a refactor or tests | Yagni does not apply to effort that makes the software easier to modify, and self-testing code is one of the practices it needs | [Fowler, Yagni](https://martinfowler.com/bliki/Yagni.html) | `[V]` | Weak |
| not a reason to skip error handling | Handling a failure that can happen today is not a feature for later | reasoned | none | Weak |

### Give each fact one home

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| the line | Every piece of knowledge must have a single, unambiguous, authoritative representation within a system | [Pragmatic Programmer, "DRY"](https://media.pragprog.com/titles/tpp20/dry.pdf) | `[V]` | Weak |
| from the second copy on; sign | With the same thing in two places, changing one means remembering to change the other | [Pragmatic Programmer](https://media.pragprog.com/titles/tpp20/dry.pdf) | `[V]` | Weak |

### Extract look-alike code at the third real repeat

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| real repeat; leave alone chance matches | Code that is the same but stands for different knowledge is a coincidence, not a duplication | [Pragmatic Programmer](https://media.pragprog.com/titles/tpp20/dry.pdf) | `[V]` | Weak |
| third | Similar code is worth extracting at its third use, not its second; Fowler's *Refactoring* popularised this, crediting Don Roberts | [Wikipedia, rule of three](https://en.wikipedia.org/wiki/Rule_of_three_(computer_programming)) | `[S]` | Weak |
| sign and remedy | Passing parameters and adding conditional paths through shared code marks a wrong abstraction: inline it back into each caller | [Metz, The Wrong Abstraction](https://sandimetz.com/blog/2016/1/20/the-wrong-abstraction) | `[V]` | Weak |
| leave alone inputs in tests | Tests show the inputs that matter, DAMP over DRY | [`/write-tests`](../../.claude/skills/write-tests/SKILL.md), this repo's own | none | Weak |

### Take the simplest shape that works

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| the line | Code too complex to be understood quickly by its readers should be simpler | [Google review guide](https://github.com/google/eng-practices/blob/master/review/reviewer/looking-for.md) | `[V]` | Weak |
| function, class, hierarchy, framework | Each step adds indirection that a reader has to follow | reasoned | none | Weak |
| sign: no state, "manager", "helper" | A class that holds nothing and names no thing is functions with a wrapper | reasoned | none | Weak |

### One reason to change per unit

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| the line | A module should have one and only one reason to change | [Martin, SRP](https://blog.cleancoder.com/uncle-bob/2014/05/08/SingleReponsibilityPrinciple.html) | `[V]` | Weak |
| sign: two unrelated requests | Reasons to change are people: the changes requested of a module should originate from one person, or one tightly coupled group representing one narrowly defined business function | [Martin, SRP](https://blog.cleancoder.com/uncle-bob/2014/05/08/SingleReponsibilityPrinciple.html) | `[V]` | Weak |
| sign: edits land in the same function | Two unrelated requests meeting in one function is what two reasons to change look like | reasoned | none | Weak |
| sign: "and" | A name that needs "and" lists more than one job | reasoned | none | Weak |
| don't split an orchestrator | Calling steps in order changes when the order changes: that is its one reason | reasoned | none | Weak |

### Keep what changes together close

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| the line | Gather together the things that change for the same reasons | [Martin, SRP](https://blog.cleancoder.com/uncle-bob/2014/05/08/SingleReponsibilityPrinciple.html) | `[V]` | Weak |
| sign | A unit's behaviour should be as obvious as possible from that unit; the further away it is, the worse | [htmx, Locality of Behaviour](https://htmx.org/essays/locality-of-behaviour/) | `[V]` | Weak |
| sign: files with a line or two each | Jumping between near-empty files is what distance costs a reader | reasoned | none | Weak |
| next to its only user, not in `utils` | A shared file collects things that don't change together | reasoned | none | Weak |
| exception: read settings once, at startup | A missing setting then stops the program at once, not at first use | reasoned | none | Weak |

### Fail fast

| In the rule | Claim | Source | Tag | Strength |
|---|---|---|---|---|
| typed where it enters, then trusted | Ideally, parse input at the system boundary, before acting on it, into a type that keeps what was learned, so it need not be checked again | [King, Parse, don't validate](https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/) | `[V]` | Weak |
| or a validated value | Where the language can't keep the check in a type, the value the check returned is what to pass on: trust goes no further than that value | reasoned | none | Weak |
| report the error there | When a problem occurs, fail immediately and visibly; working around it makes the program fail later in strange ways | [Shore, Fail Fast](https://martinfowler.com/ieeeSoftware/failFast.pdf) | `[V]` | Weak |
| with the value that caused it | The message is where the debugging starts | reasoned | none | Weak |
| unless secret or personal | Authentication passwords and sensitive personal data should usually not be recorded directly in logs: remove, mask, sanitize, hash or encrypt them | [OWASP logging](https://github.com/OWASP/CheatSheetSeries/blob/master/cheatsheets/Logging_Cheat_Sheet.md) | `[V]` | Weak |
| all personal data, left out | An error message ends up in logs and on screens, the agent can't tell how sensitive a value is, and leaving it out is simpler than masking it | reasoned | none | Weak |
| sign: a default | Returning a default for a missing configuration property lets everything seem fine while it isn't | [Shore, Fail Fast](https://martinfowler.com/ieeeSoftware/failFast.pdf) | `[V]` | Weak |
| sign: `0`, empty string, `null` | The same holds for any value that reads as a real answer | reasoned | none | Weak |
| not the same as crashing | A global exception handler reports the error; a batch system may continue with the next transaction | [Shore, Fail Fast](https://martinfowler.com/ieeeSoftware/failFast.pdf) | `[V]` | Weak |

The header line, "if the language rule, the framework or the project's own structure says otherwise,
follow that", is reasoned: Laravel's actions and request classes, Rust's `Result` and this repo's hooks
that must exit 0 each depart from one of these lines on purpose.

## Curating

Changed from the text the language rules had:

| Old | Now | Why |
|---|---|---|
| DRY and single source of truth, both "duplication" | knowledge from the second copy, look-alike code at the third | a duplicated business rule shouldn't wait for a third copy |
| "Function over class" | the project's structure wins | PHP actions, DTOs and request classes |
| "More than two files is too far" | no number | the same Laravel layers |
| "Throw immediately" | "report the error" | Rust returns `Result` for expected failures |
| "Let it stop" | the outer layer decides | hooks must exit 0, and `shell.md` says so |
| extract repeats | not in tests | `/write-tests` |
| constants near their use | settings read once at startup | `javascript.md` and environment variables |

**Why `guidelines/design-principles.md` stays apart.** It loads in every session, also with no code file
open, and covers policy decisions: which result to pick when a control can't decide, and not keying
behaviour on human-readable text. This rule covers the shape of code. They meet at errors only: fail
fast says to report, fail closed says to deny meanwhile.

No code example: each sign can be checked without one.

## Disagreements

- **DRY against locality.** The htmx essay says the two can conflict, and calls it a trade-off to make
  with care. The rule puts knowledge first (one definition, wherever it has to live) and locality first
  for code that only looks alike. Cost: some repeated lines.
- **Duplication against abstraction.** Metz prefers duplication to the wrong abstraction, though a few
  conditionals may occasionally be worth it, to learn what is going on. The Pragmatic Programmer treats
  duplicated knowledge as a maintenance hazard, while accepting that some is inevitable or chosen for
  performance. The rule takes both, split by whether the copies stand for the same thing. Cost: telling
  them apart is a judgment.
- **What "one responsibility" means.** Martin means who asks for the change; the common reading is "does
  one thing". The rule gives both signs.

## Known gaps

- No measurement of any line, and no trial of the rule. A fair one needs several runs per language.
- Most judgments rest on one source, and the reasoned ones on none, where the process page asks for two.
- The number three rests on a secondary page; *Refactoring* itself was not read.
- The signs marked reasoned were not searched for in any source. The old language rules credited the
  "manager" or "helper" sign and the class without state to Jack Diederich (*Stop Writing Classes*), a
  talk that was not checked.
- `.sql` files are left to `database.md`: most of these lines are about functions and modules.

## Look again

A line that proves wrong or is never acted on, or else 2027-12. When a broken principle gets through
a review, link the pull request here: [the `python.md` page](python.md) sends you to this rule for that.

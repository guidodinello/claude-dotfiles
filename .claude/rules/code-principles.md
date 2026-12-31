---
paths:
  - "**/*.py"
  - "**/*.js"
  - "**/*.mjs"
  - "**/*.cjs"
  - "**/*.jsx"
  - "**/*.ts"
  - "**/*.tsx"
  - "**/*.php"
  - "**/*.sh"
  - "**/*.bash"
  - "**/*.rs"
---

<!-- Sources and disagreements, in claude-dotfiles:
     docs/research/code-principles.md -->
<!-- markdownlint-configure-file {
  "MD013": { "code_blocks": false, "tables": false }
} -->

# Code principles, any language

For writing and reviewing code. If the language rule, the framework or the
project's own structure says otherwise, follow that.

- **Build only what the task needs (YAGNI).** Add a parameter, option or layer
  when something uses it. Sign: every caller passes the default, or an interface
  has one implementation (a test double or a published API can justify it).
  *Not a reason to skip* tests, error handling, or a refactor that makes this
  change easier.
- **Give each fact one home (single source of truth).** A business rule, a list
  of valid values, a schema: define it once and derive the rest, from the second
  copy on. Sign: renaming one thing means remembering to edit another.
- **Extract look-alike code at the third real repeat (DRY).** A copied rule or
  value falls under the principle above; this one is about code that looks
  alike. Real means the copies would change together, for the same reason. Sign
  the abstraction is wrong: the shared function keeps gaining flags for each
  caller. Then inline it back.
  *Leave alone* two rules that match by chance, and inputs repeated in tests.
- **Take the simplest shape that works (KISS).** A function before a class, a
  class before a hierarchy or a framework. Sign: a class with no state of its
  own, or one you can only describe as a "manager" or "helper".
- **One reason to change per unit (single responsibility).** Sign: an honest
  name needs "and", or two unrelated requests edit the same function.
  *Don't split* steps that only make sense together: a function whose job is to
  call the others in order is one job.
- **Keep what changes together close (locality).** Put a constant, a validator
  or a helper next to its only user, not in a shared `utils` or `constants`
  file. Sign: following one behaviour means jumping between files that hold a
  line or two each.
  *Exception:* read settings from outside (environment, config) once, at startup.
- **Fail fast.** Turn outside input into a typed or validated value where it
  enters, and trust that value inside. When something is wrong, report the error
  there, with the value that caused it unless it is secret or personal data.
  Sign: a `0`, an empty string or a `null` returned where the caller can't tell
  it from a real answer.
  *Not the same as crashing:* the outermost layer (request handler, worker, CLI)
  catches, reports, and decides whether to go on.

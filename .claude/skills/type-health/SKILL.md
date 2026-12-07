---
name: type-health
allowed-tools: Bash Read Edit Agent
description: 'Audit type coverage: Pydantic at IO boundaries, Zod-first TypeScript, honest vendor types; fix, don''t commit.'
---

## Goal

Tighten types where it prevents real bugs, not to maximize annotation count.
Three profiles anchor every finding; audit the ones the repo has:

- **Backend — Pydantic at every IO boundary.** Data entering or leaving the
  system (API request/response, DB rows, external service payloads) should have
  a Pydantic model. Pydantic models *are* the types in Python (no `z.infer`
  step needed), so one definition gives runtime validation + static types.
  Replace `dict[str, Any]` with a named model wherever the shape is known.
- **Frontend — Zod-first types.** Define a Zod schema at every API boundary and
  derive the TypeScript type via `z.infer<>`. Never hand-write types that
  duplicate schema information — they drift. Never `as`-cast at IO boundaries —
  use Zod `.parse()`/`.safeParse()` instead. (The `apiGet`/`privateApiGet`
  helpers already embed this pattern.)
- **TypeScript backend — honest boundary types first.** NestJS/Express + an ORM
  such as TypeORM. Vendor HTTP responses are parsed at the client (Zod or
  class-validator), or at least typed with the nullability actually observed;
  entity relations and columns are typed as what a query returns, not what the
  table holds. Type-aware lint rules such as `no-unnecessary-condition` come
  *after* that — never delete a guard on their word alone.

A well-typed codebase should produce few findings.

## References

| File | Contents | Read it in |
|------|----------|------------|
| [`references/type-checks.md`](references/type-checks.md) | Which heuristics the scans can find, the recommended-flag table, classification rules, quick checklist | Steps 1b, 2 |
| [`references/checks-python.md`](references/checks-python.md) | Python scans and the pyright flag measurement | Steps 1, 1b, if Step 0 found Python |
| [`references/checks-react.md`](references/checks-react.md) | React frontend scans and the tsconfig flag measurement | Steps 1, 1b, if Step 0 found React |
| [`references/checks-ts-backend.md`](references/checks-ts-backend.md) | TypeScript backend scans (B1–B4) and the tsconfig/eslint measurement | Steps 1, 1b, if Step 0 found a TS backend |
| [`references/type-philosophy.md`](references/type-philosophy.md) | Heuristics H1–H11 as ideas, plus concepts we document but deliberately do not check | Step 2 |

**Never touch generated files** — skip `*.gen.ts`, `*.generated.*`,
`routeTree.gen.ts`, `alembic/versions/`, and `node_modules/`.

---

## Step 0 — Discover source roots and scope

Do not assume a layout. First detect which stacks the repo has, then find their
roots and use them in place of the `<placeholders>`. Read only the stack files
that match; a repo can match more than one.

| Stack | Detected by | Stack file |
|---|---|---|
| Python | a tracked `pyproject.toml` | `checks-python.md` |
| React frontend | a `package.json` (outside `node_modules`) depending on `react` | `checks-react.md` |
| TypeScript backend | a `package.json` depending on `@nestjs/core` or `express` | `checks-ts-backend.md` |

```bash
git ls-files '*pyproject.toml'
git ls-files '*package.json' | xargs grep -lE '"(react|@nestjs/core|express)"'
```

If nothing matches, stop and tell the user: this skill has no checks for that stack.

- `<backend-project>`: a directory with a `pyproject.toml` (`git ls-files '*pyproject.toml'`). `<backend-src>` is its source root (`src/` or the package directory). For a TypeScript backend, use its `tsconfig.json` directory instead.
- `<frontend-project>`: a directory with a `package.json` (`git ls-files '*package.json'`, ignoring `node_modules`) whose `src/` holds the UI code. `<frontend-src>` is that `src/`.

If a root this skill needs cannot be found, stop and ask the user. An empty grep
result is never a clean audit: confirm each root exists and holds files before
reporting zero findings.

Default scope is `<backend-src>`, a top-level `scripts/` directory if the repo
has one, and `<frontend-src>`. If the user passed a path or module as an
argument, narrow to it. Note the scope in the final report.

**Tests are out of scope by default.** `<frontend-src>` contains
`src/__tests__`, which dominates several scans (on the first run: 13 of 20
`noUncheckedIndexedAccess` errors and 58 of the 65 filtered `as` hits).
Loose types in a test are usually deliberate — fakes, partial fixtures,
deliberate bad input. Exclude `__tests__` and `tests/` unless the user asks for
them, and say which policy you applied in the report.

---

## Step 1 — Mechanical scan

Run the scans in each stack file Step 0 selected (§1 Python, §2 React, §2b
TypeScript backend) verbatim, from the repo root, with the placeholders filled
in. Collect all hits into a structured list.

---

## Step 1b — Checker-configuration audit

Skip only if Step 0 narrowed the scope to a single module.

Follow [`references/type-checks.md`](references/type-checks.md) §3 and the §3 of
each selected stack file: read the config the stack file names, compare it
against the recommended-flag table, and **measure** each missing flag by running
the checker with it enabled. Check the `exclude` list too — an excluded
directory is exempt from every rule at once.

Report measured counts, never reputations. Every config finding is
INVESTIGATE — this skill never flips a flag.

---

## Step 2 — Classify (agent)

Spawn a **single classify agent** (general-purpose, needs Read and Bash) with
the Step 1 grep output and these instructions:

```
You are classifying type-coverage findings in a codebase with these stacks:
<the stacks Step 0 found>. The Python convention is Pydantic at every IO
boundary; the React frontend convention is Zod-first types (schema at the boundary,
type via z.infer). For a TypeScript backend (NestJS + TypeORM), the convention
is honest boundary types: vendor responses parsed or typed as observed, entity
types matching what each query loads (checks-ts-backend.md §2b).

Read these first, in full:
  .claude/skills/type-health/references/type-checks.md    (§4 classification rules)
  .claude/skills/type-health/references/type-philosophy.md (H1–H11, the reasoning)
  <the stack files Step 0 selected>                        (how to read each scan's hits)

For EVERY hit, read ~20 lines of context around the line in the actual file
before classifying. Do not classify from the grep string alone.

Classify each into FIX / LEGITIMATE / INVESTIGATE per type-checks.md §4.
Use the philosophy doc to judge the cases the rules don't settle — that is
what it is for. Never open a finding against anything in its "Concepts we
document but do not check" section.

For each finding return:
- file:line
- pattern matched
- heuristic (H1–H11)
- category: FIX / LEGITIMATE / INVESTIGATE
- one-line reason citing what you read in the file
- proposed change (for FIX)

Be conservative — when in doubt, mark INVESTIGATE, not FIX.
```

Wait for the classify agent to return before continuing.

---

## Step 3 — Apply fixes

Work through FIX findings in priority order (High-priority heuristics first —
see the Priority Summary in `references/type-philosophy.md`):

1. Read the relevant file section.
2. Apply the fix with Edit. For new Pydantic models / Zod schemas, place them
   where the project convention puts boundary types (next to the existing
   schemas for that module — check neighboring files).
3. After each file's edits, verify no new errors:
   - Python: `uv run --project <backend-project> ruff check <file>` and
     `uv run --project <backend-project> pyright <file>`
   - TypeScript: `cd <frontend-project> && npx tsc --noEmit 2>&1 | grep <file>`
   - TS backend: `npx tsc -p tsconfig.build.json --noEmit --incremental false 2>&1 | grep <file>`

If a fix would ripple across multiple files (shared signature change, new
schema consumed by several modules), do NOT apply it silently — move it to
INVESTIGATE with a note on scope. Do not modify LEGITIMATE findings.

---

## Step 4 — QA verification

After all edits:

```bash
# Backend lint + typecheck
(cd <backend-project> && uv run ruff check src/ && uv run pyright)

# Frontend typecheck
(cd <frontend-project> && npx tsc --noEmit)
```

**Run the test suites too if any fix touched a Pydantic model or Zod schema.**
Static checks structurally cannot verify those: Pydantic `Field` constraints and
Zod refinements are *runtime* validation, and in this repo the constrained types
mostly live under the paths pyright excludes (see `[tool.pyright] exclude`). A green
pyright says nothing about whether an H10 constraint just started rejecting real
data.

```bash
(cd <backend-project> && uv run pytest -q -m "not integration")
(cd <frontend-project> && npx vitest run)
```

On a TypeScript backend, run its test script whenever a fix touched an entity or
a vendor response type.

State in the report which suites ran and which did not (integration tests need
Postgres; say so rather than implying full coverage).

If any new error appears that was not present before the skill ran, revert the
responsible edit and move that finding to INVESTIGATE.

If Step 1b temporarily edited `<backend-project>/pyproject.toml` to measure a pyright
flag, confirm it was restored: `git status --porcelain <backend-project>/pyproject.toml`
must be empty.

---

## Step 5 — Report

Print a summary table:

| File | Line | Pattern | Heuristic | Category | Action |
|------|------|---------|-----------|----------|--------|
| ... | ... | ... | H7d | FIX | Fixed |

Then four sections:

### Fixed (N)

Each tightened type, with the change made.

### Checker configuration (N)

Each missing strictness flag, with its measured error count and where those
errors land (`src/` vs tests). No action taken.

### Remaining — Legitimate (N)

Loose types that are correct as-is, and why.

### Remaining — Investigate (N)

Findings needing manual judgment or a design decision, with scope notes.

Close with: "No commits were made. Run `qa` before pushing."

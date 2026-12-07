# Type Health Checks

> **Purpose**: the mechanical half of `/type-health` — every grep, config
> check, and classification rule. The reasoning behind each one lives in
> [`type-philosophy.md`](type-philosophy.md).
>
> **Who reads this**: every run. The scans and the commands that measure a
> flag live in one file per stack, read only for the stacks Step 0 found:
> [`checks-python.md`](checks-python.md), [`checks-react.md`](checks-react.md),
> [`checks-ts-backend.md`](checks-ts-backend.md). The Step 2 classify agent
> uses the classification rules below alongside the philosophy doc.

**Never touch generated files** — skip `*.gen.ts`, `*.generated.*`,
`routeTree.gen.ts`, `alembic/versions/`, and `node_modules/`.

## Which heuristics this file can actually find

Not every heuristic is greppable, and pretending otherwise wastes a run.

| | Heuristics | How they surface |
|---|---|---|
| **Scanned** | H2, H3, H7c, H7d, H7e, H8, H9, H10, H11 | a grep in a stack file's §1, §2 or §2b targets them directly |
| **Judgment-only** | H1, H4, H5, H6, H7a, H7b | no grep targets them; they are for *classifying* what the other scans return and for reading a file by hand |

"Judgment-only" means no scan is *aimed* at the heuristic — not that a hit can
never be classified under it. H7b, for instance, has no grep but is measured by
the `exactOptionalPropertyTypes` check in §3, and H6 surfaces only as a FIX
bullet in §4 once some other scan has put the line in front of you.

H4 is the notable gap: there is no scan for a `match`/`switch` lacking
`assert_never`/`never`, which is the actual H4 failure mode. The string-literal
grep in `checks-python.md` is a weak proxy at best — it finds the union, not the missing
exhaustiveness check. Verify H4 by hand when a union type shows up in a finding.

The judgment-only heuristics are why the classify step reads
[`type-philosophy.md`](type-philosophy.md) and not just this file.

---

## 3. Checker-configuration audit

The scans above audit the code. This audits the *checker* — a missing strictness
flag silently exempts the whole codebase from a bug class, and no grep over
source files will ever reveal it.

Each stack file says which config to read and how to measure a missing flag.

### Recommended flags

| Flag | Where | Catches | Heuristic |
|------|-------|---------|-----------|
| `typeCheckingMode = "strict"` | pyright | the baseline | H3 |
| `reportUnnecessaryTypeIgnoreComment` | pyright (off even in strict) | dead suppressions that hide nothing | H8 |
| `strict: true` | tsconfig | the baseline | H3 |
| `noUncheckedIndexedAccess` | tsconfig | `arr[i]` / `rec[k]` returning `T` when the index may not exist — Rust's bounds-checking made static | H8 |
| `exactOptionalPropertyTypes` | tsconfig | `{ x: undefined }` silently satisfying `{ x?: T }` | H7b |
| `noFallthroughCasesInSwitch` | tsconfig | missing `break` | H4 |
| `noImplicitOverride` / `reportImplicitOverride` | both | accidental override of a base method | — |
| `@typescript-eslint/no-unnecessary-condition` | eslint (TS backend) | guards the types say are dead — **only trustworthy after B1–B3 are fixed**, see below | H8 |

Also check the checker's `exclude` list, not just its flags: an excluded
directory is exempt from *every* rule above.

### Measure before recommending

Never report a flag as a finding on reputation alone. `noUncheckedIndexedAccess`
and `exactOptionalPropertyTypes` have a reputation for being unbearable on
existing codebases, and on the codebase this skill was built on they were not.
Run each and report the **actual** count, with the commands in the stack file.

Report each missing flag as its own finding with the measured count, always
categorized **INVESTIGATE** — turning a flag on changes the CI contract for
everyone and is a decision for a human, never something this skill applies
silently.

---

## 4. Classification rules

Classify every hit into one of three categories. Read ~20 lines of context
around the line in the actual file first — never classify from the grep string.

### FIX — the type can be tightened without changing behavior

- `dict[str, Any]` where the code below clearly knows the shape → Pydantic model (H7d)
- `Any` that can be a specific type, `TypedDict`, or `Literal` union (H3)
- Bare container generics (`list` → `list[str]`)
- Missing annotations on public functions
- String literal sets checked in multiple places → `Literal` / enum / `as const` object (H2, H4)
- `as unknown as T` or `r.data as unknown` → Zod schema + typed `apiGet`/`privateApiGet` helper (H7c)
- Hard cast without runtime validation (`data as { flags: ... }`) → `.safeParse()` or a type guard
- `filter(Boolean) as T[]` → type predicate `.filter((x): x is T => x != null)`
- Untyped function parameters (TS infers `any` for params — always annotate)
- Unnecessary explicit return type on an internal function where inference is narrower
- Route search-param `as string | undefined` → `z.string().optional().parse()` or a search-param schema
- Single-value validation done by hand → `pydantic.TypeAdapter`
- Empty string / `-1` / `0` manufactured as an "absent" sentinel → `T | None` / `.nullable()` at **both** the producing and consuming boundary (H7e)
- Bare tuple with positional meaning → `NamedTuple`
- Primitive ID or unit-bearing number crossing a boundary → `NewType` / brand (boundaries only; don't overuse internally) (H6)
- Boolean flag paired with nullable data → discriminated union (H1, H7a)
- Inline `useMutation`/`useQuery` duplicated across components → reusable hook
- `cast(T, x)` immediately after a check the checker *can* follow → delete the cast (H8)
- Bare `# type: ignore` where the error code is known → scope it to `# type: ignore[code]` (H8)
- A **dead** suppression — scoped or bare — that `reportUnnecessaryTypeIgnoreComment` reports as unnecessary → delete it. Deleting a suppression that suppresses nothing is a no-op at runtime and cannot break a build; it only needs the measurement from §3 to identify it. (Check first whether a second checker the project runs still needs it — if pyright is the only checker, it doesn't.) (H8)
- `assert x is not None` guarding production logic → `if x is None: raise ...` (asserts vanish under `-O`) (H8)
- Mutable default argument (`def f(xs: list = [])`) → `None` sentinel + local construction (H9)
- Parameter typed `list[T]` / `T[]` but never mutated → `Sequence[T]` / `readonly T[]` (H9)
- A bound stated only in a docstring/comment, or enforced only by a `max()`/`min()` clamp in the body → tighten it **statically** where the language allows (`int` → `Literal[...]`, a stringly-typed code → an enum). If the only way to express the bound is a *validating* constraint — `Field(ge=…, le=…)`, `z.number().min().max()` — it is INVESTIGATE, not FIX; see below (H10)
- A sanctioned brand cast (`as UserId`) sitting outside the module that owns the parse function → route it through that parse function (H11)
- A hand-written vendor response type stricter than what the vendor sends → make it mirror observed nullability (`| null`, `?:`), when its consumers are local. Type-only, so no payload starts failing (H2)
- `JSON.parse(x) as T` → `as unknown` plus narrowing, or a schema parse (H2)

### LEGITIMATE — the loose type is correct

- `Any` in genuinely dynamic code (e.g. `**kwargs` passthrough to a library)
- `as` for DOM narrowing (`e.target as HTMLInputElement`)
- Third-party library types that can't be tightened without stubs
- `dict[str, Any]` for truly open-ended payloads (raw webhook body logged, never accessed by key)
- `cast()` / scoped `ignore` compensating for wrong or missing library stubs — **provided a comment says so**. An uncommented escape hatch is never LEGITIMATE; at minimum the finding is "add the justification". (H8)
- `.one()` where a DB uniqueness constraint guarantees the row
- Mutation of a locally-constructed collection that never escapes the function (H9)
- A numeric whose "range" is a tunable business rule rather than a property of the value (a configurable threshold), or an intermediate arithmetic result where out-of-range is a legitimate transient (H10)
- `model_construct` on a trusted internal path where validation was already performed upstream — provided a comment says so (H11)

### INVESTIGATE — needs a design decision or a multi-file refactor

- Anything changing a shared signature or introducing a new schema module
- Every checker-configuration finding from section 3
- Migrating many bare `list[float]` signatures onto a constrained alias — a multi-file refactor, and the alias itself carries a validating constraint (see the next bullet) (H10)
- **Adding a validating constraint at an IO boundary is never a FIX.** This covers Zod (`z.number()` → `.min().max()`, `z.array()` → `.length(n)`) *and* Pydantic (`Annotated[float, Field(ge=…, le=…)]`, `Field(min_length=n)`) alike — the language is not the axis, execution is. Unlike a purely static annotation, these run: a payload the app previously accepted now throws at `.parse()` / `model_validate()`. Trace the value's full provenance before proposing it, and hand the decision to a human.

  > A real near-miss from this skill's first run: `RecommendedItemSchema.score` looks like a textbook `[0, 1]` case — `ConceptScoreSchema.score` in the *same file* is already `.min(0).max(1)`. But `freshness.py` multiplies scores by `max_boost = 1.5`, so recommendation scores legitimately exceed 1 and the "fix" would have failed `.parse()` on every feed response. Only following the call chain three modules deep catches it. Also ask whether the value is even read — an unread field gains a rejection path and nothing else.
  >
  > The Pydantic half is not hypothetical either: the same run tightened `TasteVector` to `Field(min_length=512, max_length=512)`. `ML_DIMENSION` is a settable env var, so on any deployment where it is not 512 that annotation turns `POST /onboarding/answers` into a 500. The constraint is defensible — the DB columns are `Vector(512)` — but that is a judgment call about which source of truth wins, which is exactly what INVESTIGATE is for.
- Adding Zod or class-validator to a vendor client (B1) — a validating constraint at an IO boundary. Recommend it incrementally, starting with the fields that drive decisions
- Changing an entity's relation or column type (B2, B3) — it ripples into every consumer. For relations, propose a per-query loaded type (`Order & { items: Item[] }`, returned by the repository method that joins it) rather than flipping every relation to `?:`
- **Deleting a guard because a type-aware rule calls it unnecessary.** Never a FIX on the rule's word. Remove one only when the guarantee can be cited: the value is computed in our own code, it is a column whose nullability matches its type *and* the query loads it, or it was already narrowed above. Otherwise the guard is LEGITIMATE (H8)
- Anything that would require deciding *where parse functions live* or *whether raw constructors become private* — H11's broad form awaits that project decision; only sanctioned-cast leakage is FIX
- A product invariant brushed by a scan (cooldown windows, per-week notification caps, idempotency keys): note "invariant — belongs in property-based tests, see `/write-tests`" and move on. These are not type findings
- Anything the philosophy doc lists under "Concepts we document but do not
  check" — those are background reading, not findings; do not open them at all

Be conservative — when in doubt, mark INVESTIGATE, not FIX.

---

## 5. Quick audit checklist

When reviewing a single file by hand, scan in this order:

1. ❌ `Any` / `any` annotations → H3
2. ❌ `as SomeType` on API responses → H2, H7c
3. ❌ `as unknown as SomeType` → H7c (immediate fix)
4. ❌ `dict[str, Any]` / `Record<string, any>` for known shapes → H7d
5. ❌ `cast(...)`, bare `# type: ignore`, `x!`, `@ts-expect-error` → H8
6. ❌ Boolean flags paired with nullable data → H7a, H1
7. ❌ Switch/match without `never` / `assert_never` → H4
8. ❌ Pydantic models or Zod types deep in business logic → H5
9. ❌ `string`/`int` IDs or unit-bearing numbers crossing domains → H6
10. ❌ Same union value checked in >3 places (should have been parsed at the boundary) → H2
11. ❌ Empty string / `-1` / `0` meaning "absent" instead of `None`/`null` → H7e
12. ❌ Mutable default args; `list`/`T[]` params that are never mutated → H9
13. ❌ A bound in a docstring or a `max()`/`min()` clamp, but not in the type → H10
14. ❌ `list[float]` / `z.array()` for a fixed-length vector → H10
15. ❌ A brand cast or `model_construct` outside the module that owns parsing → H11

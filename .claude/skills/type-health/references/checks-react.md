# Type Health Checks — React frontend (Zod)

> Read this when Step 0 found a React frontend. Shared heuristics coverage, the
> recommended-flag table and the classification rules are in
> [`type-checks.md`](type-checks.md).

`<frontend-config>` is the tsconfig that covers `<frontend-src>`:
`tsconfig.app.json` in a Vite project, otherwise `tsconfig.json`.

## 2. Source scan — TypeScript

```bash
# any annotations (H3)
grep -rn ": any\|<any>\|any\[\]" <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -vE "\.gen\.|\.generated\." | sort

# as casts — especially `as unknown` chains (H2, H7c).
# The comment/import-type filters are load-bearing: a bare " as " scan returns
# 179 hits here (English prose in comments — "treated as an equivalent
# success" — plus `as const` and `import type * as X`); filtered, 65.
# Re-measure rather than trusting these numbers; they move with the tree.
grep -rn " as " <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -vE "\.gen\.|\.generated\." | grep -v "as const" \
  | grep -vE ":\s*(\*|//|/\*)" | grep -v "import type" | sort

# filter(Boolean) followed by a cast — should be a type predicate.
# Require the cast: bare `.filter(Boolean).length` is a count, not a claim.
grep -rnE "filter\(Boolean\)[^.]*\bas\b" <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -vE "\.gen\.|\.generated\." | sort

# Untyped API calls bypassing the typed helpers (H2)
grep -rn "privateApi\.\(post\|put\|patch\|delete\)\|r\.data as" <frontend-src> \
  --include="*.ts" --include="*.tsx" | grep -vE "\.gen\.|\.generated\." | sort

# Route search params cast without a schema (H2)
grep -rn "search\.[a-zA-Z]* as " <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -vE "\.gen\.|\.generated\." | sort

# Empty-string fallback that may be masking a missing-value case (H7e)
grep -rn "?? ''\|?? \"\"" <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -vE "\.gen\.|\.generated\." | sort

# Escape hatches (H8)
grep -rnE "[A-Za-z0-9_\)\]]![.\),;]" <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -vE "\.gen\.|\.generated\." | sort
grep -rnE "@ts-(ignore|expect-error)" <frontend-src> | sort

# Mutation of a shared/exported object or a parameter (H9)
grep -rnE "^\s*[a-z][A-Za-z0-9_]*\.(sort|push|splice|reverse)\(" <frontend-src> \
  --include="*.ts" --include="*.tsx" | grep -vE "\.gen\.|\.generated\." | sort

# Unconstrained numeric / array schemas where a bound exists (H10)
# -P, not -E — the negative lookahead needs PCRE, and the two flags conflict
grep -rnP "z\.number\(\)(?!\.(min|max|int|positive|nonnegative))" <frontend-src> \
  --include="*.ts" --include="*.tsx" | grep -vE "\.gen\.|\.generated\." | sort
grep -rnE "z\.array\(" <frontend-src> --include="*.ts" --include="*.tsx" \
  | grep -v "length(" | grep -vE "\.gen\.|\.generated\." | sort

# Brand casts outside the module that owns the parse function (H11)
grep -rnE " as [A-Z][A-Za-z0-9]*(Id|Token|Email|Score)\b" <frontend-src> \
  --include="*.ts" --include="*.tsx" | grep -vE "\.gen\.|\.generated\." | sort
```

There is deliberately **no "known hotspots" list here.** The previous one named
three (`r.data as unknown` in `items.ts`/`users.ts`/`interactions.ts`, the
`store/flags.ts` hard cast, untyped search-param casts) and by the skill's first
run all three had been fixed. A stale hotspot list is worse than none: it invites
confirming a finding that no longer exists. Let the greps find what is there.

## 3. Checker configuration — tsconfig

Read `<frontend-project>/<frontend-config>` and compare it against the tsconfig
rows of the flag table in [`type-checks.md`](type-checks.md) §3. Measure each
missing flag:

```bash
# TypeScript — one run per candidate flag
cd <frontend-project>
npx tsc -p <frontend-config> --noEmit --noUncheckedIndexedAccess 2>&1 | grep -c "error TS"
npx tsc -p <frontend-config> --noEmit --exactOptionalPropertyTypes 2>&1 | grep -c "error TS"

# Also break down where the errors land — src/ vs src/__tests__/ changes the verdict
npx tsc -p <frontend-config> --noEmit --noUncheckedIndexedAccess 2>&1 \
  | grep "error TS" | sed 's/(.*//' | sort | uniq -c | sort -rn
```

# Type Health Checks — TypeScript backend (NestJS/Express + TypeORM)

> Read this when Step 0 found a TypeScript backend. Shared heuristics coverage,
> the recommended-flag table and the classification rules are in
> [`type-checks.md`](type-checks.md).

## 2b. Source scan — TypeScript backend (NestJS/Express + TypeORM)

Replace `src` with the roots in `tsconfig.json` `include` (often `apps libs`).
Precondition: `strictNullChecks` (or `strict`) on, or every nullability finding
is moot — report that first and skip B2–B3. `strictPropertyInitialization: false`
is normal for TypeORM entities; leave it. Why: [`type-philosophy.md`](type-philosophy.md)
§ "TypeScript backend".

```bash
X='\.spec\.ts|/test/|__tests__|\.d\.ts|/migrations/'

# B1. Vendor responses typed by hand (H2): typed HTTP calls and response casts...
grep -rnE "\.(get|post|put|patch|delete|request)<[^>]+>\(" src --include="*.ts" \
  | grep -vE "$X" | grep -viE "config(Service)?\.get<|reflector\.get" | sort
grep -rnE "(\.data|\.json\(\)\)?) as [A-Z]" src --include="*.ts" | grep -vE "$X" | sort
# ...and the client files among them that never parse anything at runtime
grep -rnE "\.(get|post|put|patch|delete|request)<[^>]+>\(" src --include="*.ts" \
  | grep -vE "$X" | grep -viE "config(Service)?\.get<|reflector\.get" | cut -d: -f1 | sort -u \
  | xargs grep -LE "\.parse\(|safeParse\(|plainToInstance|validateOrReject|validateSync"

# B2. Relations typed as always loaded (H2, H8) — an inventory; most relations hit.
# `Promise<T>` (lazy) is honest; `Relation<T>` is only an ESM alias and is NOT.
grep -rlE "@(OneToMany|ManyToOne|OneToOne|ManyToMany)\(" src --include="*.ts" | grep -vE "$X" \
  | xargs awk '/@(OneToMany|ManyToOne|OneToOne|ManyToMany)\(/ {rel=1; next}
    rel && /^[ \t]+(public |readonly )*[A-Za-z_][A-Za-z0-9_]*[?!]?: [^;]+;[ \t]*$/ {
      if ($0 !~ /\?:|undefined|Promise</) print FILENAME":"FNR":"$0; rel=0 }'

# B3. Column nullability vs TS type, both directions (H2, H8)
grep -rlE "@Column\(" src --include="*.ts" | grep -vE "$X" | xargs awk '
  /@(Column|Primary(Generated)?Column|(Create|Update|Delete)DateColumn)\(/ {col=1; dec=""}
  col {dec=dec $0}
  col && /^[ \t]+(public |readonly )*[A-Za-z_][A-Za-z0-9_]*[?!]?: [^;]+;[ \t]*$/ {
    n = (dec ~ /nullable: *true/) || (dec ~ /DeleteDateColumn/); t = ($0 ~ /\| *null|null *\|/)
    if (n && !t) print FILENAME":"FNR": nullable column, non-null type:"$0
    if (!n && t) print FILENAME":"FNR": NOT NULL column, nullable type:"$0
    col=0 }'
# Partial selects: unselected columns are undefined despite their type
grep -rnE "select: *[\[{]|\.select\(|\.addSelect\(" src --include="*.ts" | grep -vE "$X" | sort

# B4. Other untyped inputs (H2, H8). `JSON.parse(...) as unknown` is honest — it
# forces narrowing — so it is filtered out.
grep -rn "JSON.parse(" src --include="*.ts" | grep -vE "$X" | grep -v "as unknown" | sort
grep -rn "process\.env" src --include="*.ts" | grep -vE "$X" \
  | grep -vE "(^|/)config/|\.config\.ts|env\.validation" | sort
```

Index-signature lookups (`answers['4'].answer`) have no useful grep (mostly
guarded or enum-keyed); measure `noUncheckedIndexedAccess` with tsc instead (§3 below).

Reading the hits:

- **B1** — for each client, compare the declared types of the fields that drive
  a decision (`===`, `filter`, `if`, a switch) with what the vendor actually
  sends (docs marked optional, sandbox output, logged shapes).
- **B2** — the finding is a *read* of a relation on a query that did not load it
  (`relations`, `leftJoinAndSelect`; `eager` covers `find*` only, not QueryBuilder).
- **B3** — the migration, not the decorator, is the source of truth: check it
  before deciding which side moves. A `transformer:` changes what is returned.
- **B4 env** — decorator arguments (`@Cron({ timeZone: process.env.X! })`) run
  before the config module exists: the fix is one validated exported constant, and
  identical hits are one finding. An `env = process.env` default param is LEGITIMATE.

## 3. Checker configuration — tsconfig and eslint

Read the backend's `tsconfig.json` and eslint config and compare them against
the tsconfig and eslint rows of the flag table in [`type-checks.md`](type-checks.md) §3.

For a TypeScript backend, use the build config (it usually excludes tests),
measure the baseline first and report the difference, and pass
`--incremental false` — with `incremental: true` tsc writes a `.tsbuildinfo`
even under `--noEmit`. The lint rule is measured read-only, never with `--fix`:

```bash
npx tsc -p tsconfig.build.json --noEmit --incremental false 2>&1 | grep -c "error TS"
npx tsc -p tsconfig.build.json --noEmit --incremental false --noUncheckedIndexedAccess 2>&1 | grep -c "error TS"
./node_modules/.bin/eslint --rule '{"@typescript-eslint/no-unnecessary-condition":"error"}' \
  -f json src > "${TMPDIR:-/tmp}/nuc.json"
node -e 'let n=0,f=0;for(const x of require(process.argv[1])){const m=x.messages.filter(m=>m.ruleId==="@typescript-eslint/no-unnecessary-condition").length;n+=m;f+=m>0}console.log(n,"hits in",f,"files")' "${TMPDIR:-/tmp}/nuc.json"
git status --porcelain   # must print nothing
```

Call the local eslint binary: on a pnpm repo `npx` can run an install first.

**The `no-unnecessary-condition` gate.** Recommend the rule only after B1–B3 are
fixed: until then most hits are guards protecting the values §2b shows are
lying. Report the count as INVESTIGATE with that dependency; [`type-checks.md`](type-checks.md) §4 says when a single
guard may go.

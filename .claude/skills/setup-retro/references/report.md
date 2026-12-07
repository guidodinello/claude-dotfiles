# Report layout and repo conventions

## The CLAUDE.md block (repo mode)

A repo opts into repo mode by stating its conventions in its CLAUDE.md. Example:

```markdown
## Setup retro

- Base branch: `origin/development`
- Report: `docs/process/reviews/<YYYY-MM-DDTHH-MM>-setup-retro/`
- Drafting: delegate Issues to the `product-manager` agent (Issue vs PDR per the repo rules)
```

Anything the block leaves out falls back to: the default branch, the drafting brief in
[briefs.md](briefs.md), and the default reviewer session.

## report.md

1. **Scope and method**: the session table (id, role, span, size, readers), reader count and
   model, and any coverage gaps (a reader that only skimmed, sessions passed by hand).
2. **One section per group** (the first runs used: auto mode, hooks and harness; process, docs
   and skills; CI, deploy and infra; worker dev loop and worktrees). Navigation findings (slow
   searches, stale docs) get their own section, so their fixes are pointers and doc edits.
   Each section is a table: `ID | Finding | Evidence | Cost | Verdict`, with Verdict `_pending_` until Step 4.
3. **Validation**: counts kept / partial / dropped, the findings that came out narrower than
   reported, and a grouping table: group → findings → where the fix lives (file, skill, settings
   key, repo).
4. **Outcome**: group → Issue, PR or run that carries the fix.

Verdict values: **kept**, **kept** (partial), **dropped**, each followed by a short reason.
Mark a finding that an earlier retro already reported as **recurring**, with a link.

In local mode the folder also gets a `README.md` index row per file, per `dev-docs-index`.

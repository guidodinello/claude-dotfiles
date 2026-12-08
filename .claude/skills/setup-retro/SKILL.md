---
name: setup-retro
description: 'Trigger: retro, retrospective, look at the last N sessions, what slowed the workers down, friction in our setup, what did agents work around. Audits the working setup from recent session transcripts, validates each finding, routes the fixes.'
---

# Setup retro

## Activation Contract

Use when the user wants to improve how agents work in the current repo: tooling, hooks,
permissions and auto mode, skills, docs, CI, worktree/Orca workflow, dev environment, and
navigation (where agents take too long to find information or rely on out-of-date docs). Not for
product bugs, a PR code review (`code-review`) or a test-suite audit (`test-health`).

## Hard Rules

- Read widely, then check narrowly. No finding reaches an Issue or a fix without a validator
  verdict: past runs found readers over-counted, missed existing tools and reported problems a
  merged PR had already fixed.
- Transcripts stay in the session scratchpad, never in a repo. Never copy secrets, tokens,
  personal data, PHI or patient data into reports, validator tables, Issues or PRs.
- Evidence is timestamps plus short quotes, never line numbers of the condensed files.
- Tell the user the reader count and rough cost before Step 2; ask before Step 4 and before
  filing anything. Run each phase's agents in parallel, within the session's agent-size guideline.
- Never review your own PR.

## Decision Gates

| The repo's CLAUDE.md... | Mode | Report lives in | Fix handoff |
|---|---|---|---|
| has a "Setup retro" block (base branch, docs path, drafting path) | repo | that docs path, on a branch, draft PR | its drafting path, then an independent `code-review` session |
| has none | local | `my-dev-things/investigations/setup-retro-<date>/` via `dev-docs-index` (gitignored: no commit, no PR) | grouped by where the fix lives; ask the user |

Most setup fixes live outside the product repo (claude-dotfiles skills, hooks, settings,
guidelines). Route those to claude-dotfiles Issues or an `orca-orchestration` run, never to
product-repo PRs unless the user says so.

## Execution Steps

0. **Scope.** Default: the 5 newest sessions of this repo, excluding the current one; the user
   may give N or `--since`. Pick the mode from the table. Repo mode: work in its own worktree
   off the stated base branch.
1. **Collect.** Run the renderer from `find-session` (add one `--also-prefix` per worktree root
   outside the repo, e.g. Orca's `~/orca/workspaces/<repo>`, or worker sessions are missed):

   ```bash
   "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/scripts/py" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/find-session/scripts/render_session.py" \
     --repo "$(git rev-parse --show-toplevel)" --also-prefix <worktree-root> \
     --config-dir "${CLAUDE_CONFIG_DIR:-$HOME/.claude}" \
     --out <scratchpad>/retro --exclude <full-current-session-id> --count 5
   ```

   Plan readers from the manifest: one per chunk of a large session, one per group of small
   sessions (≤ ~250 KB together).
2. **Read.** Spawn readers with the reader brief.
3. **Synthesize.** Deduplicate across chunks, add counts, rank by cost, assign F01…, group into
   sections. Write `report.md` per [references/report.md](references/report.md). Repo mode:
   commit, push, open a draft PR. Give the ranked summary in chat and ask before validating.
4. **Validate.** One Sonnet validator per section, with the validator brief and per-finding
   hints. Copy their tables into `validation/` (scan for secrets first), fill every Verdict,
   write the Validation section.
5. **Hand off.** Repo mode: draft Issues through the repo's stated drafting path (else the
   drafting brief), update the PR body, mark it ready, then start an independent Sonnet
   `code-review` session at the PR head and resolve its threads. Local mode: present the
   group → fix-location table and ask where each group goes.

## Output Contract

- `report.md` with a verdict on every finding, plus `validation/*.md`.
- Repo mode: one Issue per finding group, and a reviewed PR the user merges. Local mode: an
  indexed folder plus the agreed handoff.
- A finding that returns from an earlier retro is marked recurring and links the earlier
  Issue or report. That is the strongest signal of where to spend effort.

## References

- [references/briefs.md](references/briefs.md): reader, validator and drafting briefs.
- [references/report.md](references/report.md): report layout and the CLAUDE.md block repo mode reads.

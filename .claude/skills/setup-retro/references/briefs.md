# Brief templates

Copy the brief, fill in the `<...>` parts, and send each one as its own Agent call. Every
sub-agent sees only its brief, so the brief carries the goal, the inputs, the limits and the
output format.

## Reader brief (one per chunk or file group)

```text
Retro audit of a Claude Code session transcript (condensed). Read the whole file:
<path> (<"chunk i of n of a long main-checkout session" | "implementer worker in a worktree, ticket N" | ...>
in the "<repo>" repo, <repo path>). <One line on what that role does, e.g. the orchestrator
coordinates worker and reviewer sessions in worktrees, merges PRs, deals with CI.>
Format: USER / ASSISTANT / CALL <tool> / RESULT / TOOL_ERR lines; long values are truncated.
USER lines in a worker session can be messages from the orchestrator.

Goal: find friction in the SETUP (tooling, hooks, skills, CLAUDE.md/docs, CI, permissions and
auto mode, scripts, worktree/orchestration workflow, test/dev environment), not in the product
code. Look for tool errors and retries; workarounds; hooks blocking or mangling output;
permission and auto-mode denials; things the agent had to rediscover or that docs/skills got
wrong; repeated manual steps that could be scripted; user corrections or frustration; time sinks
(polling, waiting, stuck sessions).

Also look for NAVIGATION friction: where the agent spent many calls finding a file, a fact or the
right command (search chains, re-reading, guessed paths, asking the user for something written
down somewhere), and where it acted on a doc, skill, memory or comment that turned out to be out
of date. For each, name the file the agent had open or was already reading when the search
began: a pointer from there is the usual fix. Prefer that over a new line in CLAUDE.md, which
loads into every session. A stale doc gets fixed or deleted.

Report (max ~600 words): findings ranked by cost (time, tokens, user interruptions). For each:
a short title; the lens (setup or navigation); timestamp(s) with a brief quote of the error or line; how often it recurred; the
workaround used; a concrete fix (which file/skill/hook/script). Use timestamps and quotes as
evidence, not line numbers in the condensed file. Report only what the transcript shows, and say
which causes are your inference. Skip product bugs unless the setup made them harder to handle.
Do not modify any files. Never copy secrets, tokens, personal data, PHI or patient data into your
report; describe such a line without quoting it.
```

## Validator brief (one per report section)

```text
You are validating findings from a setup retro of Claude Code sessions in the "<repo>" repo.
Read section "<letter. title>" (<F-ids>) in <report path>. <The worktree <path> is at
<base branch> | The repo checkout <path>>; use it for repo checks (read-only).

For each finding decide KEPT (confirmed and still open), DROPPED (not reproduced, already fixed,
wrong premise, or not actionable by us), or PARTIAL (say which part stands). Verify with cheap
evidence only: read config, hooks, skills, guidelines and memory files; grep the condensed
transcripts in <scratch dir>; run harmless read-only commands (`gh` queries, `--help`, a short
test run in a throwaway worktree). Do NOT start new Claude sessions or implement anything to see
whether a failure recurs. Do NOT touch production, rerun or cancel CI, or edit any file except
your output file.

Before you accept "nothing does X" or "X is missing", search every copy of the relevant skill
(repo `.claude/skills`, `${CLAUDE_CONFIG_DIR:-~/.claude}/skills`, `~/.agents/skills`, the
claude-dotfiles repo) and the tool's own `--help`. Before you accept a count, recount it in the
transcripts. Check whether a merged PR or a closed Issue (in this repo or claude-dotfiles)
already fixed it. Never copy secrets, tokens, personal data, PHI or patient data.

<per-finding hints: where to look and which command reproduces it>

Write a table to <scratch>/validate-<letter>.md: ID | verdict | evidence (file:line or command
plus short output) | fix location. Return the same table, under ~450 words. Say which checks you
ran and which you inferred.
```

## Drafting brief (repo mode, when the repo names no drafting path)

```text
Draft follow-up Issues for a setup retro. Work ONLY in <worktree path> (branch <branch>,
PR #<n>). Do not commit, push or file anything.

Read the report (<path>): the findings tables with verdicts and the grouping table in
"Validation"; read validation/*.md for evidence; read the repo's issue template if it has one.

Draft one Issue per group. Each: problem with evidence (finding IDs, file:line, measured cost),
where the fix lives (including files outside the repo, and every copy of a synced skill), scope,
and checkable acceptance criteria. Keep the scope honest with the dropped and partial verdicts.
No secrets, personal data, PHI or patient data. Replace the report's "Outcome" placeholder with a
group → Issue table and return the drafts.
```

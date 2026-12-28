---
name: orca-orchestration
description: 'Trigger: orchestrate subtasks with orca, implementer sessions or workers in worktrees, supervise waves of PRs, resume an orchestration run. Lands a story''s subtasks via Claude Code implementer sessions in Orca worktrees (planner in plan mode, fresh coder per worker), answering plans from one orchestrator session and merging their PRs.'
license: Apache-2.0
metadata:
  author: "guidodinello"
  version: "1.0"
---

## Activation Contract

Load when the user wants one orchestrator session to land several technical subtasks through Claude Code implementer sessions ("workers") in Orca worktrees: launching them in plan mode, answering their plans and questions, supervising them from their transcripts, reviewing and merging their PRs, and shipping the result. Also load to resume such a run.

Not for a single change the current session can make itself, and not for running reviews alone (use the project's review skill).

The method lives here and in [references/method.md](references/method.md). Everything project-specific (repos, base branches, merge strategy, branch-name rules, issue-tracker statuses and automation quirks, review tool, stack commands, per-repo brief rules, design tokens, lessons) lives in a per-project docs folder that this skill reads, writes on first run, and updates after every run. Never put project-specific content in this skill.

## Helper scripts

The orchestrator runs from the project's working directory, so call the scripts by their installed absolute path. Use exactly this invocation, so one permission rule matches it:

```bash
<home>/.claude/scripts/py -I <home>/.claude/skills/orca-orchestration/scripts/<script>.py ...
```

`<home>` is the expanded home directory, written literally (the auto-mode classifier matches the literal command). The profile records the expanded form.

| Script | Use |
|---|---|
| `wstat.py <worker> [chars]` | Pending tool and last text from a worker's transcript. Exit 2 before the first transcript write |
| `wlaunch.py create --repo <sel> --name <wt> --base <ref> --branch <branch>` | Create the worktree with its final branch name and no parent; prints `{worktree, branch}` |
| `wlaunch.py start <worktree> --title <t>` | Needs `.task-brief.md`. Opens the planner (`DEFAULT_COMMAND` in `wlaunch.py`) in plan mode, waits for "plan mode on", sends the one-line prompt; prints `{worktree, handle}` for `ids.json` |
| `wlaunch.py code <worktree> --title <t> --planner <handle> --sha <sha>` | After you read and accepted the plan; `<sha>` is the `plan-sha` that `wplan.py` printed with it. Saves what `wplan.py` prints to `.task-plan.md`, starts the coder (`CODE_COMMAND`) in auto mode on it, then closes the planner; prints `{worktree, handle}`. Refuses, starting nothing, when `--sha` is missing, the pending plan is another one, no plan is pending, there is no plan text, or the plan file is outside `<config>/plans/` |
| `wsend.py <handle> "<text>"` / `--menu <n>` | Send one line (text, then a bare Enter) or a bare menu number. Refuses blank text and text starting with `--`, and multi-line or over 400 chars: for those use the answers file |
| `wwatch2.py [--follow] <minutes> <worker>...` | Block until READY (plan or question), PR (the worker's own `gh pr create`), IDLE, STUCK, NOTRANSCRIPT, DEAD (no live claude in the worktree; a reviewer session there hides it) or TIMEOUT. One-shot: run it in the background. `--follow`: one line per event, each once; run it under Monitor |
| `../babysit-prs/scripts/watch.py -R <repo> --pr <n>... --agent <id>...` | Durable watcher for PRs (merged, review, label, failed check, conflict) and herdr agents, one line per event, re-arms itself. Use it instead of any hand-written `seq`/`sleep` loop. Flags and rules: the babysit-prs skill, "Loop until clear". Invoke as `<home>/.claude/scripts/py -I <home>/.claude/skills/babysit-prs/scripts/watch.py ...` |
| `wplan.py <worker>` | Print the latest `ExitPlanMode` plan on stdout, and its `plan-sha` on stderr |
| `repo_facts.py <owner/repo[@branch]>...` | Live GitHub facts per repo (archived, merge methods, approvals, required checks, workflows), read-only, to compare with the profile's repo table |
| `fb.sh <handle> "<text>"` | Pick "Tell Claude what to change" on the plan menu and submit one short line. Reads the screen first and refuses, typing nothing, when no plan menu is up |
| `tread.sh <handle> [lines]` | Last lines of an Orca terminal: the rendered screen of a TUI, else its output. For what a worker did, prefer the transcript |
| `make-brief.py <run-dir> <task-key>` | Generate `.task-brief.md` from the run folder. A template: copy and adapt per project |

`<worker>` is the worktree's absolute path. The scripts derive the transcript dir the way Claude Code does: `${CLAUDE_CONFIG_DIR:-~/.claude}/projects/<path with every non-alphanumeric character replaced by "-">` (first 200 chars plus a hash suffix when longer). A transcript dir name, or a name relative to `$ORCA_WORKSPACES` (default `~/orca/workspaces`, sanitized the same way), is also accepted.

## Hard Rules

- **Never approve a plan you have not read.** Read it with `wplan.py`, check every answer you sent is folded in, then approve with `wlaunch.py code --sha <plan-sha>`, with the sha from that read. If it refuses because the plan changed, read the new plan before trying again. Never script "wait for the menu, then approve", and never pick "Yes" on the planner's menu: that starts coding on the planner's model and effort.
- **Long text never goes through the terminal.** `orca terminal send` truncates it. Write answers to `<worktree>/.orchestrator-answers.md` and send a one-line pointer.
- **Always `--terminal <h>`, never a positional handle**, also for `terminal read` and `terminal close` (Orca answers "Unknown command"). `wsend.py` and `wlaunch.py` already do.
- **Menus and prompts are typed differently.** A menu choice is the bare option number (no `--enter`). A free-text prompt is the full text without `--enter`, then a separate bare Enter. Read the menu on screen before choosing: the same number means different things on different menus.
- **Decide or park.** Approve what follows the task, the design, the recorded decisions or what the user already decided. Park and ask the user on a product fork, a security or supply-chain call, legal copy, or an unforced deviation from the task. Log every call made on the user's behalf in the run doc.
- **Never `--no-verify`**, for workers or yourself. A pre-existing hook failure gets a minimal, separately committed fix, or a question to the user.
- **Merge only what the profile lets the orchestrator merge.** The final merge to the base branch, and anything the profile reserves for the user, stays the user's.
- **Close only sessions you launched** or tool-launched read-only reviewers. The user's own sessions stay open.
- **Durable state goes in the docs folder**, never only in the scratchpad: ids, notes, mockups, the run log. A new session gets a new scratchpad.
- **Synthetic data only** in briefs, screenshots and test fixtures, when the project handles personal or health data.

## Decision Gates

| Condition | Action |
|---|---|
| Docs folder missing | Bootstrap mode |
| Docs folder present | Run mode |
| User says "deep", "hard task" or "more effort", for the run or for named workers | Pass `--deep` to both `wlaunch.py start` and `wlaunch.py code` for those workers, and note `deep` per worker in the run doc. Never choose it on your own: propose it |
| User says "burn quota" or "spare quota" | As above, plus a second independent review of each PR in a fresh session, before merging. Do not add work that was not already planned |
| A repo gets 2+ PRs for the story | The shape the profile names, stack or integration branch (see method §2) |
| A repo gets a single PR | It targets the base branch directly, no integration branch |
| A dependency is reviewed but not merged | Stack shape: branch the dependent from it, PR base is that branch. Integration shape: merge it in brief Step 0 (merge commit); PR base stays the integration branch |
| A dependency is neither reviewed nor merged | Wait; do not launch the dependent |
| New screen or sizeable UI change, and the profile enables design sign-off | Mockup and user sign-off before approving that worker's plan |
| Worker plan re-presented without your answers | Do not approve; point it at the answers file again |
| Question with a product, security, supply-chain or legal fork | Park it and ask the user |
| Repo-level gate that prompts for consent before commits is on | Stop before launching: workers stall at the prompt. Ask the user |

## Docs Folder Location

First match wins:

1. An explicit path argument.
2. `<root>/my-dev-things/orca-orchestration/` when `<root>/my-dev-things/` exists. `<root>` is `git rev-parse --show-toplevel` of the **session cwd**, or the cwd itself when it is not inside a git repo (a multi-repo workspace root). Do not use a product repo's root.
3. Otherwise ask the user for a path before creating anything.

Do not assume whether `my-dev-things/` is committed or gitignored.

## Execution Steps

### Bootstrap (folder missing)

1. Investigate: the repos in play and their remotes, default and base branches, branch-protection and merge-method rules, branch-name hooks and CI triggers, stack and test commands, how worktrees get dependencies and env files, the review tool, and the issue tracker's statuses and automations.
2. Ask the user, one question at a time, what code cannot tell: merge strategy per level, which merges the orchestrator may do, the tracker status flow and its automation quirks, who gets assigned, attribution policy, whether UI work needs design sign-off.
3. Write the folder from [references/docs-template.md](references/docs-template.md), show it, and wait for confirmation before the first run.

### Run (folder present)

1. Read the folder: the profile, `brief-rules/`, `gotchas.md`, and the latest run when resuming. Then run `repo_facts.py` on the repos the run touches and compare with the profile's repo table: fix the profile where it differs, and stop to ask the user when a repo is archived or missing.
2. Confirm the kickoff contract with the user (method §0), then follow [references/method.md](references/method.md): pre-flight, stack or integration branch, waves, optional design sign-off, launch, briefs, supervision loop, review and merge, verification and ship, cleanup.
3. Keep `runs/YYYY-MM-DD-<story>/README.md` current as you go: waves, workers, decisions made on the user's behalf, PRs, statuses.
4. Fold every new lesson into `gotchas.md` and, if a profile field was wrong or missing, the profile.

## Output Contract

Reply in the conversation language. While running: one short status line per event (worker, state, what you did). At the end: per worker, its PR and merge state; the integration PRs and ship order; the calls made on the user's behalf; what is left for the user; the run doc path and the lessons added.

## References

- [references/method.md](references/method.md): the procedure, phase by phase, and the generic gotchas table.
- [references/docs-template.md](references/docs-template.md): templates for the per-project docs folder.
- [scripts/make-brief.py](scripts/make-brief.py): brief generator template.

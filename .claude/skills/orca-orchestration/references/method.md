# Orchestration method

Placeholders in `<angle brackets>` come from the project profile (`README.md` in the docs folder) or the run. `$S` below means the scripts dir, invoked as the skill's Helper scripts section says: `<home>/.claude/scripts/py -I <home>/.claude/skills/orca-orchestration/scripts/<script>`.

## 0. Kickoff contract

Before any worktree exists, confirm these with the user (fill from the profile, ask only what is missing). Paste them into the run doc:

```text
Orchestrate the implementation of <story id> subtasks with the orca CLI.
- Workers: new Orca worktrees. A planner session in plan mode writes the plan; on approval a
  fresh coder session in auto mode implements it (models and efforts: `wlaunch.py`).
- Initial prompts go through <worktree>/.task-brief.md; the worker is told to read it.
  The brief asks the worker to open the PR when done.
- Plans: the orchestrator answers their questions; an approved plan is saved to
  <worktree>/.task-plan.md and handed to the coder (`wlaunch.py code`).
- Base: the base branch for single-PR repos. For a repo with 2+ PRs, <stack / integration
  branch> (§2).
  Stack: each PR's base is the branch below it; the stack merges into <base branch> in one
  pass once every PR is approved.
  Integration branch: children merge into it with merge commits; one final <squash> to
  <base branch> after the user validates.
- Review: <review tool>. Then the worker addresses the comments. Then <the orchestrator
  merges into the integration branch / the PR waits for the stack merge>.
- The orchestrator may merge: <reviewed children into the integration branch / nothing>.
  The user keeps: <final merge to base, infra merges, anything waiting on sign-off>.
```

## 1. Pre-flight

- **Consent gates.** Check any repo-level gate that prompts before commits (a review-mode tool, a commit hook asking for input) in every repo in play. If one is on, workers stall at its prompt: ask the user before launching.
- **CLI flags.** `claude --help | rg -e permission-mode -e effort` confirms `--model`, `--effort` and `--permission-mode plan|auto` still exist.
- **Orca repo setup.** `orca repo show --repo id:<id> --json` shows the worktree Setup Script (dependency install, env file) is still wired.
- **Git exclude for the brief and answers files**, in every repo in play. Worktrees share the common `.git`, so one entry covers them all:

  ```bash
  common=$(git -C <repo> rev-parse --path-format=absolute --git-common-dir)
  printf '%s\n' .task-brief.md .orchestrator-answers.md .task-plan.md >> "$common/info/exclude"
  ```

  Without `--path-format=absolute`, `rev-parse --git-common-dir` can return a relative `.git` that resolves against your cwd and lands in the wrong repo.
- **Permission rules** in the orchestrator's settings (`.claude/settings.local.json` of the session cwd), or the auto-mode classifier blocks plan approvals and watchers ("Create Unsafe Agents"):
  - `Bash(orca terminal send:*)`: approvals and answers.
  - `Bash(<home>/.claude/skills/orca-orchestration/scripts/fb.sh:*)`: answers to a plan. `fb.sh` is called directly, so neither the rule above nor the one below covers it.
  - `Bash(<home>/.claude/scripts/py -I <home>/.claude/skills/orca-orchestration/scripts/*)`: the watchers, literally the invocation you will use.
  - `Bash(<home>/.claude/scripts/py -I <home>/.claude/skills/babysit-prs/scripts/watch.py *)`: the PR and agent watcher, a different skill directory, so the rule above does not cover it.
  - `Bash(gh pr merge:*)`: only if integration merges should run unattended.
- **Unregistered repo.** `orca repo add --path <repo>` first. Its first Claude session shows a folder-trust prompt: answer Down then Enter (`--text $'\x1b[B'`, then a bare Enter).
- `git fetch` every repo before branching anything.

## 2. Stack or integration branch (only for a repo with 2+ PRs)

The profile names the shape. When it does not, choose by who merges:

| Choose | When |
|---|---|
| **Stack** | A person reviews and merges every PR into the base anyway (a client repo, a reviewer outside the run), and the PRs form a chain |
| **Integration branch** | The orchestrator may merge reviewed children unattended, or the story has parallel lanes the user validates together before anything reaches the base |

With the stack shape, PRs that do not depend on each other skip the stack and target the base branch in parallel: a stack is a line, so stacking them makes one slow review block the rest.

### Stack

- Each dependent worker's worktree is created from the branch below it (`--base origin/<branch-below>`), and its PR's base is that branch. The diff then shows only that PR's change.
- Once two PRs exist, link them, bottom to top: `gh stack link <pr> <pr>...`. It needs no local stack state, so it works with one worktree per worker. Add later PRs the same way.
- A lower PR that changes after an upper one exists leaves the upper branches behind. From a spare checkout, `gh stack checkout <stack-number>` brings the stack down and `gh stack sync` does the cascading rebase and force-pushes (`--force-with-lease`). Run it only while the workers above are idle with nothing unpushed, then have each reset its worktree to its remote branch. A rebase rewrites the SHAs a live worker has checked out, so never run it under a worker that is mid-task.
- Nothing merges until every PR is approved. Then `gh stack merge` merges the stack into the base in one all-or-nothing operation; GitHub checks the branch rules when it runs. This merge is the user's unless the profile delegates it.
- No run has used this shape yet (written 3 Dec 2026 from `gh stack` v0.3.0's help). Fold what the first one teaches into the gotchas table.
- Stacked PRs are a GitHub preview. If the org does not have them, keep the same branch layout without the link and merge bottom-up, one PR at a time: GitHub retargets the next PR when the merged branch is deleted. Check the retargeted diff before merging it.

### Integration branch

- Create it from the fetched remote base, never a local branch, **through the API, not `git push`**:

  ```bash
  gh api repos/<owner>/<repo>/git/refs -f ref=refs/heads/<integration> -f sha=$(git -C <repo> rev-parse origin/<base>)
  ```

  A push from a main checkout runs pre-push hooks against its possibly stale dependencies and can fail even though the ref equals the base.
- Name it per the profile's branch rule (issue automations often parse the ticket id from the branch name).
- Its PR to the base can only open once it has a commit (GitHub refuses a zero-commit PR). Open it as a draft after the first child merges. Its body lists "Merged so far" (update it on every merge) and the **ship order** across repos. A change that alters a wire contract forces both sides to ship in the same window, overriding the usual backend-first order.
- Doctrine (why this shape works):
  - Child → integration: **merge commit**, never squash. The original SHAs survive, so anything stacked on a child shares real ancestry with the integration branch.
  - Integration → base: **squash once**, at the very end, if the profile says so.
  - Every child PR's base is the integration branch, even when its git ancestry is stacked on a sibling: no PR depends on another child's branch surviving.
  - Never delete a branch that is still the base of an open PR: GitHub closes that PR. Retarget first.

## 3. Waves

- Derive waves from the tracker's task dependencies. With the stack shape, a dependent task branches from the branch below it and an independent task from the base; the rest of this section is the integration-branch shape. Parallel lanes off the integration branch are fine. A dependent task branches from the integration branch **after its dependencies merged there**, never from a sibling branch, unless it stacks (below).
- A consumer task (e.g. front end) of an API built in the same wave: start both, have the consumer state its "Assumed contract" in its plan, and reconcile it against the producer's plan before approving either. The drift happens every time.
- **Stacking on a reviewed but unmerged sibling.** Waiting for every merge stalls the waves. The dependent brief gets a Step 0 `git merge --no-ff origin/<sibling>` (merge commit, never rebase); its PR base stays the integration branch. Consequences:
  - Until the sibling merges, the stacked PR's diff includes the sibling's commits. Review it after the sibling merges, or pass the sibling as the review tool's diff base.
  - If the sibling gets more commits before it merges, the stacked branch has **two merge bases** with the integration branch and GitHub keeps showing the sibling's changes after it merges. Have the worker merge the integration branch before review. `git diff <integration> <branch>` (two dots) shows the real delta.
  - A textual `git merge-tree` check is not enough before merging a child built without its latest siblings, especially when children targeting the integration branch get no CI. Have the worker merge the integration branch and run lint, type-check and tests, then merge.

## 4. Design sign-off (optional, UI work)

When the profile enables it, a new screen or sizeable UI change (not copy, spacing or a single control) gets a mockup and the user's sign-off **before** the UI worker's plan is approved.

- Build it with the Artifact tool's Design type: one canvas, desktop (1440×900) and mobile (390×844) artboards per screen and state.
- Match the app: the profile's font and design-token paths; expose a themable brand color as a tweak if the app themes per tenant.
- It can run in parallel with the workers' planning: launch them, build the mockup while they investigate, hold the UI plan's approval.
- The user comments on the canvas. Apply each comment, resolve the thread, and copy every resulting decision into that worker's `.orchestrator-answers.md` in words.
- **Hand the worker the mockup source, not a description.** It cannot open a private artifact, and workers given written descriptions shipped visibly drifted UI.
  - Copy the signed-off artboard files into the docs folder (`runs/<run>/mockup-v<n>/`); the scratchpad dies with the session.
  - Point the brief at that absolute path. Do not copy them into the worktree: formatters and hooks may scan untracked files even when excluded.
  - The brief says the mockup is the source of truth for layout, icons, tags, button variant and position, and copy (verbatim), and to map colors to design tokens, never raw hex.
- Put the artifact link in the PR body for the reviewer.

## 5. Launch one worker

```bash
<home>/.claude/scripts/py -I <home>/.claude/skills/orca-orchestration/scripts/wlaunch.py create --repo id:<repoId> \
  --name <worktree-name> --base origin/<integration-or-base> --branch <branch> --comment "<task id> planning"
<home>/.claude/scripts/py -I <run-dir>/make-brief.py <run-dir> <task-key>
<home>/.claude/scripts/py -I <home>/.claude/skills/orca-orchestration/scripts/wlaunch.py start <worktree> --title <task-id>-claude
```

`create` prints `{worktree, branch}`, `start` prints `{worktree, handle}`: record both in the run's `ids.json`. `start` fails if `.task-brief.md` is missing, sends the prompt only once the terminal preview shows "plan mode on", presses Enter once if the command is still typed at the shell prompt (slow nvm hook), and otherwise fails with the terminal left open.

- Always pass `--repo`. From a workspace cwd, Orca would otherwise infer the workspace repo.
- `--agent claude` cannot forward arguments, hence `terminal create --command` and the wait for plan mode.
- Before `wlaunch.py start` (it sends the brief prompt), wait for `<worktree>/.bootstrap-status` to read `OK` (Orca runs the Setup Script in the background). `FAILED`, or no file after a few minutes: read `<worktree>/.bootstrap.log`, fix, re-run the setup script. A setup script pasted into Orca before `record_bootstrap_status` existed never writes the file: re-paste the updated script, and until then check the result directly (env file, deps, `docker ps`).
- `--branch` names the branch at creation (Orca adds no `<user>/` prefix), so it never exists remotely under a name without the task id.
- The prompt is one line, at most 400 chars. The default (read the brief, plan with Open questions, wait for approval) lives in `wlaunch.py`; `--prompt` overrides it.
- Later one-liners go through `wsend.py <handle> "<text>"`: text without `--enter`, then a separate bare Enter (Orca refuses an empty `--text`).
- Move the task (and the parent story, if it is the first) to the profile's in-progress status yourself. Tracker automations keyed on branch creation only fire at the worker's first push.

## 6. The brief (`.task-brief.md`)

**Generate it from a script**, never by hand: copy `scripts/make-brief.py` into the run folder and adapt it. Keep task ids in the run's `ids.json`. Sections:

- Role and loop: plan mode, plan with an **Open questions** section, no code before approval, the answers-file protocol, then commit, push, PR, reply with the URL.
- **Read first:** the workspace or project `CLAUDE.md` by absolute path. Worktrees live outside the workspace, so it is not auto-loaded. Plus any product-context files the profile lists.
- The task body and the parent story body, verbatim. A worker may not be able to resolve tracker references from its worktree, so give it everything.
- **Baseline:** "this branch = `<integration>` + these merged siblings". Paths and names in the task are leads to confirm: tasks drafted before sibling work landed carry stale names, so list renames in the notes.
- **Ownership between parallel siblings:** which sibling owns which shared file, and which names a sibling took that must not be reused.
- Step 0 merges for stacked tasks.
- Hard git and PR rules: branch already set, PR base, title format, tracker link format, attribution policy, never `--no-verify`, `git status` before commit, never commit the brief or answers file.
- Per-repo rules from the profile (`brief-rules/<repo>.md`): stack and test commands, pre-push setup (e.g. raised tool timeouts), migrations, which tests are required or exempt, the API contract to paste verbatim into a consumer's brief, the mockup path.

## 7. Supervision loop

- **Do not trust `tui-idle`.** It fires when a worker waits on its own subagents.
- Watch PRs (and any herdr agents) with `babysit-prs/scripts/watch.py`, in the background, never a hand-written polling loop. Workers stay on the transcript-based `wwatch2.py`. For the `run_in_background` pattern use `--exit-on-first-event --state <docs-folder>/watch.json` and restart it after each event. `idle` is an event there, not completion: pass `--until` for what actually finishes a PR (`merged`, `review`, `label:reviewed`, ...).
- Read state from the transcript: `wstat.py <worktree>` (pending tool, last text); `wwatch2.py <minutes> <worktree>...` in the background (`run_in_background`), one per group of workers. It exits on the first event. For one process that keeps reporting, run `wwatch2.py --follow --pidfile <file> <minutes> <worktree>...` under the Monitor tool (a background Bash only notifies on exit): one flushed line per event, each once, stopped with `kill "$(cat <file>)"`. Monitor caps at 30 min: re-arm on expiry.
  - PR means the worker's own `gh pr create` printed a URL. A PR URL in a reviewer's text or a `pr-link` row does not count.
  - DEAD means no live claude process has the worktree as cwd (an Orca restart kills the workers; their transcripts show nothing). Relaunch with `claude --resume`. A reviewer session in the same worktree hides it: check `orca terminal list` when a worker stays silent.
  - A pending `Bash` gets 15 min before STUCK: almost always a long suite or hook run.
  - A parent waiting on its writer subagent counts the subagent's transcript (`<session>/subagents/*.jsonl`) as activity. Workers delegating implementation to a subagent is expected.
  - A plan or question already pending when the watcher starts is reported only after a grace period (`WWATCH_GRACE_SECS`, default 90s), so a watcher started right after an approval does not report the still-pending plan. A new plan is reported at once.
  - Permission prompts do not show in the transcript: a STUCK on an MCP tool usually is one. Read the screen.
- **Plan ready** (pending `ExitPlanMode`): read it with `wplan.py`, which prints the plan and then its `plan-sha` (on stderr).
  - To answer, put the answers in `<worktree>/.orchestrator-answers.md`, then `fb.sh <handle> "Read .orchestrator-answers.md, fold it into the plan and re-present it"`. It reads the screen, picks the plan menu's "Tell Claude what to change" option and submits the line, or refuses when no plan menu is up. Do not send the line with `wsend.py` while the menu is open: it would not pick the option. Keep shell-quoted texts free of apostrophes.
  - When the plan comes back, read the whole new plan with `wplan.py` again (its `plan-sha` changed) and check it contains the answers. Then approve with `wlaunch.py code <worktree> --title <task-id>-code --planner <planner handle> --sha <plan-sha>`. `code` saves the text `wplan.py` prints, and refuses, starting nothing, when there is none, when `--sha` is missing, or when the pending plan is not the one you read. A plan file outside `<config>/plans/` (the `plansDirectory` setting) is refused by both. Record the coder's handle in `ids.json`; later messages and menus go to it. Never pick "Yes" on the planner's menu.
  - Why two sessions: `opusplan` runs both phases at one effort, so the coder could not get a higher effort than the planner. The coder also starts with a small context instead of everything the planner read. The plan must therefore stand on its own: files, steps, decisions and the answers, not "as discussed".
  - The watchers follow the newest transcript in the worktree, so after `code` they report on the coder.
- **Question** (pending `AskUserQuestion`): send the option number, then a follow-up message with any constraints.
- **Permission prompt** for a tool you allow: read the last screen lines, then send the option that allows it. Never answer with a keyword loop: a plan text that mentions the tool would get the same keystroke, and on the plan menu that number means something else. Tools that prompt on every call need an answer every time.
- **Network drop** (`ENOTFOUND` on the worker screen): check the API host is reachable, then tell the worker to continue where it left off. The same outage makes review models "fail".
- **Long hook or suite killed by a tool timeout** on push: raise the timeout at the tool's global config inside the container or environment, never by editing the project's config or skipping hooks.
- **Sessions you did not launch** in a worktree (a tool's read-only PR reviewers, another agent's tab): take their findings into one review comment, then close them with `orca terminal close --terminal <h> --tab`. The user's own sessions stay open.
- **Pre-existing hook failure:** the worker asks. Allow a minimal, separately committed fix of the broken check, never `--no-verify`. Check whether the base already fixed it; that makes the workaround redundant later and may need a revert.
- **A worker cannot write a protected file** (env files under a deny rule): its auto-mode classifier cannot see an approval given in the orchestrator's chat. The orchestrator writes the file in the worktree and tells the worker in a typed message.

## 8. PR, review, address, merge

1. **Check the PR:** base, title format, tracker link format, attribution policy (workers still append attribution footers; strip them with `gh pr edit --body-file`).
2. Move the task to the profile's PR status.
3. **Review** with the profile's review tool and diff-base argument for stacked PRs.
   - First `gh pr view <n> --json isDraft -q .isDraft`. A stacked PR is often opened as a draft, and the review skill stops on a draft: mark it ready with `gh pr ready <n>` first.
   - Trust a review only if it has a verdict; an empty run is not "no issues".
   - Check the posted reviews (`gh api repos/<owner>/<repo>/pulls/<n>/reviews`) against the tool's output. If a review is void, say so in a PR comment so nobody reads it as approval.
   - If every model returns zero findings on a large PR, say so; do not silently substitute another review.
4. **Address:** tell the worker to run the comment-addressing pass. Review models often claim something is missing or broken when it is not; the worker verifies and declines with evidence.
5. **Merge** (integration-branch shape; in a stack the PR waits for the stack merge in §9) into the integration branch once every thread has a reply: `gh pr merge <n> --merge`. Count the threads yourself; a worker's "declined N, fixed M" summary may not add up. For a child built without its latest siblings, run §3's merge-and-check first.
6. **Tracker statuses:** apply the profile's rules. Automations that move tasks on any merge (even into an integration branch) need a reset, and may fire again minutes later: reset right after the merge, then sweep every task and story once more before reporting.
7. **Stop that worker's per-worktree stack** right after its PR merges (profile command; reversible). Idle stacks eat CPU and memory while other workers run suites. Keep the main checkout's stack for the final pass.
8. **Worker gone** (a session restart kills its process): small follow-ups can be done by the orchestrator in a spare worktree, on a new branch off the integration branch.

## 9. Verification and ship

Stack shape: in steps 1 and 3 read "integration branch" as the top branch of the stack, which holds every PR's change; step 3 is `gh stack sync`, and step 5 is `gh stack merge` once every PR is approved.

1. **Run it locally** on the main checkouts, switched to the integration branches, with the profile's install, migrate and dev commands. The first full pre-push from a main checkout can surface env-dependent tests that fresh worktrees never hit.
2. **Screenshots** of the result go into the docs location the profile names.
3. **Keep integration branches current:** merge the base into them with a merge commit (a forced rebase also works; then verify the feature diff is identical).
4. **Project-specific pre-ship steps** from the profile (regenerated code, docblocks, lockfiles), committing only what this feature changed.
5. **Ship:** take the integration PRs out of draft (often the first CI run over the whole feature), rewrite their bodies as a feature summary (it becomes the squash description), merge in the ship order (the user's call unless the profile delegates it), and check every task reached the profile's post-merge status; move by hand any the automation missed.
6. **Close out:** run the profile's close-out steps (decision capture, docs), then switch the main checkouts back to the base branch.

## 10. Cleanup

- Close every terminal you opened (`orca terminal close --terminal <h>`), remove each worktree once its PR merged, stop the per-worktree stacks, and delete local branches that merged.
- Leave the run doc with the final state and fold lessons into `gotchas.md`.

## Gotchas (generic, all hit live)

| Symptom | Cause | Fix |
|---|---|---|
| Integration branch push fails in pre-push | Main checkout dependencies stale | Create the ref with `gh api .../git/refs` |
| `Missing value for --text` | Orca refuses an empty `--text`, and one starting with `--` | A bare Enter is `--enter` with no `--text` |
| Watcher fires, worker still busy | `tui-idle` counts waiting on subagents | Transcript-based `wwatch2.py` |
| Watcher reports READY right after an approval | The approved plan's tool result is not written yet | Grace period for a plan already pending at start (`WWATCH_GRACE_SECS`) |
| `wwatch2.py` crashed with `max() iterable argument is empty` | Started before the worker wrote its first transcript | Fixed: it waits, and reports `NOTRANSCRIPT` after the idle limit; `wstat.py` exits 2 |
| Plan approval or watcher denied ("Create Unsafe Agents") | The auto-mode classifier | Permission rules in pre-flight, matching the literal invocation |
| A menu number sent with `--enter` is rejected (`agent_prompt_blocked`, seen on Orca 1.4.207) | Menus take the bare keystroke | Send menu choices as a bare number, no `--enter` |
| Worker received only the tail of a message | Long `orca terminal send` text is truncated | `.orchestrator-answers.md` plus a one-line pointer |
| Text after the prompt marker "looks sent" | It is Claude Code's grey prompt suggestion, not a draft; a bare Enter does nothing | Always type the full message with `--text`, then a separate Enter |
| "No issues found" with no real review | A review model spent its turn on rejected tool calls | Require a verdict marker; read the raw output |
| A review slot "succeeded" but nothing is posted | One finding anchored outside the diff (GitHub 422) | Post unanchorable findings in the review body |
| Every review model "fails" at once | Expired credential, renamed models, or a network outage | Test one model by hand, refresh credentials or model names |
| A stacked PR shows the sibling's files | Unmerged sibling, or two merge bases | Review after the sibling merges; worker merges the integration branch |
| Worktree type-check: module not found | The base added a dependency after a merge | Install dependencies in that worktree |
| Worktree misses a new env key | Env file was created before `.env.example` gained the key | Re-run the worktree bootstrap after merging the base |
| Scratchpad files vanish | New session, new scratchpad | Keep durable things in the docs folder |
| Shipped UI drifts from the signed-off mockup | Worker got the design as a written description | Point the brief at the saved mockup files |
| Worker cannot edit a protected file even after the user approves | Its classifier cannot see approvals given to the orchestrator | The orchestrator writes it; the worker commits it |
| `wstat.py` shows another session's state | The scripts read the newest transcript in the worktree's project dir; a second session there (a tool's reviewer, the user's own) shares it | Check the `file:` line of `wstat.py`; read the right `.jsonl` by hand while the other session is active |
| Task status flips after an integration merge, and again after a reset | Tracker automation fires on any merge, with a delay | Reset, then sweep all tasks once more before reporting |
| `Unknown command: terminal send term_...` (also `read`, `close`) | The handle was passed positionally | Always `--terminal <h>`; `wsend.py` and `wlaunch.py` do |
| `orca terminal create --command` leaves the command typed at the shell prompt, no TUI | The shell's nvm hook is slow when the command arrives | `wlaunch.py start` presses Enter once when it sees the command at the prompt; by hand, send a bare Enter |
| The review stops with "NOT ELIGIBLE ... is a draft" | A stacked PR was opened as a draft | `gh pr view <n> --json isDraft`, then `gh pr ready <n>` before the review |
| Coder re-plans or asks what was decided | The plan leaned on the planner's context | Ask the planner for a self-contained plan before `wlaunch.py code`; point the coder at `.orchestrator-answers.md` |
| Worker silent after an Orca restart | Orca killed its process; the transcript ends like an idle turn | `wwatch2.py` reports DEAD (process table); relaunch with `claude --resume` |

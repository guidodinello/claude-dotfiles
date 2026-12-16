---
name: in-worktree
description: 'Trigger: run a skill in a worktree, isolate this, on the side, run it on the PR branch, work in parallel without touching my working tree; spawn a herdr worker, hand implementation to a new herdr agent, start an implementer session in herdr. Runs another skill in an isolated git worktree (fresh or PR branch), optionally seeded with a local file; spawn_worker.py starts a herdr worker session in its own worktree.'
---

# In Worktree

Composes isolation with any other skill: set up a git worktree, switch the
session into it, then run the target skill there. The target skill is
unmodified — it just operates on whatever the current working directory is.

The session stays in the worktree when it finishes, since the point is to
hand that terminal a worktree of its own to keep working in. Tear it down
afterwards with `scripts/teardown.py` (see [Teardown](#teardown)).

## Invocation

```
/in-worktree [--pr <n> | --branch <name>] [--name <branch>] [--seed <path>] [--deps <dir>]… /<skill> [skill args…]
```

- `--deps <dir>` → repeatable. Node dependencies (`node_modules`) are only set up for lockfile directories the task needs: in PR/branch mode, those the branch diff touches; in fresh mode, only those named by `--deps` (e.g. `--deps frontend/web`). A backend-only task therefore gets no `frontend/web/node_modules`. See [Dependencies](#dependencies-lockfile-driven).

- No flags → **fresh mode**: new branch off `origin/<default-branch>` (resolved by `EnterWorktree` itself — see Step 2).
- `--pr <n>` → **PR mode**: worktree checks out PR `<n>`'s existing head branch.
- `--branch <name>` → **branch mode**: worktree checks out branch `<name>` (must already exist on the remote or locally).
- `--name <branch>` → only used in fresh mode, to name the new branch. Ignored (and ignorable) in PR/branch mode, since the branch name there comes from the PR/`--branch`.
- `--seed <path>` → after the worktree is created, copy this one file (path relative to `ORIGIN_CWD`) into the worktree at the same relative path, before running the inner skill. For uncommitted local state a fresh worktree cut from the default branch wouldn't otherwise have — e.g. a PDR approved locally but not yet pushed. Only meaningful in fresh mode; ignored in PR/branch mode (those checkouts already have everything committed to the branch).
- Everything from the first `/<skill>` token onward is passed through untouched — this skill does not parse or understand the inner skill's own arguments.

`--pr` and `--branch` are mutually exclusive. If both are given, stop and ask the user which they meant.

## Step 0 — Preflight

Record the current checkout's absolute path **before** switching anywhere — this is where the inner skill's instructions will be read from, regardless of which worktree ends up as the working directory:

```bash
ORIGIN_CWD=$(pwd)
```

Confirm the repo is clean enough to reason about and fetch latest refs:

```bash
git fetch origin
```

Do NOT require the current working tree to be clean — this skill doesn't touch the current checkout at all, it only reads from `origin` and creates a new worktree.

## Step 1 — Resolve the target skill and args

Split the invocation at the first token starting with `/`. Everything before it is this skill's own flags; everything from that token on (minus the leading `/`) is `INNER_SKILL` and `INNER_ARGS`.

If no `/<skill>` token is found, stop and tell the user what to invoke, e.g. `/in-worktree --pr 123 /address-pr-comments`.

Confirm the target exists, using `ORIGIN_CWD` explicitly — **not** a bare relative path — since by Step 3 the working directory will have moved to the worktree, and a relative `.claude/skills/...` would then resolve against the wrong tree:

```bash
test -f "${ORIGIN_CWD}/.claude/skills/${INNER_SKILL}/SKILL.md" || echo "ERROR: no such skill: ${INNER_SKILL}"
```

## Step 2 — Set up the worktree

All worktrees land under `.claude/worktrees/`, consistent with the rest of the repo.

### Fresh mode (default)

```
EnterWorktree name=<--name value, or a short descriptive name if omitted>
```

This is the native tool: with the default `worktree.baseRef: fresh` setting, it creates the worktree on a **new branch off `origin/<default-branch>`**, resolving the default branch dynamically rather than hardcoding it, and switches the session into it. Confirm the branch it created:

```bash
git branch --show-current
```

### PR mode (`--pr <n>`)

```bash
BRANCH=$(gh pr view <n> --json headRefName -q .headRefName)
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
```

Cross-fork PRs (head repo ≠ `${REPO}`) are out of scope for this skill — stop and tell the user to use `gh pr checkout` manually in that case.

Check whether another worktree already has this branch checked out (the multi-terminal collision case):

```bash
git worktree list | grep -F "[${BRANCH}]"
```

If found, stop and tell the user which path already has it — do not create a second checkout of the same branch.

Otherwise, create the worktree with a **tracking upstream**, so a later bare `git push` from inside it lands correctly:

```bash
WORKTREE_PATH=".claude/worktrees/pr-<n>-${BRANCH##*/}"
git worktree add --track -b "${BRANCH}" "${WORKTREE_PATH}" "origin/${BRANCH}"
```

If `git worktree add` fails because the local branch `${BRANCH}` already exists (e.g. left over from a previous session), use instead:

```bash
git worktree add "${WORKTREE_PATH}" "${BRANCH}"
```

Then switch the session in:

```
EnterWorktree path="${WORKTREE_PATH}"
```

### Branch mode (`--branch <name>`)

Same as PR mode, but skip the `gh pr view` lookup — use `<name>` directly as `${BRANCH}` and derive `WORKTREE_PATH=".claude/worktrees/${BRANCH}"`.

### Seeding (`--seed <path>`, fresh mode only)

The worktree is now the working directory. Copy the seed file in from `ORIGIN_CWD`, preserving its relative path:

```bash
SEED_REL=$(realpath --relative-to "${ORIGIN_CWD}" "${ORIGIN_CWD}/<path>")
dest="./${SEED_REL}"
mkdir -p "$(dirname "$dest")"
cp "${ORIGIN_CWD}/${SEED_REL}" "$dest"
```

Copy **only the one file named by `--seed`** — never the whole directory it lives in (e.g. don't also copy a README index alongside it). If the inner skill needs to update sibling files (like an index), it should do so inside the worktree itself once it's running there.

### Dependencies (lockfile-driven)

Make sure dependency trees are usable before any inner skill runs typecheck, lint or tests. Detect them from the lockfiles instead of hard-coding paths: for an npm or yarn lockfile, symlink `node_modules` from `ORIGIN_CWD` when the lockfile is byte-identical there (instant, and an identical lockfile guarantees identical resolved deps), otherwise install fresh. pnpm and uv always install fresh, because both hardlink from a shared store (a warm `pnpm install` takes about a second) and a link would be harmful: pnpm 10+ installs on its own before `pnpm run`/`exec` when the lockfile changed, which through a link writes into the origin's tree; and `uv sync` installs the project in editable mode, so a linked `.venv` imports the origin's sources and tests the wrong code.

Two guards keep this cheap on a small disk:

- **Node dependencies are opt-in per lockfile directory.** `NODE_DIRS` is the newline-separated list of paths the task touches: the `--deps` values in fresh mode, or the files in `git diff --name-only "origin/<default>...HEAD"` in PR/branch mode. Any other Node lockfile directory is skipped with a log line. `uv.lock` is not gated by `NODE_DIRS` (uv hardlinks from its cache), but it is subject to the free-disk guard below.
- **A real install needs free disk.** Below `MIN_FREE_GB` (default 5) the install is skipped with a warning. Never push with `SKIP=` to get past a hook that needs the missing dependencies; free space or set the dependencies up, then push.

Before the loop, set `NODE_DIRS` to one path per line: fresh mode → the `--deps` values, one per line (e.g. `NODE_DIRS=$(printf '%s\n' frontend/web)`); PR/branch mode → `NODE_DIRS=$(git diff --name-only "origin/<default>...HEAD")`. A Node lockfile directory is set up when any listed path equals it or lies under it. The block is plain POSIX plus `<<<` and `< <(…)`, so it runs unchanged in bash and zsh (zsh does not word-split unquoted variables, so it iterates lines, never `for p in $VAR`).

```bash
NODE_DIRS="${NODE_DIRS:-}"          # e.g. "frontend/web"; empty = no Node deps
MIN_FREE_GB="${MIN_FREE_GB:-5}"
while IFS= read -r lock; do
  dir=$(dirname "$lock"); name=$(basename "$lock")
  case "$name" in
    pnpm-lock.yaml)    dep=node_modules; node=1; link=0; install="pnpm install --frozen-lockfile --prefer-offline" ;;
    package-lock.json) dep=node_modules; node=1; link=1; install="npm ci --prefer-offline" ;;
    yarn.lock)         dep=node_modules; node=1; link=1; install="yarn install --frozen-lockfile --prefer-offline" ;;
    uv.lock)           dep=.venv;        node=0; link=0; install="uv sync --frozen" ;;
    *) continue ;;  # unknown lockfile: leave it to the inner skill
  esac
  if [ "$node" = 1 ]; then
    needs=0
    while IFS= read -r p; do
      [ -n "$p" ] || continue
      if [ "$dir" = . ]; then needs=1; else case "$p" in "$dir"|"$dir"/*) needs=1 ;; esac; fi
    done <<< "$NODE_DIRS"
    [ "$needs" = 1 ] || { echo "skipped $dir: task does not touch it (set NODE_DIRS=$dir to set it up)"; continue; }
  fi
  # skip when present, except a symlink that link=0 must replace (linked by an older version of this block)
  if [ -e "$dir/$dep" ] && ! { [ -L "$dir/$dep" ] && [ "$link" = 0 ]; }; then continue; fi
  if [ "$link" = 1 ] && cmp -s "${ORIGIN_CWD}/$lock" "$lock" && [ -d "${ORIGIN_CWD}/$dir/$dep" ]; then
    ln -s "${ORIGIN_CWD}/$dir/$dep" "$dir/$dep"
  else
    free_gb=$(( $(df -Pk "$dir" | awk 'NR==2 {print $4}') / 1048576 ))
    if [ "$free_gb" -lt "$MIN_FREE_GB" ]; then
      echo "WARNING: only ${free_gb} GB free (< ${MIN_FREE_GB}); skipped install in $dir"; continue
    fi
    [ -L "$dir/$dep" ] && rm "$dir/$dep"   # stale legacy link, removed only once an install will run
    (cd "$dir" && eval "$install")   # eval: zsh would not split $install into words
  fi
done < <(git ls-files '*pnpm-lock.yaml' '*package-lock.json' '*yarn.lock' '*uv.lock')
```

pnpm already hardlinks from its shared store (`pnpm store path`), so `du` on a worktree's `node_modules` overstates its real cost; the expensive part is the install run itself, which is why it is gated above.

A symlinked npm/yarn `node_modules` is shared with the origin checkout: don't run an install inside the worktree for it without first replacing the symlink with a real directory. Teardown unlinks these symlinks and never touches the origin's directory.

### Per-repo setup hook (`.claude/skills/in-worktree/scripts/bootstrap-worktree.sh`)

A repo that needs more than dependencies in a fresh worktree (a test database, ports of its own) ships `.claude/skills/in-worktree/scripts/bootstrap-worktree.sh` and its counterpart `.claude/skills/in-worktree/scripts/teardown-worktree.sh`. If the repo has the setup script, run it with the **absolute** worktree path once the worktree exists, and before any agent starts in it:

```bash
git worktree add … <abs-worktree>                                   # 1. create (or EnterWorktree)
bash <repo>/.claude/skills/in-worktree/scripts/bootstrap-worktree.sh <abs-worktree>   # 2. set up
herdr workspace create --cwd <abs-worktree> …; herdr agent start …  # 3. start the agent
```

herdr has no "Setup Script" field (Orca does), so the order above is the caller's job: the spawning orchestrator (use [`scripts/spawn_worker.py`](#spawning-a-worker-session), which runs all three steps unless told to skip the setup script), or this skill in Step 2. Stop and report if the script fails; do not start the agent on a half-set-up worktree. The setup script must be idempotent and must refuse the main checkout. The teardown script must be idempotent too: rerunning `teardown.py` after a failed removal runs it again.

The matching teardown runs from `teardown.py`, before it removes the worktree (see [Teardown](#teardown)). What the pair sets up, and how to use it, is documented in the script headers and the repo's own docs.

## Step 3 — Run the inner skill

Read `"${ORIGIN_CWD}/.claude/skills/${INNER_SKILL}/SKILL.md"` in full — **from `ORIGIN_CWD`, not the worktree** — and follow its instructions, treating `INNER_ARGS` as that skill's own invocation arguments.

This split matters: the skill's *instructions* come from the checkout the user is actually working in (so a skill edited but not yet committed, or simply not yet present on `origin/main` / an older PR branch, still runs correctly). Only the skill's *target data* — the code it reads, edits, greps, and commits — should come from the worktree, because the working directory is now the worktree and every bare `git`, `gh`, `Read`, and `Edit` the inner skill performs during execution is scoped to it automatically. Reading the instructions from the worktree instead would silently run a stale or missing version of the skill whenever the worktree's `.claude/skills/` differs from the checkout's.

## Step 4 — Report

After the inner skill finishes, report:

- The worktree path and branch the session is now in.
- That the session has been left inside the worktree (not returned to the original checkout) — this terminal now owns that worktree for further work.
- The cleanup command for when the user is fully done with this line of work, to run from the main checkout (see [Teardown](#teardown)):

  ```bash
  <skill-dir>/../../scripts/py -I <skill-dir>/scripts/teardown.py <path> --label <herdr-label>
  ```

## Teardown

`scripts/teardown.py WORKTREE [--label LABEL] [--force] [--dry-run]` (stdlib Python, run with `<skill-dir>/../../scripts/py -I`; path relative to this skill's directory). Run it from the main checkout or the orchestrator, never from inside the worktree or from the herdr workspace being closed. Start with `--dry-run` to see the plan.

**Not `herdr worktree remove`.** Worktrees from this skill and `spawn_worker.py` are plain `git worktree add` checkouts, so herdr refuses them ("not a Herdr-managed worktree checkout"). Use `teardown.py`.

**`herdr workspace close` takes a workspace id, not a label.** Closing by label fails silently. The script resolves the id from the label and verifies the close.

If the repo ships `.claude/skills/in-worktree/scripts/teardown-worktree.sh`, `teardown.py` runs it before removing the worktree; the lookup, the position in the action order, the no-`--label` caveat and the recovery if the removal fails are owned by the docstring (step 1b). Read the hook's logged output: a hook that could not clean up leaves the resources behind and has to be re-run by hand.

The script's docstring (`<skill-dir>/../../scripts/py -I <skill-dir>/scripts/teardown.py --help`) owns the refusals, the order of actions, `--force` and the exit codes. Two things worth knowing here: the local branch is deleted only when its PR is merged, and `--force` skips the uncommitted-changes and busy-agent checks, so use it only when that is intended. Tests: `<skill-dir>/../../scripts/py -I <skill-dir>/scripts/test_teardown.py`.

## Spawning a worker session

To hand a task to a separate implementer session in herdr, as opposed to running a skill in this one, use `scripts/spawn_worker.py`:

```bash
<skill-dir>/../../scripts/py -I <skill-dir>/scripts/spawn_worker.py <slug> --brief <file>
```

It does not wait: an idle pane is not a finished task, so follow the PR the worker opens with `babysit-prs`'s `watch.py`. It prints the teardown command, also on failure. `--help` owns the steps, refusals, options, defaults and exit codes. Tests: `<skill-dir>/../../scripts/py -I <skill-dir>/scripts/test_spawn_worker.py`.

### Plan gate

Pass `--permission-mode plan` unless the brief is detailed enough to code without a review (exact scope, the decisions already made, a done-when list). The worker then plans and stops; `watch.py` prints `AGENT <slug> working->blocked`. Then:

1. `scripts/worker_plan.py show <slug>`: read the whole plan. It prints a `plan-sha`.
2. Either `scripts/worker_plan.py revise <slug> --sha <sha> '<one line>'` (or `--file` for longer feedback): the worker re-plans and blocks again, with a new sha, so go back to step 1.
3. Or `scripts/worker_plan.py approve <slug> --sha <sha>`: the worker codes that plan in auto mode.

Decide or park, as in any review: approve what follows the brief and the decisions already made; ask the user before approving a product, security or supply-chain fork. Run them with `<skill-dir>/../../scripts/py -I`. The docstring owns the refusals (not at the plan menu, sha mismatch) and the exit codes. Tests: `test_worker_plan.py`.

### Project gotchas

A repo can keep worker lessons in `.claude/skills/in-worktree/gotchas.md`: short, project-specific facts a worker would otherwise rediscover (a flag a tool needs, a path that must not be touched, a step CI expects). `spawn_worker.py` appends the file to every brief; the main checkout's copy wins, so a lesson works before it is committed.

When a worker's run teaches something project-specific, add one line to that file. Machine-level facts (a drive, a local tool's config) stay in memory, and lessons about this workflow go into this skill: one home per fact.

### Review before the merge

A worker's PR gets an independent `/code-review` before it merges. Once the PR is open, not a draft, and CI is green, run the `review it:` command that `spawn_worker.py` printed, in the background, with the PR number. Green CI, your own read of the diff and a Copilot notice that it could not review do not replace it. `babysit-prs` Steps 3 and 4 own what to do with the result. While the worker that wrote the PR is still open, it can address the findings in place of Step 4's separate agent: one or the other, never both on the same branch.

The reviewer refuses a merged PR, so run it first. In a long session, keep this step in every compaction summary and in any saved "merge without asking" rule: it was once lost that way, and more than ten PRs merged without it.

### After the PR merges

Tear the worker down with the printed teardown command once its PR is merged **and** its agent is idle. A merged PR does not mean the session is done: the user may still be using it, and `teardown.py` refuses while an agent in the worktree is working or blocked.

## Notes

- This skill works with any skill that operates on the current working directory — which is all of them, including `/design-review` (e.g. `/in-worktree --pr 123 /design-review 123`).
- `--pr`/`--branch` mode assumes the branch already has an upstream on `origin` — it is for continuing work on something that already exists remotely, not for starting something new (use fresh mode for that).

#!/usr/bin/env bash
# push-guidelines — push this repo's guidelines and shared skills out into
# project repos that carry committed copies.
#
# Why: most projects import guidelines from the home deploy
# (`@~/.claude/guidelines/<file>.md`), which is symlinked back here and so can
# never drift. But repos that must be readable from a remote Claude web session
# or another machine can't resolve an absolute home path, and symlinks don't
# survive `git clone` — those repos commit their own copy, and copies drift.
# This is the third sync direction:
#
#   sync.sh             this repo → ~/.claude/     (symlinks)
#   promote.sh          a project → this repo      (adopt a file globally)
#   push-guidelines.sh  this repo → projects       (refresh committed copies)
#
# Edited a guideline inside a project? Run promote.sh first, then this.
#
# Usage:
#   ./push-guidelines.sh                 # dry run over every opted-in project
#   ./push-guidelines.sh --apply         # actually write
#   ./push-guidelines.sh ~/projects/foo  # one project only
#
# A project opts in simply by having a .claude/rules/, .claude/guidelines/, or
# .claude/skills/ directory. Only files the project ALREADY has are refreshed —
# adopting a new guideline stays a deliberate `cp`, so a Node repo never wakes
# up owning php.md, and a project's own skills (e.g. fitted's feature-workflow)
# are never pushed at. Nothing is ever deleted, so project-specific files (e.g.
# ci-fitted.md) are safe.
#
# One exception to the silence about missing files: the language rules leave the
# design principles to rules/code-principles.md, so a project with one of them
# and not that file gets a warning with the `cp` to run. It is still not created.
#
# Migrating an existing opt-in: if a project committed a file under the old
# .claude/guidelines/<name>.md location before it moved to .claude/rules/
# here, this script won't move it for you — --existing only refreshes files
# already at the same path. `git mv` it to .claude/rules/<name>.md in the
# project (and drop any now-redundant @import), then future pushes pick it
# up at the new path.

set -euo pipefail
shopt -s nullglob

DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECTS_DIR="${PROJECTS_DIR:-$HOME/projects}"

# The shared-content directories, each synced independently:
#   skills/      slash-command skills
#   rules/       path-scoped (`paths:` frontmatter) — load only when Claude touches a
#                matching file. Where guidelines live unless they can't be glob-scoped.
#   guidelines/  always-on, imported explicitly by a CLAUDE.md.
SUBDIRS=(rules guidelines skills)

GREEN='\033[1;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info() { echo -e "${GREEN}[INFO]${NC}  $*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC}  $*"; }

usage() {
  cat <<EOF
Usage: ./push-guidelines.sh [project-dir] [--apply]

Pushes this repo's .claude/rules/, .claude/guidelines/, and .claude/skills/
into every project that already keeps a committed copy of any of them.
Refreshes only files the project already has; never creates new ones, never
deletes. Warns when a project has a language rule but not code-principles.md,
which it relies on.

Arguments:
  project-dir  Push to just this project. Defaults to every opted-in project
               under \$PROJECTS_DIR ($PROJECTS_DIR).

Options:
  --apply    Actually write. Without it this is a dry run that only reports.
  -h,--help  Show this help.

Dry-run output is rsync's itemized format; the leading '>f' marks a file that
would be (or was) overwritten from this repo.
EOF
}

APPLY=0
TARGET_INPUT=""
for arg in "$@"; do
  case "$arg" in
    --apply)   APPLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *)
      if [ -d "$arg" ]; then
        TARGET_INPUT="$arg"
      else
        echo "Unknown argument (not a flag or directory): $arg" >&2
        usage; exit 1
      fi
      ;;
  esac
done

command -v rsync >/dev/null 2>&1 || { echo "rsync is required but not installed." >&2; exit 1; }

# ── Collect targets ──────────────────────────────────────────────────────────
# Each target is a "<project-dir>|<subdir>" pair, so one project carrying both
# rules/ and guidelines/ contributes two independent syncs.
#
# The literal */.claude/<subdir> glob is deliberate: it matches only immediate
# children of $PROJECTS_DIR, so git worktrees nested deeper inside a project
# (e.g. fitted/.claude/worktrees/*) are excluded by construction — they pick the
# content up when their branch merges.
targets=()
if [ -n "$TARGET_INPUT" ]; then
  root="$(cd "$TARGET_INPUT" && (git rev-parse --show-toplevel 2>/dev/null || pwd))"
  for sub in "${SUBDIRS[@]}"; do
    [ -d "$root/.claude/$sub" ] && targets+=("$root|$sub")
  done
  if [ ${#targets[@]} -eq 0 ]; then
    log_warn "$root has no .claude/rules/ or .claude/guidelines/ — nothing to push."
    log_warn "To opt it in: mkdir -p $root/.claude/rules && cp <file>.md there, then re-run."
    exit 0
  fi
else
  for sub in "${SUBDIRS[@]}"; do
    for dir in "$PROJECTS_DIR"/*/.claude/"$sub"; do
      # Never push the source onto itself.
      [ "$dir" = "${DOTFILES_DIR}/.claude/$sub" ] && continue
      targets+=("${dir%/.claude/$sub}|$sub")
    done
  done
fi

if [ ${#targets[@]} -eq 0 ]; then
  log_warn "No projects under $PROJECTS_DIR keep committed copies — nothing to do."
  exit 0
fi

# The rules that lean on rules/code-principles.md for the design principles.
LANGUAGE_RULES=(javascript php python rust shell)
SHARED_RULE="${DOTFILES_DIR}/.claude/rules/code-principles.md"

# --existing never brings a new file, so a project that vendors a language rule
# has to be told to copy the shared one.
warn_missing_shared_rule() {
  local root="$1" language
  if [ ! -f "$SHARED_RULE" ] || [ -f "${root}/.claude/rules/code-principles.md" ]; then
    return 0
  fi
  for language in "${LANGUAGE_RULES[@]}"; do
    if [ -f "${root}/.claude/rules/${language}.md" ]; then
      log_warn "$(basename "$root") has ${language}.md but not code-principles.md, which holds the design principles. To add it:"
      echo "    cp \"${SHARED_RULE}\" \"${root}/.claude/rules/\""
      return 0
    fi
  done
}

# ── Push ─────────────────────────────────────────────────────────────────────
# -c and "no -t" are a matched pair — changing either alone makes every run
# report spurious drift. Both verified against fitted's (identical) copies:
#   with -t:     byte-identical files report `.f..t......` attribute-only
#                updates, so every dry run cries wolf.
#   without -c:  dropping -t leaves destination mtimes newer than source, and
#                rsync's default quick-check compares size+mtime — so all five
#                files report `>f..T......` and get re-copied on every run.
#   -rlpc:       compare by checksum, so mtime never decides whether a file is
#                copied, and mtimes of "now" don't matter in a git repo. GNU rsync
#                then reports only content drift. openrsync (stock macOS) still
#                itemizes a content-equal file with a different mtime as
#                `.f..T....`; the loop below drops those timestamp-only notes.
# --existing  never create files or directories the project didn't already have.
# No --delete: project-specific files in that directory must survive.
RSYNC_OPTS=(-rlpc --existing --itemize-changes)
[ "$APPLY" -eq 1 ] || RSYNC_OPTS+=(--dry-run)

if [ "$APPLY" -eq 1 ]; then
  log_info "Pushing into ${#targets[@]} project/directory pair(s)."
else
  log_info "Dry run over ${#targets[@]} project/directory pair(s) — nothing will be written. Re-run with --apply."
fi

changed=0
failed=0
for target in "${targets[@]}"; do
  root="${target%|*}"
  sub="${target##*|}"
  label="$(basename "$root")/.claude/$sub"
  rc=0
  out="$(rsync "${RSYNC_OPTS[@]}" "${DOTFILES_DIR}/.claude/${sub}/" "${root}/.claude/${sub}/")" || rc=$?
  if [ "$rc" -ne 0 ]; then
    failed=1
    log_warn "$label — rsync failed (exit $rc), skipping"
    continue
  fi
  # Drop timestamp-only notes (see the RSYNC_OPTS comment): nothing is
  # transferred for them and mtimes are never synced, so they are not drift.
  # Any line that is not purely a timestamp note still counts and is printed.
  # That includes a permission note (`.f...p...`), which openrsync reports but
  # does not apply, so it keeps showing until the modes are aligned by hand.
  out="$(printf '%s\n' "$out" | grep -Ev '^\.[fdLDS][.tT]+ ' || true)"
  if [ -n "$out" ]; then
    changed=1
    log_warn "$label"
    echo "$out" | sed 's/^/    /'
  else
    log_info "$label — up to date"
  fi
  if [ "$sub" = rules ]; then
    warn_missing_shared_rule "$root"
  fi
done

if [ "$changed" -eq 0 ]; then
  log_info "Everything already in sync."
elif [ "$APPLY" -eq 1 ]; then
  log_info "Done. Remember to commit the updated copies in each project repo."
else
  log_info "Re-run with --apply to write these changes."
  log_warn "Local edits shown above will be overwritten — promote.sh them first if any are worth keeping."
fi

if [ "$failed" -eq 1 ]; then
  log_warn "One or more targets failed — see rsync errors above."
  exit 1
fi

#!/bin/bash
# Interactive selector — symlink a subset of .claude/ items into ~/.claude/
# Requires fzf for the best experience; falls back to a plain numbered menu.

set -e

DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_SRC="${DOTFILES_DIR}/.claude"
CLAUDE_DST="${HOME}/.claude"

# shellcheck source=lib/link.sh
source "${DOTFILES_DIR}/lib/link.sh"

CYAN='\033[1;36m'
BOLD='\033[1m'
header()   { echo -e "\n${BOLD}${CYAN}=== $* ===${NC}"; }

if [ ! -d "${CLAUDE_SRC}" ]; then
    echo "No .claude/ directory found in repo — nothing to do."
    exit 0
fi

# ---------------------------------------------------------------------------
# Build candidate list
# Each entry is "category/name" — for skill/agent dirs that's the dir itself;
# for flat files (hooks, guidelines, scripts, settings) it's the file path.
# ---------------------------------------------------------------------------
declare -a CANDIDATES

# Only tracked files are offered (see linkable_files in lib/link.sh), the same
# set sync.sh links.

# First path component, one per line, of every tracked file under <base> that
# sits in a subdirectory.
tracked_subdirs() {
    local base="$1" f rel
    while IFS= read -r -d '' f; do
        rel="${f#"${base}"/}"
        if [[ "${rel}" == */* ]]; then
            echo "${rel%%/*}"
        fi
    done < <(linkable_files "${CLAUDE_SRC}" "${base}")
}

collect_dirs() {
    local category="$1" name
    local base="${CLAUDE_SRC}/${category}"
    [ -d "${base}" ] || return 0
    while IFS= read -r name; do
        CANDIDATES+=("${category}/${name}")
    done < <(tracked_subdirs "${base}" | sort -u)
}

collect_files() {
    local category="$1"
    local base="${CLAUDE_SRC}/${category}"
    [ -d "${base}" ] || return 0
    while IFS= read -r -d '' f; do
        rel="${f#"${CLAUDE_SRC}"/}"
        CANDIDATES+=("${rel}")
    done < <(linkable_files "${CLAUDE_SRC}" "${base}" | sort -z)
}

collect_flat() {
    local base="${CLAUDE_SRC}"
    while IFS= read -r -d '' f; do
        rel="${f#"${base}"/}"
        # top-level files only; every directory is handled by its category
        [[ "${rel}" == */* ]] && continue
        is_skipped "${rel}" && continue
        CANDIDATES+=("${rel}")
    done < <(linkable_files "${CLAUDE_SRC}" "${base}" | sort -z)
}

collect_dirs  "skills"
collect_files "agents"
collect_files "rules"
collect_files "hooks"
collect_files "guidelines"
collect_files "scripts"
collect_flat

if [ ${#CANDIDATES[@]} -eq 0 ]; then
    echo "No items found to select."
    exit 0
fi

# ---------------------------------------------------------------------------
# Selection UI
# ---------------------------------------------------------------------------
select_with_fzf() {
    printf '%s\n' "${CANDIDATES[@]}" | \
        fzf --multi \
            --prompt="Pick items to symlink (TAB=toggle, ENTER=confirm): " \
            --header="Space/TAB to select, ENTER to confirm" \
            --layout=reverse
}

select_plain() {
    header "Available items" >&2
    local i=1
    for item in "${CANDIDATES[@]}"; do
        printf "  %3d) %s\n" "${i}" "${item}" >&2
        (( i++ ))
    done
    echo >&2
    echo "Enter numbers separated by spaces (e.g. 1 3 5), or 'all':" >&2
    read -r input </dev/tty
    if [ "${input}" = "all" ]; then
        printf '%s\n' "${CANDIDATES[@]}"
        return
    fi
    for n in ${input}; do
        if [[ "${n}" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#CANDIDATES[@]} )); then
            echo "${CANDIDATES[$((n-1))]}"
        else
            log_warn "Ignoring invalid selection: ${n}" >&2
        fi
    done
}

header "Select items to install"

SELECTED=()
if command -v fzf &>/dev/null; then
    while IFS= read -r line; do SELECTED+=("${line}"); done < <(select_with_fzf)
else
    echo "(fzf not found — using plain menu)"
    while IFS= read -r line; do SELECTED+=("${line}"); done < <(select_plain)
fi

if [ ${#SELECTED[@]} -eq 0 ]; then
    echo "Nothing selected — exiting."
    exit 0
fi

# ---------------------------------------------------------------------------
# Symlink selected items
# ---------------------------------------------------------------------------
header "Linking selected items"

for item in "${SELECTED[@]}"; do
    src="${CLAUDE_SRC}/${item}"
    if [ -e "${src}" ]; then
        link_under "${CLAUDE_SRC}" "${src}" "${CLAUDE_DST}"
    else
        log_warn "Not found, skipping: ${item}"
    fi
done

echo
log_info "Done! Run ./select.sh again to add more items."
if [[ "${SELECTED[*]}" == *rules/* ]]; then
    log_info "The language rules rely on rules/code-principles.md: select it with them."
fi

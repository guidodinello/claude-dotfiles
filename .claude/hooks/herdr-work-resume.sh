#!/usr/bin/env bash
# Work-profile Claude only: report the resume command Herdr should type on restore.
#
# Herdr saves a pane's session ID but not the pane's environment, so its stock
# Claude resume command (`claude --resume <id>`) looks in ~/.claude and cannot
# find sessions created with CLAUDE_CONFIG_DIR=~/.claude-work. This hook reports
# the same session with an `env CLAUDE_CONFIG_DIR=... claude --resume <id>`
# command, which Herdr stores per pane and prefers on restore.
#
# Hooks must never block Claude, so every early exit is success. The short
# retries cover Herdr noticing the Claude process after SessionStart fires.
set -euo pipefail

[ "${HERDR_ENV:-}" = "1" ] || exit 0
[ -n "${HERDR_PANE_ID:-}" ] || exit 0
[ -n "${HOME:-}" ] || exit 0

herdr_bin="${HERDR_BIN_PATH:-}"
if [ -n "$herdr_bin" ]; then
    [ -x "$herdr_bin" ] || exit 0
else
    herdr_bin="$(command -v herdr 2>/dev/null || true)"
    [ -n "$herdr_bin" ] || exit 0
fi

command -v jq >/dev/null 2>&1 || exit 0

payload="$(cat 2>/dev/null || true)"
field() {
    printf '%s' "$payload" | jq -r --arg key "$1" '.[$key] // empty' 2>/dev/null || true
}

hook_event="$(field hook_event_name)"
case "$hook_event" in
    SessionStart | UserPromptSubmit) ;;
    *) exit 0 ;;
esac
[ -z "$(field agent_id)" ] || exit 0

session_id="$(field session_id)"
[ -n "$session_id" ] || exit 0

transcript_path="$(field transcript_path)"
session_start_source="$(field source)"
config_dir="${HOME}/.claude-work"

# Herdr's stock hook reports with a `time.time_ns()` sequence. A small future
# offset makes this report win no matter which hook Claude runs first, while
# still increasing on later SessionStart / UserPromptSubmit events.
max_attempts=8
for (( attempt = 0; attempt < max_attempts; attempt++ )); do
    now_ns="$(date +%s%N 2>/dev/null || true)"
    [ -n "$now_ns" ] || exit 0
    seq=$((now_ns + 1000000000 + attempt))

    args=(
        pane report-agent-session "$HERDR_PANE_ID"
        --source herdr:claude
        --agent claude
        --seq "$seq"
        --agent-session-id "$session_id"
    )
    if [ -n "$transcript_path" ]; then
        args+=(--agent-session-path "$transcript_path")
    fi
    if [ -n "$session_start_source" ]; then
        args+=(--session-start-source "$session_start_source")
    fi
    args+=(-- env "CLAUDE_CONFIG_DIR=${config_dir}" claude --resume "$session_id")

    # A rejected resume report is expected until Herdr sees the Claude process.
    if "$herdr_bin" "${args[@]}" >/dev/null 2>&1; then
        exit 0
    fi
    sleep 0.25 || exit 0
done

exit 0

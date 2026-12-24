---
name: daily-note
description: "Trigger: daily in, daily out, fill my daily, note this link, start my day, Obsidian daily note. Writes clock times, work done, blockers and links into today's note. For a chat-only recap or standup prep, use recap."
license: Apache-2.0
metadata:
  author: "guidodinello"
  version: "1.0"
---

## Activation Contract

Load when the user wants something written into their Obsidian daily note, from any project. A recap or standup prep that stays in chat is `recap`.

## Hard Rules

- Write the note only through `daily_note.py`. Never edit it with another tool.
- Show the lines and wait for an OK before saving. The only exception is `clock`.
- Credit is exact: "reviewed X's PR", "X proposed, I built". Never present someone else's idea or work as the user's.
- The vault is pushed to a remote. Never quote Slack or ClickUp message text. Never write patient data: use the ticket ID and a neutral label.
- One evidence item is one line: link, why and tag together.
- `#performance-review` only when the user says the item is review evidence, or accepts your suggestion.
- If the script refuses, report its message. Never reword or split a value to get past the credential check.

## Decision Gates

| User says | Do |
|---|---|
| "daily in" / "daily out" (optional time) | `clock in` or `clock out [HH:MM]` right away, report the result |
| "fill my daily" (optional day) | Fill from recap, below |
| "note this: <link> <why>" | Show the one line, then `add` it to `Links` |
| "start my day" | `start`, then `show --date <the day it printed>`. Offer the open items not already in that note's `Done` (same ticket or same work). After the OK, `add` them as printed, keeping the checkbox |

## Execution Steps

Commands: `~/.claude/scripts/py -I ~/.claude/skills/daily-note/scripts/daily_note.py <command>`, where `<command>` is `clock`, `add`, `start` or `show`. All but `start` take `--date YYYY-MM-DD`; all but `show` take `--dry-run`.

`add` reads JSON with the keys `Done`, `Doing`, `Blocked`, `Links`. Pass it in a quoted heredoc:

```bash
~/.claude/scripts/py -I ~/.claude/skills/daily-note/scripts/daily_note.py add --date 2026-01-15 <<'EOF'
{"Done": ["ABC-123 reviewed Sam's PR https://github.com/acme/app/pull/12"],
 "Links": ["https://example.com/adr why it matters #performance-review"]}
EOF
```

Fill from recap:

1. Run `show`, then the `recap` skill with that explicit date (today unless the user names one). Never copy its collectors. If its code collector fails (outside a git repo), list it as a failed source and continue.
2. Map its bullets to `Done`, Next to `Doing`, Blockers to `Blocked`, useful URLs to `Links`. Drop items whose ticket or URL is already in that section.
3. For a past day, leave `Doing` and `Blocked` out unless the user confirms them: recap only knows their current state.
4. For each review, get the author with `gh pr view <url> --json author`. If that fails, write "reviewed PR <link>" with no name.
5. Show the lines, the failed sources and the repos covered (recap reads only the current project's). Ask once whether calls, pairing or thinking time are missing.
6. After the OK: `add --dry-run`, then `add`.

## Output Contract

Report what was added and what was skipped as already there, using the script's output. Reply in the user's language.

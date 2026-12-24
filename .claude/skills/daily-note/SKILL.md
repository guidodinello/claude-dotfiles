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
- The vault is pushed to a remote. Never quote Slack or ClickUp message text.
- If a line may contain patient data, keep only the ticket ID and a neutral label. That includes lines the user dictates: ask before writing.
- One evidence item is one line: link, why and tag together.
- `#performance-review` only when the user says the item is review evidence, or accepts your suggestion.
- If the script refuses, report its message. One refused line refuses the whole batch. When that line is plainly prose, show it to the user and let them rephrase it. Never split or disguise a value.

## Decision Gates

| User says | Do |
|---|---|
| "daily in" / "daily out" (optional time) | `clock in` or `clock out [HH:MM]` right away, report the result |
| "fill my daily" (optional day) | Fill from recap, below |
| "note this: <link> <why>" | Show the one line, then `add` it to `Links` |
| "start my day" | Carry over, below |

## Execution Steps

Commands: `~/.claude/scripts/py -I ~/.claude/skills/daily-note/scripts/daily_note.py <command>`, where `<command>` is `clock`, `add`, `start` or `show`. All but `start` take `--date YYYY-MM-DD`; all but `show` take `--dry-run`.

`add` reads JSON with the keys `Done`, `Doing`, `Blocked`, `Links`. An entry is a line, or a list: a line, then its sub-items with their indent. Pass it in a quoted heredoc:

```bash
~/.claude/scripts/py -I ~/.claude/skills/daily-note/scripts/daily_note.py add --date 2026-01-15 <<'EOF'
{"Done": ["ABC-123 reviewed Sam's PR https://github.com/acme/app/pull/12"],
 "Doing": [["- [ ] ABC-124 export", "\t- [ ] tests"]],
 "Links": ["https://example.com/adr why it matters #performance-review"]}
EOF
```

Fill from recap:

1. Run `show`, then the `recap` skill with that explicit date (today unless the user names one). Never copy its collectors. If its code collector fails (outside a git repo), list it as a failed source and continue.
2. Map its bullets to `Done`, Next to `Doing`, Blockers to `Blocked`, useful URLs to `Links`. Drop an item only when the same ticket or URL is already in that section with the same outcome. For a new outcome, write only that: "ABC-12 merged" is added after "ABC-12 opened PR".
3. For a past day, leave `Doing` and `Blocked` out unless the user confirms them: recap only knows their current state.
4. For each review, get the author with `gh pr view <url> --json author`. If that fails, write "reviewed PR <link>" with no name.
5. Show the lines, the failed sources and the coverage: PRs and reviews from every repo of the current project's owner(s), local commits only from the current repo (or the repos its manifest lists). Ask once whether calls, pairing or thinking time are missing.
6. After the OK: `add --dry-run`, then `add`.

Carry over ("start my day"):

1. Run `start`. It creates today's note and prints, as JSON, the open items of the last note with work in it.
2. Run `show --date <the day it printed>` and `show`. Drop items already in either note's `Done` (same ticket or same work).
3. Show the rest, and pass on what `start` reported as left out. After the OK, `add` the kept entries exactly as printed.

## Output Contract

Report what was added and what was skipped as already there, using the script's output. Reply in the user's language.

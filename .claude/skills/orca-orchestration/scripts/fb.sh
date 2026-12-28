#!/bin/bash
# usage: fb.sh <handle> "<text>"
# Picks "Tell Claude what to change" on the plan menu that is on screen, types <text> and
# submits it. <text> is one line of at most 400 chars.
# Refuses, typing nothing (exit 2): no plan menu at the end of the screen, or a text orca
# cannot deliver.
# Exit 1: an orca call failed; the message says how far it got.
dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd) || exit 1
exec "$dir/../../../scripts/py" -I "$dir/_orca.py" feedback "$@"

#!/bin/bash
# usage: tread.sh <handle> [lines]
# The last non-blank lines of an Orca terminal (default 60): what is on screen for a program
# that draws its own (Claude Code, less), else its accumulated output.
# Exit 0, with a note on stderr when there is no rendered screen. 1: orca failed. 2: bad usage.
dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd) || exit 1
exec "$dir/../../../scripts/py" -I "$dir/_orca.py" tail "$@"

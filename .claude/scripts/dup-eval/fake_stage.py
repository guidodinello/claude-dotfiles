#!/usr/bin/env python3
"""A stand-in stage for the demo and the tests: prints fixed findings chosen by --mode.

    fake_stage.py --mode demo|empty|echo-previous|abspath|flaky|hang-second|fail|sleep|notjson|badfinding|badmetrics
                  [--dump FILE] [--pidfile FILE] [--state FILE]

--dump writes the stdin payload plus what the stage sees (cwd, a .git check, the files) to FILE;
--state is the marker file `flaky` uses to fail on its first run only.

It reads the case JSON on stdin like any stage. Two options exist for the tests only: --dump
records what the stage can see (its cwd, whether there is a .git, the file tree), and `flaky`
keeps a marker file (--state) to fail on its first run, `hang-second` to answer on its first run
and sleep on the next.
"""

import argparse
import json
import os
import sys
import time

# What the demo arm reports on the synthetic repo built by demo.py. The comments say how
# the scorer treats each one; demo.py labels two of them.
DEMO_FINDINGS = [
    # caught: same files, the existing symbol is a qualified form of the expected one
    {"new_file": "app/report.py", "new_symbol": "format_date", "new_lines": [6, 7],
     "existing_file": "lib/dates.py", "existing_symbol": "dates.format_day", "existing_lines": [4, 5],
     "reason": "format_date repeats lib/dates.py format_day"},
    # caught: no symbols on the existing side, the line ranges overlap
    {"new_file": "app/report.py", "new_lines": [10, 11],
     "existing_file": "lib/text.py", "existing_lines": [1, 2],
     "reason": "slugify_title repeats lib/text.py slugify"},
    # caught: the constant, by symbol
    {"new_file": "app/report.py", "new_symbol": "REPORT_TZ", "new_lines": [3, 3],
     "existing_file": "lib/dates.py", "existing_symbol": "DEFAULT_TZ", "existing_lines": [1, 1],
     "reason": "REPORT_TZ repeats DEFAULT_TZ"},
    # redundant: a second finding on the constant that was already caught
    {"new_file": "app/report.py", "new_symbol": "REPORT_TZ", "new_lines": [3, 3],
     "existing_file": "lib/dates.py", "existing_symbol": "DEFAULT_TZ", "existing_lines": [1, 1],
     "reason": "the same constant again, worded differently"},
    # unmatched, labelled real in the demo labels file
    {"new_file": "app/helpers.py", "new_symbol": "clamp", "new_lines": [1, 2],
     "existing_file": "lib/text.py", "existing_symbol": "slugify", "existing_lines": [1, 2],
     "reason": "a pair nobody logged"},
    # unmatched, unlabelled
    {"new_file": "app/helpers.py", "new_symbol": "clamp", "new_lines": [1, 2],
     "existing_file": "lib/rules.py", "existing_symbol": "display_timezone", "existing_lines": [4, 6],
     "reason": "a weak guess"},
    # unmatched by the rule (the two sides are swapped), labelled expected:tz-rule in the demo
    # labels file, so it counts as an adjudicated catch of the timezone rule
    {"new_file": "lib/rules.py", "new_lines": [4, 6],
     "existing_file": "app/report.py", "existing_lines": [14, 16],
     "reason": "the timezone rule is written twice"},
]
DEMO_METRICS = {"total_cost_usd": 0.0125, "num_turns": 3}

BAD_FINDING = {"new_file": "app/report.py", "reason": "no existing_file"}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--mode", required=True)
    p.add_argument("--dump")
    p.add_argument("--pidfile")
    p.add_argument("--state")
    args = p.parse_args()
    payload = json.load(sys.stdin)
    mode = args.mode
    if args.dump:
        seen = {"_cwd": os.getcwd(), "_has_git": os.path.exists(".git"),
                "_files": sorted(os.path.join(d, f) for d, _, fs in os.walk(".") for f in fs)}
        with open(args.dump, "w") as fh:
            json.dump(dict(payload, **seen), fh)
    if mode == "demo":
        out = {"findings": DEMO_FINDINGS, "metrics": DEMO_METRICS}
    elif mode == "empty":
        out = {"findings": []}
    elif mode == "flaky":
        if not os.path.exists(args.state):
            open(args.state, "w").close()
            sys.exit("flaky: failing the first run on purpose")
        out = {"findings": DEMO_FINDINGS, "metrics": DEMO_METRICS}
    elif mode == "echo-previous":
        previous = payload["previous_findings"] or []
        out = {"findings": previous, "metrics": {"previous_count": len(previous)}}
    elif mode == "abspath":
        root = os.getcwd()
        out = {"findings": [{"new_file": f"{root}/app/report.py", "new_symbol": "format_date",
                             "existing_file": f"{root}/./lib/dates.py", "existing_symbol": "format_day",
                             "reason": "absolute paths under the checkout"}]}
    elif mode == "hang-second":
        if not os.path.exists(args.state):
            open(args.state, "w").close()
            out = {"findings": DEMO_FINDINGS, "metrics": DEMO_METRICS}
        else:
            if args.pidfile:
                with open(args.pidfile, "w") as fh:
                    fh.write(str(os.getpid()))
            time.sleep(60)
            out = {"findings": []}
    elif mode == "fail":
        print("fake stage failing on purpose", file=sys.stderr)
        sys.exit(1)
    elif mode == "sleep":
        if args.pidfile:
            with open(args.pidfile, "w") as fh:
                fh.write(str(os.getpid()))
        time.sleep(60)
        out = {"findings": []}
    elif mode == "notjson":
        print("not json")
        return
    elif mode == "badfinding":
        out = {"findings": [BAD_FINDING]}
    elif mode == "badmetrics":
        out = {"findings": [], "metrics": {"cost_usd": "free"}}
    else:
        sys.exit(f"unknown mode {mode}")
    print(json.dumps(out))


if __name__ == "__main__":
    main()

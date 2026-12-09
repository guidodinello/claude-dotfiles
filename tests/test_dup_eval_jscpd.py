"""Tests for .claude/scripts/dup-eval/jscpd_stage.py: the jscpd stage of the dup-eval harness.
Run: python3 -m unittest discover -s tests

No node and no network: the detector is a fake Python script passed with `--jscpd`, which
writes a fixed report the way jscpd 5.4.3 does (file names relative to the scan root, a
`duplicates` list and `statistics.total.sources`, checked against a real run in the PR that added
the stage) or misbehaves on command. The end-to-end test runs the real harness on the synthetic demo repo."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_dup_eval import HARNESS, HarnessCase, dup_eval, load_script

jscpd_stage = load_script("jscpd_stage")
STAGE = HARNESS / "jscpd_stage.py"

# The fake detector. argv[1] is the scan target, like jscpd's positional path. It records its
# argv and cwd, then acts by FAKE_JSCPD_MODE: ok (the report as is; FAKE_JSCPD_PREFIX, when set,
# is joined to the names), verbatim (report file copied as is), scan (like ok, but
# `statistics.total.sources` is the number of files under the target that the --ignore globs
# leave, matched the way jscpd 5.4.3 does: against the whole path of the file when the target is
# absolute, against the path below the scan root when it is relative), exit3, noreport, notjson.
FAKE_JSCPD = r"""
import json, os, re, sys
from pathlib import Path

argv = sys.argv[1:]
Path(os.environ["FAKE_JSCPD_LOG"]).write_text(json.dumps(
    {"argv": argv, "cwd": os.getcwd(), "target_real": os.path.realpath(argv[0])}))
mode = os.environ.get("FAKE_JSCPD_MODE", "ok")
out = Path(argv[argv.index("--output") + 1])


def glob_regex(glob):
    parts, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            parts.append(".*")
            i += 2
        elif glob[i] == "*":
            parts.append("[^/]*")
            i += 1
        else:
            parts.append(re.escape(glob[i]))
            i += 1
    return re.compile("^" + "".join(parts) + "$")


if mode == "exit3":
    print("fake jscpd: boom", file=sys.stderr)
    sys.exit(3)
if mode == "noreport":
    sys.exit(0)
if mode == "notjson":
    (out / "jscpd-report.json").write_text("not json")
    sys.exit(0)
report = json.loads(Path(os.environ["FAKE_JSCPD_REPORT"]).read_text())
if mode in ("ok", "scan"):
    prefix = os.environ.get("FAKE_JSCPD_PREFIX", "")
    for dup in report["duplicates"]:
        for side in ("firstFile", "secondFile"):
            dup[side]["name"] = os.path.join(prefix, dup[side]["name"])
if mode == "scan":
    target = argv[0]
    ignores = [glob_regex(argv[i + 1]) for i, a in enumerate(argv) if a == "--ignore"]
    kept = 0
    for dirpath, _, files in os.walk(target):
        for name in files:
            shown = os.path.join(dirpath, name)
            if not os.path.isabs(target):
                shown = os.path.relpath(shown, target)
            kept += not any(rx.match(shown) for rx in ignores)
    report["statistics"]["total"]["sources"] = kept
(out / "jscpd-report.json").write_text(json.dumps(report))
"""


def clone(a, b, tokens=30, lines=3, fmt="python"):
    """A report entry; `a` and `b` are (path, start, end)."""
    def side(path, start, end):
        return {"name": path, "start": start, "end": end}
    return {"format": fmt, "tokens": tokens, "lines": lines,
            "firstFile": side(*a), "secondFile": side(*b)}


def new_file_case(path, lines=4):
    """(diff, changed_files) of a PR that adds one file of `lines` lines."""
    body = "".join(f"+line {n}\n" for n in range(1, lines + 1))
    diff = (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{lines} @@\n{body}")
    return diff, [{"status": "A", "path": path}]


def report_of(*clones, sources=5):
    return {"statistics": {"total": {"sources": sources, "clones": len(clones)}},
            "duplicates": list(clones)}


# A PR that adds app/new.py (lines 1-3), adds line 2 and lines 12-13 to app/mod.py, renames
# app/old.py to app/renamed.py adding its line 2, and deletes app/gone.py.
DIFF = """diff --git a/app/new.py b/app/new.py
new file mode 100644
index 0000000..1111111
--- /dev/null
+++ b/app/new.py
@@ -0,0 +1,3 @@
+def a():
+    return 1
+
diff --git a/app/mod.py b/app/mod.py
index 1111111..2222222 100644
--- a/app/mod.py
+++ b/app/mod.py
@@ -1,3 +1,4 @@
 keep
+added at 2
 keep
 keep
@@ -10,2 +11,3 @@ def x():
 ctx
-old
+new one
+new two
diff --git a/app/old.py b/app/renamed.py
similarity index 80%
rename from app/old.py
rename to app/renamed.py
index 1111111..2222222 100644
--- a/app/old.py
+++ b/app/renamed.py
@@ -1 +1,2 @@
 x
+y
diff --git a/app/gone.py b/app/gone.py
deleted file mode 100644
index 1111111..0000000
--- a/app/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-a
-b
"""
CHANGED = [{"status": "A", "path": "app/new.py"}, {"status": "M", "path": "app/mod.py"},
           {"status": "R80", "path": "app/renamed.py", "old_path": "app/old.py"},
           {"status": "D", "path": "app/gone.py"}]
ADDED = {"app/new.py": [(1, 3)], "app/mod.py": [(2, 2), (12, 13)], "app/renamed.py": [(2, 2)]}


class AddedLinesTest(unittest.TestCase):
    """The unified-diff parser, as a function."""

    def parse(self, diff=DIFF, changed=CHANGED):
        return jscpd_stage.added_lines(diff, changed)

    def test_added_ranges_for_new_file_several_hunks_rename_and_deleted_file(self):
        self.assertEqual(self.parse(), ADDED)

    def test_rename_without_edits_is_covered_and_adds_nothing(self):
        diff = ("diff --git a/old.py b/new.py\nsimilarity index 100%\n"
                "rename from old.py\nrename to new.py\n")
        changed = [{"status": "R100", "path": "new.py", "old_path": "old.py"}]
        self.assertEqual(self.parse(diff, changed), {})

    def test_binary_file_adds_nothing(self):
        diff = ("diff --git a/img.png b/img.png\nnew file mode 100644\nindex 0000000..1111111\n"
                "Binary files /dev/null and b/img.png differ\n")
        self.assertEqual(self.parse(diff, [{"status": "A", "path": "img.png"}]), {})

    def test_empty_new_file_is_covered_by_its_title_line(self):
        diff = "diff --git a/empty.py b/empty.py\nnew file mode 100644\nindex 0000000..e69de29\n"
        self.assertEqual(self.parse(diff, [{"status": "A", "path": "empty.py"}]), {})

    def test_no_newline_marker_is_not_a_line(self):
        diff = ("diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,3 @@\n a\n-b\n"
                "\\ No newline at end of file\n+c\n+d\n\\ No newline at end of file\n")
        self.assertEqual(self.parse(diff, [{"status": "M", "path": "f.py"}]), {"f.py": [(2, 3)]})

    def test_quoted_path_is_decoded(self):
        diff = ('diff --git "a/\\303\\251 x.py" "b/\\303\\251 x.py"\n--- "a/\\303\\251 x.py"\n'
                '+++ "b/\\303\\251 x.py"\n@@ -0,0 +1 @@\n+z\n')
        changed = [{"status": "A", "path": "é x.py"}]
        self.assertEqual(self.parse(diff, changed), {"é x.py": [(1, 1)]})

    def test_the_result_does_not_depend_on_the_prefix_git_used(self):
        for old, new in (("", ""), ("i/", "w/"), ("c/", "w/")):  # diff.noprefix, mnemonicPrefix
            with self.subTest(prefix=new):
                diff = DIFF.replace(" a/", f" {old}").replace(" b/", f" {new}")
                diff = diff.replace("--- a/", f"--- {old}").replace("+++ b/", f"+++ {new}")
                self.assertEqual(self.parse(diff), ADDED)

    def test_an_added_line_that_looks_like_a_file_header_is_still_a_line(self):
        diff = ("diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -0,0 +1,2 @@\n"
                "+++ looks like a header\n+b\n")
        self.assertEqual(self.parse(diff, [{"status": "A", "path": "f.py"}]), {"f.py": [(1, 2)]})

    def test_a_block_for_a_file_that_is_not_changed_is_an_error(self):
        with self.assertRaisesRegex(jscpd_stage.StageError, "not one of the changed files"):
            self.parse(DIFF, [c for c in CHANGED if c["path"] != "app/mod.py"])

    def test_a_changed_file_missing_from_the_diff_is_an_error(self):
        changed = [*CHANGED, {"status": "M", "path": "app/other.py"}]
        with self.assertRaisesRegex(jscpd_stage.StageError, "app/other.py"):
            self.parse(DIFF, changed)

    def test_an_unreadable_hunk_header_is_an_error_not_a_traceback(self):
        diff = "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ junk @@\n+a\n"
        with self.assertRaisesRegex(jscpd_stage.StageError, "unreadable hunk header"):
            self.parse(diff, [{"status": "M", "path": "f.py"}])

    def test_a_garbled_hunk_is_an_error(self):
        diff = "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,2 @@\n a\nGARBAGE\n"
        with self.assertRaisesRegex(jscpd_stage.StageError, "unexpected line"):
            self.parse(diff, [{"status": "M", "path": "f.py"}])


class StageCase(unittest.TestCase):
    """Runs the stage as a subprocess against the fake detector, in a throwaway checkout."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.checkout = self.tmp / "checkout"
        self.checkout.mkdir()
        self.fake = self.tmp / "fake_jscpd.py"
        self.fake.write_text(FAKE_JSCPD)
        self.log = self.tmp / "fake.log"
        self.report_file = self.tmp / "report.json"

    def tearDown(self):
        self._tmp.cleanup()

    def run_stage(self, report=None, *args, mode="ok", diff=DIFF, changed=CHANGED, env=None,
                  jscpd=None):
        if report is not None:
            self.report_file.write_text(json.dumps(report))
        case = {"id": "c", "base_sha": "b", "head_sha": "h", "checkout": str(self.checkout),
                "diff": diff, "changed_files": changed}
        cmd = [sys.executable, str(STAGE), *args,
               *(["--jscpd", *jscpd] if jscpd is not None else ["--jscpd", sys.executable, str(self.fake)])]
        run_env = dict(os.environ, FAKE_JSCPD_LOG=str(self.log), FAKE_JSCPD_MODE=mode,
                       FAKE_JSCPD_REPORT=str(self.report_file), **(env or {}))
        proc = subprocess.run(cmd, input=json.dumps({"case": case, "previous_findings": None}),
                              capture_output=True, text=True, cwd=self.checkout, env=run_env,
                              timeout=60)
        proc.answer = json.loads(proc.stdout) if proc.returncode == 0 else None
        return proc

    def ok(self, report, *args, **kwargs):
        proc = self.run_stage(report, *args, **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.answer

    def detector_call(self):
        return json.loads(self.log.read_text())


class FilterTest(StageCase):
    def test_a_pair_with_one_side_in_added_lines_is_a_finding_whichever_side_it_is(self):
        answer = self.ok(report_of(
            clone(("lib/util.py", 4, 6), ("app/new.py", 1, 3), tokens=41, lines=3),
            clone(("app/mod.py", 12, 14), ("lib/other.py", 1, 3), tokens=17, lines=3)))
        self.assertEqual(answer["findings"], [
            {"new_file": "app/new.py", "new_lines": [1, 3],
             "existing_file": "lib/util.py", "existing_lines": [4, 6],
             "reason": "jscpd clone: 41 tokens, 3 lines (format python)"},
            {"new_file": "app/mod.py", "new_lines": [12, 14],
             "existing_file": "lib/other.py", "existing_lines": [1, 3],
             "reason": "jscpd clone: 17 tokens, 3 lines (format python)"}])
        self.assertEqual(answer["metrics"]["clone_pairs_total"], 2)
        self.assertEqual(answer["metrics"]["clone_pairs_kept"], 2)
        self.assertEqual(answer["metrics"]["mirrored_findings"], 0)

    def test_a_pair_wholly_in_old_code_is_dropped(self):
        answer = self.ok(report_of(
            clone(("lib/a.py", 1, 5), ("lib/b.py", 1, 5)),
            clone(("app/mod.py", 5, 8), ("lib/b.py", 1, 4))))  # mod.py 5-8 is untouched
        self.assertEqual(answer["findings"], [])
        self.assertEqual((answer["metrics"]["clone_pairs_total"], answer["metrics"]["clone_pairs_kept"]),
                         (2, 0))

    def test_a_clone_that_only_touches_an_added_line_counts_and_keeps_its_whole_range(self):
        answer = self.ok(report_of(clone(("app/mod.py", 1, 5), ("lib/x.py", 8, 12))))
        (found,) = answer["findings"]
        self.assertEqual((found["new_file"], found["new_lines"]), ("app/mod.py", [1, 5]))

    def test_both_sides_new_gives_two_mirrored_findings_and_counts_the_extra_one(self):
        answer = self.ok(report_of(clone(("app/new.py", 1, 2), ("app/mod.py", 12, 13), tokens=20, lines=2)))
        first, second = answer["findings"]
        self.assertEqual((first["new_file"], first["existing_file"]), ("app/new.py", "app/mod.py"))
        self.assertEqual((second["new_file"], second["existing_file"]), ("app/mod.py", "app/new.py"))
        self.assertEqual((second["new_lines"], second["existing_lines"]), ([12, 13], [1, 2]))
        for f in answer["findings"]:
            self.assertEqual(f["reason"],
                             "jscpd clone: 20 tokens, 2 lines (format python) (both sides new, mirrored)")
        metrics = answer["metrics"]  # one pair, two findings: mirrored_findings is the extra one
        self.assertEqual((metrics["clone_pairs_total"], metrics["clone_pairs_kept"],
                          metrics["mirrored_findings"], len(answer["findings"])), (1, 1, 1, 2))

    def test_a_file_paired_with_its_own_lines_is_dropped_but_two_places_of_it_are_not(self):
        answer = self.ok(report_of(
            clone(("app/new.py", 1, 3), ("app/new.py", 2, 3)),  # overlapping: the same code
            clone(("app/mod.py", 1, 3), ("app/mod.py", 20, 22))))  # one new side, one old
        (found,) = answer["findings"]
        self.assertEqual((found["new_lines"], found["existing_lines"]), ([1, 3], [20, 22]))

    def test_added_lines_of_a_renamed_file_count_under_its_new_path(self):
        answer = self.ok(report_of(
            clone(("app/renamed.py", 1, 2), ("lib/z.py", 1, 2)),
            clone(("app/old.py", 1, 2), ("lib/y.py", 1, 2))))  # the old path is gone
        self.assertEqual([f["new_file"] for f in answer["findings"]], ["app/renamed.py"])

    def test_a_pair_that_touches_a_deleted_file_is_dropped_without_a_crash(self):
        answer = self.ok(report_of(clone(("app/gone.py", 1, 2), ("lib/z.py", 1, 2))))
        self.assertEqual(answer["findings"], [])

    def test_findings_use_only_fields_the_harness_accepts(self):
        answer = self.ok(report_of(clone(("lib/u.py", 1, 3), ("app/new.py", 1, 3))))
        self.assertLessEqual(set(answer["findings"][0]), dup_eval.FINDING_FIELDS)

    def test_a_report_path_through_a_symlink_to_the_checkout_is_inside_it(self):
        link = self.tmp / "alias"
        link.symlink_to(self.checkout)
        answer = self.ok(report_of(clone(("lib/u.py", 1, 3), ("app/new.py", 1, 3))),
                         env={"FAKE_JSCPD_PREFIX": str(link)})
        self.assertEqual(answer["findings"][0]["new_file"], "app/new.py")

    def test_metrics_carry_the_detector_time_and_files_scanned(self):
        metrics = self.ok(report_of(sources=7))["metrics"]
        self.assertEqual(metrics["files_scanned"], 7)
        self.assertGreater(metrics["detector_seconds"], 0)
        self.assertEqual(set(metrics), {"detector_seconds", "clone_pairs_total", "pairs_derived",
                                        "groups_not_expanded", "clone_pairs_kept",
                                        "mirrored_findings", "files_scanned"})


class CloneGroupTest(StageCase):
    """jscpd 5.4.3 lists three identical blocks as two pairs, each later copy against the
    path-sorted first one. Recall must not depend on how the PR's file name sorts."""

    @staticmethod
    def star(files, tokens=30, lines=4):
        """What jscpd lists for identical blocks in `files`: sorted first against each later one."""
        first, *rest = sorted(files)
        return [clone((first, 1, lines), (other, 1, lines), tokens=tokens, lines=lines) for other in rest]

    def findings_of(self, report, new_path, *args, lines=4):
        diff, changed = new_file_case(new_path, lines)
        return self.ok(report, *args, diff=diff, changed=changed)

    def test_the_findings_do_not_depend_on_how_the_new_file_sorts(self):
        files = ["aaa.py", "mmm.py", "zzz.py"]
        for new in files:  # sorts first, in the middle, last
            with self.subTest(new=new):
                answer = self.findings_of(report_of(*self.star(files)), new)
                self.assertEqual({f["new_file"] for f in answer["findings"]}, {new})
                self.assertEqual(sorted(f["existing_file"] for f in answer["findings"]),
                                 sorted(set(files) - {new}))
                self.assertEqual(answer["metrics"]["clone_pairs_total"], 2)
                self.assertEqual(answer["metrics"]["pairs_derived"], 1)
                self.assertEqual(answer["metrics"]["groups_not_expanded"], 0)

    def test_a_derived_pair_says_so_and_takes_its_counts_from_a_listed_pair_of_its_group(self):
        report = report_of(clone(("aaa.py", 1, 4), ("mmm.py", 1, 4), tokens=11, lines=2),
                           clone(("aaa.py", 1, 4), ("zzz.py", 1, 4), tokens=13, lines=3))
        answer = self.findings_of(report, "zzz.py")
        reasons = {f["existing_file"]: f["reason"] for f in answer["findings"]}
        self.assertEqual(reasons["aaa.py"], "jscpd clone: 13 tokens, 3 lines (format python)")
        self.assertEqual(reasons["mmm.py"],
                         "jscpd clone: 11 tokens, 2 lines (format python), derived from a clone group of 3")

    def test_a_derived_pair_prefers_a_listed_pair_that_has_one_of_its_sides(self):
        report = report_of(clone(("aaa.py", 1, 4), ("mmm.py", 1, 4), tokens=11, lines=2),
                           clone(("aaa.py", 1, 4), ("rrr.py", 1, 4), tokens=13, lines=3),
                           clone(("aaa.py", 1, 4), ("zzz.py", 1, 4), tokens=15, lines=4))
        reasons = {f["existing_file"]: f["reason"] for f in self.findings_of(report, "zzz.py")["findings"]}
        # derived rrr/zzz: the first listed pair with rrr or zzz (aaa/rrr), not the group's first pair
        self.assertTrue(reasons["rrr.py"].startswith("jscpd clone: 13 tokens, 3 lines"), reasons["rrr.py"])
        self.assertTrue(reasons["mmm.py"].startswith("jscpd clone: 11 tokens, 2 lines"), reasons["mmm.py"])

    def test_sides_that_share_one_line_are_one_group_and_adjacent_sides_are_not(self):
        touching = report_of(clone(("a.py", 1, 5), ("b.py", 1, 5)), clone(("a.py", 5, 8), ("c.py", 1, 4)))
        answer = self.findings_of(touching, "c.py", lines=4)
        self.assertEqual({f["existing_file"] for f in answer["findings"]}, {"a.py", "b.py"})
        adjacent = report_of(clone(("a.py", 1, 5), ("b.py", 1, 5)), clone(("a.py", 6, 8), ("c.py", 1, 3)))
        answer = self.findings_of(adjacent, "c.py", lines=3)
        self.assertEqual({f["existing_file"] for f in answer["findings"]}, {"a.py"})

    def test_a_derived_pair_with_both_sides_new_is_mirrored_too(self):
        files = ["aaa.py", "mmm.py", "zzz.py"]
        diff = "".join(new_file_case(f)[0] for f in ("mmm.py", "zzz.py"))
        changed = [{"status": "A", "path": "mmm.py"}, {"status": "A", "path": "zzz.py"}]
        answer = self.ok(report_of(*self.star(files)), diff=diff, changed=changed)
        derived = [f for f in answer["findings"] if "derived" in f["reason"]]
        self.assertEqual({(f["new_file"], f["existing_file"]) for f in derived},
                         {("mmm.py", "zzz.py"), ("zzz.py", "mmm.py")})
        self.assertTrue(all(f["reason"].endswith("derived from a clone group of 3 (both sides new, mirrored)")
                            for f in derived))

    def test_sides_that_overlap_in_one_file_are_one_group_and_sides_that_do_not_are_not(self):
        overlapping = report_of(clone(("a.py", 1, 5), ("b.py", 1, 5)), clone(("a.py", 3, 8), ("c.py", 1, 6)))
        answer = self.findings_of(overlapping, "c.py", lines=6)
        # c.py against b.py (derived) and against both overlapping ranges of a.py
        self.assertEqual({f["existing_file"] for f in answer["findings"]}, {"a.py", "b.py"})
        apart = report_of(clone(("a.py", 1, 3), ("b.py", 1, 3)), clone(("a.py", 10, 12), ("c.py", 1, 3)))
        answer = self.findings_of(apart, "c.py", lines=3)
        self.assertEqual([f["existing_file"] for f in answer["findings"]], ["a.py"])
        self.assertEqual(answer["metrics"]["pairs_derived"], 0)

    def test_a_group_of_fifty_sides_is_expanded_and_one_of_fifty_one_is_not(self):
        cap = jscpd_stage.MAX_GROUP_SIDES
        for sides, expanded in ((cap, True), (cap + 1, False)):
            with self.subTest(sides=sides):
                files = [f"f{n:02d}.py" for n in range(sides)]
                answer = self.findings_of(report_of(*self.star(files), sources=sides), files[-1])
                metrics = answer["metrics"]
                self.assertEqual(metrics["groups_not_expanded"], 0 if expanded else 1)
                if expanded:  # the new copy against every other one, listed or derived
                    self.assertEqual(len(answer["findings"]), sides - 1)
                    self.assertEqual(metrics["pairs_derived"], sides * (sides - 1) // 2 - (sides - 1))
                else:  # only jscpd's own pair for it
                    self.assertEqual([f["existing_file"] for f in answer["findings"]], [files[0]])
                    self.assertEqual(metrics["pairs_derived"], 0)


class CommandLineTest(StageCase):
    def argv_of(self, *args):
        self.ok(report_of(), *args)
        return self.detector_call()

    def values(self, argv, flag):
        return [argv[i + 1] for i, a in enumerate(argv) if a == flag]

    def test_the_detector_is_isolated_from_the_case_repository(self):
        self.ok(report_of())
        call = self.detector_call()
        argv = call["argv"]
        # the target is relative (so --ignore globs never see the checkout's ancestors) and is
        # a link to the checkout, in a working directory that is not the checkout
        self.assertEqual(argv[0], jscpd_stage.SCAN_ROOT_LINK)
        self.assertEqual(Path(call["target_real"]), self.checkout)
        self.assertNotEqual(Path(call["cwd"]).resolve(), self.checkout)  # not the repo's own config dir
        self.assertNotIn("--absolute", argv)
        (config,) = self.values(argv, "--config")
        self.assertFalse(Path(config).resolve().is_relative_to(self.checkout))
        (output,) = self.values(argv, "--output")
        self.assertFalse(Path(output).resolve().is_relative_to(self.checkout))
        self.assertEqual(self.values(argv, "--reporters"), ["json"])
        for flag in ("--no-gitignore", "--silent"):
            self.assertIn(flag, argv)
        self.assertEqual(os.listdir(self.checkout), [])  # nothing written into the scanned tree

    def test_thresholds_are_passed_through_and_left_out_when_not_given(self):
        for lines in ("1", "0"):  # 0 is valid for --min-lines: it reports 1-line clones
            argv = self.argv_of("--min-tokens", "7", "--min-lines", lines)
            self.assertEqual((self.values(argv["argv"], "--min-tokens"),
                              self.values(argv["argv"], "--min-lines")), (["7"], [lines]))
        argv = self.argv_of()
        self.assertNotIn("--min-tokens", argv["argv"])
        self.assertNotIn("--min-lines", argv["argv"])

    def test_default_ignores_are_passed_and_extra_ones_are_added(self):
        ignores = self.values(self.argv_of("--ignore", "docs/**", "--ignore", "**/gen_*.py")["argv"], "--ignore")
        self.assertEqual(ignores, [*jscpd_stage.DEFAULT_IGNORES, "docs/**", "**/gen_*.py"])
        for must in ("**/node_modules/**", "**/dist/**", "**/*.min.js", "**/package-lock.json"):
            self.assertIn(must, ignores)

    def test_no_default_ignores_drops_only_the_defaults(self):
        ignores = self.values(self.argv_of("--no-default-ignores", "--ignore", "docs/**")["argv"], "--ignore")
        self.assertEqual(ignores, ["docs/**"])

    def test_ignores_apply_only_below_the_checkout_root(self):
        """A checkout under a directory named `build` (TMPDIR=/x/build/tmp) must still be scanned,
        and the default ignores must still drop `build/`, `node_modules/` and lock files inside it."""
        self.checkout = self.tmp / "build" / "tmp" / "checkout"
        for name in ("app/a.py", "app/b.py", "build/gen.py", "lib/node_modules/dep.py", "poetry.lock"):
            (self.checkout / name).parent.mkdir(parents=True, exist_ok=True)
            (self.checkout / name).write_text("x = 1\n")
        answer = self.ok(report_of(), mode="scan")
        self.assertEqual(answer["metrics"]["files_scanned"], 2)  # app/a.py and app/b.py

    def test_the_default_detector_is_the_pinned_npx_version(self):
        self.assertEqual(jscpd_stage.DEFAULT_JSCPD, ["npx", "--yes", f"jscpd@{jscpd_stage.JSCPD_VERSION}"])
        self.assertRegex(jscpd_stage.JSCPD_VERSION, r"^\d+\.\d+\.\d+$")

    def test_bad_arguments_are_refused_before_anything_runs(self):
        for args, why in ((("--min-tokens", "0"), "at least 1"), (("--min-lines", "-1"), "negative"),
                          (("--ignore", "a,b"), "comma")):
            with self.subTest(args=args):
                proc = self.run_stage(report_of(), *args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(why, proc.stderr)
                self.assertEqual(proc.stdout, "")
        proc = self.run_stage(report_of(), jscpd=[])
        self.assertEqual(proc.returncode, 2)


class FailureTest(StageCase):
    """Every way the detector's answer cannot be trusted is an error exit, never zero findings."""

    def assert_error(self, proc, fragment):
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(fragment, proc.stderr)

    def test_detector_that_is_not_installed(self):
        self.assert_error(self.run_stage(report_of(), jscpd=[str(self.tmp / "no-such-jscpd")]),
                          "cannot run")

    def test_detector_exiting_non_zero(self):
        self.assert_error(self.run_stage(report_of(), mode="exit3"), "jscpd exited 3: fake jscpd: boom")

    def test_detector_writing_no_report(self):
        self.assert_error(self.run_stage(report_of(), mode="noreport"), "wrote no jscpd-report.json")

    def test_report_that_is_not_json(self):
        self.assert_error(self.run_stage(report_of(), mode="notjson"), "is not JSON")

    def test_report_with_the_wrong_shape(self):
        bad = {
            "no duplicates list": {"statistics": {"total": {"sources": 3}}},
            "no sources count": {"statistics": {"total": {}}, "duplicates": []},
            "a clone without tokens": report_of({**clone(("a.py", 1, 2), ("b.py", 1, 2)), "tokens": None}),
            "a side without a name": report_of({**clone(("a.py", 1, 2), ("b.py", 1, 2)), "firstFile": {"start": 1, "end": 2}}),
            "a backwards line range": report_of(clone(("a.py", 5, 2), ("b.py", 1, 2))),
            "a boolean line": report_of(clone(("a.py", True, 2), ("b.py", 1, 2))),
        }
        for why, report in bad.items():
            with self.subTest(why):
                self.assert_error(self.run_stage(report, mode="verbatim"), "jscpd-report.json")

    def test_a_file_outside_the_checkout(self):
        report = report_of(clone((str(self.tmp / "elsewhere.py"), 1, 3), ("/etc/hosts", 1, 3)))
        self.assert_error(self.run_stage(report, mode="verbatim"), "is outside the checkout")

    def test_zero_files_scanned_is_an_error_not_an_arm_that_found_nothing(self):
        self.assert_error(self.run_stage(report_of(sources=0)), "scanned no file")

    def test_the_zero_files_message_names_the_thresholds_as_a_possible_cause(self):
        proc = self.run_stage(report_of(sources=0), "--min-tokens", "1000", "--min-lines", "2")
        self.assert_error(proc, "--min-tokens 1000, --min-lines 2")
        self.assertIn("too small for the thresholds", proc.stderr)
        self.assertIn("--min-tokens (jscpd default)", self.run_stage(report_of(sources=0)).stderr)

    def test_a_diff_that_names_a_file_the_harness_did_not_list(self):
        self.assert_error(self.run_stage(report_of(), changed=CHANGED[:1]), "not one of the changed files")

    def test_a_changed_file_that_is_missing_from_the_diff(self):
        changed = [*CHANGED, {"status": "A", "path": "app/ghost.py"}]
        self.assert_error(self.run_stage(report_of(), changed=changed), "app/ghost.py")


class EndToEndTest(HarnessCase):
    """The real harness on the demo repo, with the fake detector reporting what real jscpd 5.4.3
    reports there at --min-tokens 10 --min-lines 1: the planted `clamp` pair (app/helpers.py
    against app/report.py, both new), the `fmt` pair (app/report.py against lib/dates.py) and the
    `tz-rule` pair (app/report.py against lib/rules.py)."""

    REPORT = report_of(
        clone(("app/helpers.py", 1, 2), ("app/report.py", 19, 20), tokens=20, lines=2),
        clone(("app/report.py", 6, 7), ("lib/dates.py", 4, 5), tokens=11, lines=2),
        clone(("app/report.py", 14, 16), ("lib/rules.py", 4, 6), tokens=11, lines=3))

    def setUp(self):
        super().setUp()
        self.fake = self.tmp / "fake_jscpd.py"
        self.fake.write_text(FAKE_JSCPD)
        self.report_file = self.tmp / "report.json"
        self.report_file.write_text(json.dumps(self.REPORT))
        self.env = dict(os.environ, FAKE_JSCPD_LOG=str(self.tmp / "fake.log"),
                        FAKE_JSCPD_REPORT=str(self.report_file))
        self.arms = self.arms_file([["{py}", "{harness}/jscpd_stage.py", "--jscpd",
                                     sys.executable, str(self.fake)]], names=["jscpd"])

    def run_case(self, mutate=None):
        proc = self.ok(self.cases_file(mutate), self.arms, env=self.env)
        (run,) = self.runs_of(proc.results, arm="jscpd")
        return proc, run

    def test_the_planted_duplicates_are_caught(self):
        proc, run = self.run_case()
        self.assertEqual(run["status"], "ok", run)
        self.assertEqual(sorted(run["caught_deterministic"]), ["clamp", "fmt", "tz-rule"])
        # no lines on the existing side and no symbols from jscpd: these two cannot be matched
        self.assertEqual(sorted(run["missed"]), ["slug", "tz-const"])
        # the harness summed the stage's metrics; the clamp pair is both-new: one extra finding
        metrics = proc.results["arms"]["jscpd"]["totals"]["metrics"]
        self.assertEqual((metrics["clone_pairs_total"], metrics["clone_pairs_kept"],
                          metrics["mirrored_findings"]), (3, 3, 1))
        # the other orientation of the clamp pair matches nothing: that is what the metric counts
        (unmatched,) = run["unmatched"].values()
        self.assertEqual(len(unmatched["findings"]), 1)
        self.assertTrue(unmatched["findings"][0]["reason"].endswith("(both sides new, mirrored)"))

    def test_the_planted_pair_is_caught_whichever_side_the_cases_file_calls_new(self):
        def swap_clamp(case):
            clamp = next(e for e in case["expected"] if e["id"] == "clamp")
            clamp.update(new_file="app/helpers.py", new_symbol="clamp", new_lines=[1, 2],
                         existing_file="app/report.py", existing_symbol="clamp_value",
                         existing_lines=[19, 20])
        _, run = self.run_case(swap_clamp)
        self.assertIn("clamp", run["caught_deterministic"])


if __name__ == "__main__":
    unittest.main()

"""Tests for .claude/scripts/dup-eval/: the duplicate-detection eval harness, its fake stage
and its read-only reviewer stage.
Run: python3 -m unittest discover -s tests

The fixture is the synthetic repository demo.py writes (two commits, the second repeats code
from the first). Stages are the fake stage or a fake `claude` on PATH: no network, no model.
Every harness run passes --allow-temp-out because the tests write under the temp dir, except
the ones that check it is refused."""

import ast
import copy
import importlib.util
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
HARNESS = REPO_ROOT / ".claude" / "scripts" / "dup-eval"


def load_script(name):
    """Import a script from the harness folder by path: it is not a package, so it is not on sys.path."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HARNESS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # demo.py finds dup_eval here instead of loading a second copy
    spec.loader.exec_module(module)
    return module


dup_eval = load_script("dup_eval")
demo = load_script("demo")
FAKE_STAGE = HARNESS / "fake_stage.py"
REVIEWER = HARNESS / "reviewer_stage.py"


def fake(mode, *extra):
    return [sys.executable, str(FAKE_STAGE), "--mode", mode, *extra]


def snapshot(repo):
    """Everything about a clone a harness run must leave alone."""
    repo = Path(repo)

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout

    files = {str(p.relative_to(repo)): p.read_bytes()
             for p in sorted(repo.rglob("*")) if p.is_file() and ".git" not in p.relative_to(repo).parts}
    return {
        "head": (repo / ".git" / "HEAD").read_bytes(),
        "index": (repo / ".git" / "index").read_bytes(),
        "files": files,
        "stash": git("stash", "list"),
        "worktrees": git("worktree", "list"),
        "refs": git("for-each-ref"),
        "git_dir": sorted(str(p.relative_to(repo)) for p in (repo / ".git").rglob("*") if p.is_file()),
    }


class HarnessCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._fixture_dir = tempfile.TemporaryDirectory()
        cls.fx = demo.build(Path(cls._fixture_dir.name) / "fx")

    @classmethod
    def tearDownClass(cls):
        cls._fixture_dir.cleanup()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.scratch = self.tmp / "scratch"  # TMPDIR of the harness: where its checkouts go
        self.scratch.mkdir()
        self.counter = 0

    def tearDown(self):
        self._tmp.cleanup()

    # -- file builders
    def write(self, name, data):
        self.counter += 1
        path = self.tmp / f"{self.counter}-{name}"
        path.write_text(json.dumps(data))
        return path

    def cases_file(self, mutate=None, cases=None):
        cases = cases if cases is not None else [copy.deepcopy(self.fx["case"])]
        if mutate:
            for case in cases:
                mutate(case)
        return self.write("cases.json", {"cases": cases})

    def arms_file(self, *stages_per_arm, names=None, needs_base=False, timeout=60):
        arms = []
        for i, stages in enumerate(stages_per_arm):
            arms.append({"name": names[i] if names else ("fake" if i == 0 else f"fake{i}"),
                         "needs_base": needs_base,
                         "stages": [{"command": argv, "timeout": timeout} for argv in stages]})
        return self.write("arms.json", {"arms": arms})

    # -- running
    def harness(self, cases, arms, *extra, out=None, allow_temp=True, env=None):
        out = out or self.tmp / "out"
        env = dict(os.environ if env is None else env, TMPDIR=str(self.scratch))
        cmd = [sys.executable, str(HARNESS / "dup_eval.py"), "--cases", str(cases), "--arms", str(arms),
               "--out", str(out), *extra]
        if allow_temp:
            cmd.append("--allow-temp-out")
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
        proc.out = Path(out)
        return proc

    def ok(self, *args, **kwargs):
        proc = self.harness(*args, **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc.results = json.loads((proc.out / "results.json").read_text())
        proc.summary = (proc.out / "summary.md").read_text()
        return proc

    def runs_of(self, results, arm="fake", case="demo-pr"):
        return results["arms"][arm]["cases"][case]["runs"]

    def assert_no_checkout_left(self):
        self.assertEqual(list(self.scratch.iterdir()), [], "a dup-eval-* checkout was left behind")


class ScoringTest(HarnessCase):
    """Fake stage findings against the demo repo: exact numbers."""

    def test_demo_run_with_labels_reports_each_outcome(self):
        proc = self.ok(self.fx["cases"], self.fx["arms"], "--labels", str(self.fx["labels"]))
        run = self.runs_of(proc.results)[0]
        self.assertTrue(proc.results["complete"])
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["caught_deterministic"], ["fmt", "slug", "tz-const"])
        self.assertEqual(run["caught_adjudicated"], ["tz-rule"])
        self.assertEqual(run["missed"], ["clamp"])
        # the second finding on the constant is redundant, not unmatched
        (redundant,) = run["redundant"].values()
        self.assertEqual([f["reason"] for f in redundant], ["the same constant again, worded differently"])
        labels = sorted(str(v["label"]) for v in run["unmatched"].values())
        self.assertEqual(labels, ["None", "real"])
        row = next(line for line in proc.summary.splitlines() if line.startswith("| fake |"))
        # det caught / expected, adjudicated, unmatched real / false / unlabelled, errors
        self.assertTrue(row.startswith("| fake | 3 / 5 | 1 | 1 | 0 | 1 | 0 |"), row)

    def test_without_labels_nothing_is_adjudicated(self):
        proc = self.ok(self.fx["cases"], self.fx["arms"])
        run = self.runs_of(proc.results)[0]
        self.assertEqual(run["caught_adjudicated"], [])
        self.assertEqual(run["missed"], ["tz-rule", "clamp"])
        self.assertEqual(proc.results["arms"]["fake"]["totals"]["unmatched_unlabelled"], 3)

    def test_expected_entries_carry_kind_and_outside_diff(self):
        proc = self.ok(self.fx["cases"], self.fx["arms"], "--labels", str(self.fx["labels"]))
        table = proc.results["arms"]["fake"]["cases"]["demo-pr"]["expected"]
        self.assertEqual((table["fmt"]["kind"], table["fmt"]["outside_diff"]), ("helper", True))
        self.assertEqual((table["clamp"]["kind"], table["clamp"]["outside_diff"]), ("helper", False))
        self.assertEqual((table["tz-rule"]["kind"], table["tz-rule"]["outside_diff"]), ("rule", None))
        self.assertEqual(table["fmt"]["caught_deterministic"], 1)
        self.assertEqual(table["tz-rule"]["caught_adjudicated"], 1)

    def test_summary_splits_caught_by_outside_diff(self):
        proc = self.ok(self.fx["cases"], self.fx["arms"], "--labels", str(self.fx["labels"]))
        # true: fmt, slug, tz-const all caught. false: clamp missed. absent: tz-rule, adjudicated only.
        self.assertIn("| fake | 3 / 3 | 0 / 1 | 0 / 1 + 1 adj |", proc.summary)
        totals = proc.results["arms"]["fake"]["totals"]["by_outside_diff"]
        self.assertEqual(totals["absent"], {"expected": 1, "caught_deterministic": 0, "caught_adjudicated": 1})

    def test_summary_prints_to_stdout_and_matches_the_file(self):
        proc = self.ok(self.fx["cases"], self.fx["arms"])
        self.assertEqual(proc.stdout, proc.summary)  # nothing but the summary on stdout
        self.assertIn("fake / demo-pr / run 1: ok", proc.stderr)  # progress goes to stderr

    def test_runs_table_counts_catches_per_expected_duplicate(self):
        arms = self.arms_file([fake("flaky", "--state", str(self.tmp / "state")), ])
        proc = self.ok(self.fx["cases"], arms, "--runs", "3", "--labels", str(self.fx["labels"]))
        table = proc.results["arms"]["fake"]["cases"]["demo-pr"]["expected"]
        self.assertEqual(table["fmt"], {**table["fmt"], "caught_deterministic": 2, "ok_runs": 2, "errors": 1})
        self.assertIn("| demo-pr/fmt | det 2 + adj 0 / 2, 1 err |", proc.summary)
        self.assertIn("| demo-pr/tz-rule | det 0 + adj 2 / 2, 1 err |", proc.summary)
        statuses = [r["status"] for r in self.runs_of(proc.results)]
        self.assertEqual(statuses, ["error", "ok", "ok"])

    def test_extra_keys_in_cases_and_expected_are_ignored(self):
        def add_keys(case):
            case["pr"], case["something_new"] = 7, {"a": 1}
            for e in case["expected"]:
                e["source"], e["something_new"] = "review", [1]

        self.ok(self.cases_file(add_keys), self.fx["arms"])

    def test_two_cases_for_one_pull_request_are_scored_separately(self):
        first = copy.deepcopy(self.fx["case"])
        second = copy.deepcopy(self.fx["case"])
        second["id"] = "demo-pr-round2"
        second["expected"] = [e for e in second["expected"] if e["id"] in ("fmt", "slug")]
        proc = self.ok(self.cases_file(cases=[first, second]), self.fx["arms"])
        cases = proc.results["arms"]["fake"]["cases"]
        self.assertEqual(cases["demo-pr"]["runs"][0]["caught_deterministic"], ["fmt", "slug", "tz-const"])
        self.assertEqual(cases["demo-pr-round2"]["runs"][0]["caught_deterministic"], ["fmt", "slug"])
        self.assertEqual(cases["demo-pr-round2"]["runs"][0]["missed"], [])
        # the findings the second case's expected list does not know are unmatched there
        self.assertEqual(proc.results["arms"]["fake"]["totals"]["expected"], 7)

    def test_arm_and_case_filters(self):
        arms = self.arms_file([fake("demo")], [fake("empty")], names=["a", "b"])
        proc = self.ok(self.fx["cases"], arms, "--arm", "b")
        self.assertEqual(list(proc.results["arms"]), ["b"])
        bad = self.harness(self.fx["cases"], arms, "--arm", "nope", out=self.tmp / "out2")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--arm nope", bad.stderr)

    def test_absolute_paths_under_the_checkout_score_as_caught(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("abspath")]))
        self.assertEqual(self.runs_of(proc.results)[0]["caught_deterministic"], ["fmt"])


class MatchingRuleTest(unittest.TestCase):
    """The scoring rule on its own, one edge case each."""

    @staticmethod
    def finding(**kw):
        base = {"new_file": "n.py", "existing_file": "e.py", "reason": "r"}
        return {**base, **kw}

    @staticmethod
    def expected(eid="x", **kw):
        base = {"id": eid, "new_file": "n.py", "existing_file": "e.py", "kind": "helper"}
        return {**base, **kw}

    def caught(self, findings, expected, labels=None):
        return dup_eval.score_run(findings, expected, labels or {})

    def test_same_symbol_with_lines_that_differ_matches(self):
        f = self.finding(existing_symbol="f", existing_lines=[1, 2])
        e = self.expected(existing_symbol="f", existing_lines=[50, 60])
        self.assertTrue(dup_eval.matches(f, e))

    def test_different_symbols_do_not_match_even_when_lines_overlap(self):
        f = self.finding(existing_symbol="g", existing_lines=[1, 5])
        e = self.expected(existing_symbol="f", existing_lines=[1, 5])
        self.assertFalse(dup_eval.matches(f, e))

    def test_symbol_without_lines_against_a_lines_only_expected_fails_closed(self):
        f = self.finding(existing_symbol="f")
        e = self.expected(existing_lines=[1, 5])
        self.assertFalse(dup_eval.matches(f, e))

    def test_rule_with_lines_on_both_sides_is_decided_by_overlap(self):
        e = self.expected(kind="rule", existing_lines=[10, 20])
        self.assertTrue(dup_eval.matches(self.finding(existing_lines=[20, 30]), e))
        self.assertFalse(dup_eval.matches(self.finding(existing_lines=[21, 30]), e))

    def test_re_export_in_another_file_does_not_match(self):
        f = self.finding(existing_file="index.py", existing_symbol="f")
        self.assertFalse(dup_eval.matches(f, self.expected(existing_symbol="f")))

    def test_swapped_direction_does_not_match(self):
        f = self.finding(new_file="e.py", existing_file="n.py", existing_symbol="f")
        self.assertFalse(dup_eval.matches(f, self.expected(existing_symbol="f")))

    def test_qualified_symbols_match_on_a_dot_or_colon_boundary_only(self):
        self.assertTrue(dup_eval.symbols_match("utils.formatDate", "formatDate"))
        self.assertTrue(dup_eval.symbols_match("formatDate", "utils.formatDate"))
        self.assertTrue(dup_eval.symbols_match("mod::format_date", "format_date"))
        self.assertFalse(dup_eval.symbols_match("xformatDate", "formatDate"))
        self.assertFalse(dup_eval.symbols_match("formatDate2", "formatDate"))

    def test_matching_beats_greedy_assignment(self):
        both = [self.expected("e1", existing_lines=[1, 10]), self.expected("e2", existing_lines=[8, 20])]
        findings = [self.finding(existing_lines=[8, 10]),  # overlaps both
                    self.finding(existing_lines=[1, 5])]  # overlaps only e1
        run = self.caught(findings, both)
        self.assertEqual(run["caught_deterministic"], ["e1", "e2"])
        self.assertEqual(run["redundant"], {})

    def test_two_findings_on_one_expected_count_once(self):
        e = [self.expected(existing_symbol="f")]
        findings = [self.finding(existing_symbol="f", reason="a"), self.finding(existing_symbol="f", reason="b")]
        run = self.caught(findings, e)
        self.assertEqual(run["caught_deterministic"], ["x"])
        self.assertEqual(sum(len(v) for v in run["redundant"].values()), 1)
        self.assertEqual(run["unmatched"], {})

    def test_adjudication_catches_once_and_the_next_finding_is_redundant(self):
        e = [self.expected(existing_symbol="f")]
        a = self.finding(new_file="other.py", existing_symbol="f")
        b = self.finding(new_file="third.py", existing_symbol="f")
        labels = {dup_eval.finding_key(a): "expected:x", dup_eval.finding_key(b): "expected:x"}
        run = self.caught([a, b], e, labels)
        self.assertEqual((run["caught_deterministic"], run["caught_adjudicated"]), ([], ["x"]))
        self.assertEqual(list(run["redundant"]), [dup_eval.finding_key(b)])

    def test_a_deterministic_catch_is_never_turned_into_an_adjudicated_one(self):
        f = self.finding(existing_symbol="f")
        run = self.caught([f], [self.expected(existing_symbol="f")], {dup_eval.finding_key(f): "expected:x"})
        self.assertEqual((run["caught_deterministic"], run["caught_adjudicated"]), (["x"], []))

    def test_finding_key_ignores_lines_and_reason_but_not_symbols(self):
        a = self.finding(new_symbol="n", existing_symbol="f", existing_lines=[1, 2], reason="one")
        b = self.finding(new_symbol="n", existing_symbol="f", existing_lines=[9, 9], reason="two")
        c = self.finding(new_symbol="n", existing_symbol="g")
        self.assertEqual(dup_eval.finding_key(a), dup_eval.finding_key(b))
        self.assertNotEqual(dup_eval.finding_key(a), dup_eval.finding_key(c))
        self.assertRegex(dup_eval.finding_key(a), r"^[0-9a-f]{12}$")

    def test_findings_sharing_a_key_are_both_kept(self):
        a = self.finding(existing_file="z.py", existing_symbol="q", reason="one")
        b = self.finding(existing_file="z.py", existing_symbol="q", reason="two")
        run = self.caught([a, b], [self.expected(existing_symbol="f")])
        (entry,) = run["unmatched"].values()
        self.assertEqual([f["reason"] for f in entry["findings"]], ["one", "two"])

    def test_normalise_path(self):
        roots = {"/var/x/head", "/private/var/x/head"}
        self.assertEqual(dup_eval.normalise_path("/private/var/x/head/./lib/../lib/a.py", roots), "lib/a.py")
        self.assertEqual(dup_eval.normalise_path("./lib/a.py", roots), "lib/a.py")
        for bad in ("/etc/passwd", "../a.py", "lib/../../a.py", "/var/x/head", ""):
            with self.assertRaises(ValueError, msg=bad):
                dup_eval.normalise_path(bad, roots)

    def test_null_symbols_and_lines_count_as_absent(self):
        findings, _ = dup_eval.parse_stage_output(json.dumps({"findings": [
            {"new_file": "n.py", "existing_file": "e.py", "reason": "r", "new_symbol": None,
             "existing_symbol": None, "new_lines": None, "existing_lines": [1, 2]}]}), set())
        self.assertEqual(findings, [{"new_file": "n.py", "existing_file": "e.py", "reason": "r",
                                     "existing_lines": [1, 2]}])

    def test_stage_output_shape_errors(self):
        good = {"new_file": "n.py", "existing_file": "e.py", "reason": "r"}
        for bad in ("[]", '{"findings": {}}', '{"findings": [], "extra": 1}',
                    json.dumps({"findings": [{**good, "existing_lines": [3, 1]}]}),
                    json.dumps({"findings": [{**good, "confidence": 1}]}),
                    json.dumps({"findings": [], "metrics": {"a": True}}),
                    json.dumps({"findings": [], "metrics": {"a": "1"}}), "nope"):
            with self.assertRaises(ValueError, msg=bad):
                dup_eval.parse_stage_output(bad, set())

    def test_placeholders_in_stage_commands(self):
        got = dup_eval.expand("{harness}/x:{arms_dir}", Path("/arms"))
        self.assertEqual(got, f"{dup_eval.HARNESS_DIR}/x:/arms")
        self.assertTrue(dup_eval.expand("{py}", Path("/arms")))


class StageErrorTest(HarnessCase):
    def assert_error_run(self, proc, why):
        run = self.runs_of(proc.results)[0]
        self.assertEqual(run["status"], "error")
        self.assertIn(why, run["error"])
        # never a zero: not caught, not missed, not expected
        self.assertNotIn("missed", run)
        self.assertNotIn("caught_deterministic", run)
        row = next(line for line in proc.summary.splitlines() if line.startswith("| fake |"))
        self.assertTrue(row.startswith("| fake | 0 / 0 | 0 | 0 | 0 | 0 | 1 |"), row)
        self.assert_no_checkout_left()

    def test_stage_exiting_non_zero_is_an_error(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("fail")]))
        self.assert_error_run(proc, "exit code 1")
        meta = json.loads((proc.out / "raw/fake/demo-pr/run-1/stage-1.meta.json").read_text())
        self.assertEqual(meta["exit_code"], 1)
        self.assertIn("failing on purpose", (proc.out / "raw/fake/demo-pr/run-1/stage-1.stderr").read_text())

    def test_stage_past_its_timeout_is_an_error_and_is_killed(self):
        pidfile = self.tmp / "pid"
        started = time.monotonic()
        proc = self.ok(self.fx["cases"], self.arms_file([fake("sleep", "--pidfile", str(pidfile))], timeout=1))
        self.assertLess(time.monotonic() - started, 30)
        self.assert_error_run(proc, "timed out after 1s")
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pidfile.read_text()), 0)

    def test_stage_that_cannot_start_is_an_error(self):
        proc = self.ok(self.fx["cases"], self.arms_file([[str(self.tmp / "no-such-binary")]]))
        self.assert_error_run(proc, "cannot start")

    def test_invalid_stage_output_is_an_error(self):
        for mode, why in (("notjson", "not JSON"), ("badfinding", "missing existing_file"),
                          ("badmetrics", "metrics must be")):
            with self.subTest(mode=mode):
                out = self.tmp / f"out-{mode}"
                proc = self.ok(self.fx["cases"], self.arms_file([fake(mode)]), out=out)
                self.assert_error_run(proc, why)

    def test_a_failure_writing_the_runs_files_is_an_error_run_not_a_traceback(self):
        out = self.tmp / "raw-out"
        (out / "raw/fake/demo-pr/run-1/stage-1.stdout").mkdir(parents=True)  # makes the write fail
        arm = {"name": "fake", "needs_base": False, "stages": [{"command": fake("empty"), "timeout": 60}]}
        with mock.patch.object(tempfile, "tempdir", str(self.scratch)):
            record, findings = dup_eval.execute_run(self.fx["case"], arm, 1, self.tmp, out)
        self.assertEqual(record["status"], "error")
        self.assertIn("writing the run's files", record["error"])
        self.assertIsNone(findings)
        self.assert_no_checkout_left()

    def test_an_expected_path_dropped_by_export_ignore_is_an_error_not_a_miss(self):
        fx = demo.build(self.tmp / "fx-ignore")
        (fx["repo"] / ".gitattributes").write_text("lib/rules.py export-ignore\n")
        demo.run_git(fx["repo"], "add", "-A")
        demo.run_git(fx["repo"], "commit", "-q", "-m", "ignore")
        head = demo.run_git(fx["repo"], "rev-parse", "HEAD")
        cases = self.cases_file(lambda c: c.update(repo=str(fx["repo"]), base_sha=fx["base_sha"], head_sha=head))
        proc = self.ok(cases, self.arms_file([fake("demo")]))
        self.assert_error_run(proc, "lib/rules.py is missing from the checkout (export-ignore")
        self.assertFalse((proc.out / "raw/fake/demo-pr/run-1/stage-1.stdout").exists())  # no stage was paid for

    def test_a_failing_first_stage_skips_the_second(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("fail"), fake("echo-previous")]))
        self.assertIn("stage 1", self.runs_of(proc.results)[0]["error"])
        self.assertFalse((proc.out / "raw/fake/demo-pr/run-1/stage-2.stdout").exists())


class StageInputTest(HarnessCase):
    def dump(self, **arm_kwargs):
        dump = self.tmp / "dump.json"
        self.ok(self.fx["cases"], self.arms_file([fake("empty", "--dump", str(dump))], **arm_kwargs))
        return json.loads(dump.read_text())

    def test_stage_never_sees_the_answers_or_the_clone(self):
        payload = self.dump()
        self.assertEqual(set(payload) - {"_cwd", "_has_git", "_files"}, {"case", "previous_findings"})
        self.assertEqual(set(payload["case"]),
                         {"id", "base_sha", "head_sha", "checkout", "diff", "changed_files"})
        text = json.dumps(payload)
        self.assertNotIn("expected", text)
        self.assertNotIn("format_day", text.split('"diff"')[0])  # not as an answer key
        self.assertNotIn(str(self.fx["repo"]), text)
        self.assertNotIn("outside_diff", text)

    def test_stage_gets_the_diff_the_changed_files_and_the_head_tree_as_cwd(self):
        payload = self.dump()
        case = payload["case"]
        self.assertIsNone(payload["previous_findings"])
        self.assertIn("+def format_date(value):", case["diff"])
        self.assertNotIn("def format_day", case["diff"])  # the original is outside the diff
        self.assertEqual({(c["status"], c["path"]) for c in case["changed_files"]},
                         {("A", "app/report.py"), ("A", "app/helpers.py")})
        self.assertEqual(os.path.realpath(payload["_cwd"]), os.path.realpath(case["checkout"]))
        self.assertFalse(payload["_has_git"])  # no history to read the fix commit from
        self.assertIn("./app/report.py", payload["_files"])
        self.assertIn("./lib/dates.py", payload["_files"])

    def test_changed_files_report_renames_and_copies_with_their_old_path(self):
        repo = self.tmp / "renames"
        repo.mkdir()
        demo.run_git(repo, "init", "-q", "-b", "main")
        body = "".join(f"line {i}\n" for i in range(30))
        (repo / "old.py").write_text(body)
        (repo / "gone.py").write_text("x\n")
        demo.run_git(repo, "add", "-A")
        demo.run_git(repo, "commit", "-q", "-m", "base")
        base = demo.run_git(repo, "rev-parse", "HEAD")
        demo.run_git(repo, "mv", "old.py", "new.py")
        demo.run_git(repo, "rm", "-q", "gone.py")
        (repo / "added.py").write_text("y\n")
        demo.run_git(repo, "add", "-A")
        demo.run_git(repo, "commit", "-q", "-m", "head")
        head = demo.run_git(repo, "rev-parse", "HEAD")
        _, changed = dup_eval.history({"repo": str(repo), "base_sha": base, "head_sha": head})
        self.assertEqual(sorted(changed, key=lambda c: c["path"]), [
            {"status": "A", "path": "added.py"},
            {"status": "D", "path": "gone.py"},
            {"status": "R100", "path": "new.py", "old_path": "old.py"}])

    def test_base_tree_is_only_given_to_arms_that_ask_for_it(self):
        self.assertNotIn("base_dir", self.dump()["case"])
        seen = self.tmp / "base-listing.txt"
        # the stage lists the base tree itself, because the checkout is gone after the run
        script = self.tmp / "list_base.py"
        script.write_text("import json, os, sys\n"
                          "case = json.load(sys.stdin)['case']\n"
                          f"open({str(seen)!r}, 'w').write('\\n'.join(sorted(\n"
                          "    os.path.join(d, f) for d, _, fs in os.walk(case['base_dir']) for f in fs)))\n"
                          "print(json.dumps({'findings': []}))\n")
        arms = self.arms_file([[sys.executable, str(script)]], needs_base=True)
        self.ok(self.fx["cases"], arms, out=self.tmp / "out-base")
        listing = seen.read_text()
        self.assertIn("lib/dates.py", listing)
        self.assertNotIn("app/report.py", listing)  # the base tree predates the PR

    def test_second_stage_receives_the_first_stages_findings(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("demo"), fake("echo-previous")]),
                       "--labels", str(self.fx["labels"]))
        run = self.runs_of(proc.results)[0]
        self.assertEqual(run["caught_deterministic"], ["fmt", "slug", "tz-const"])
        self.assertEqual([s["metrics"] for s in run["stages"]],
                         [{"total_cost_usd": 0.0125, "num_turns": 3}, {"previous_count": 7}])

    def test_metrics_are_summed_per_arm_and_shown_as_columns(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("demo"), fake("echo-previous")]), "--runs", "2")
        self.assertEqual(proc.results["arms"]["fake"]["totals"]["metrics"],
                         {"total_cost_usd": 0.025, "num_turns": 6, "previous_count": 14})
        header = next(line for line in proc.summary.splitlines() if line.startswith("| Arm | Caught"))
        self.assertTrue(header.endswith("| num_turns | previous_count | total_cost_usd |"), header)
        row = next(line for line in proc.summary.splitlines() if line.startswith("| fake |"))
        self.assertTrue(row.endswith("| 6 | 14 | 0.025 |"), row)

    def test_errored_runs_still_count_their_wall_time_and_metrics(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("demo"), fake("fail")]))
        totals = proc.results["arms"]["fake"]["totals"]
        self.assertEqual((totals["errors"], totals["expected"], totals["caught_deterministic"]), (1, 0, 0))
        self.assertEqual(totals["metrics"], {"total_cost_usd": 0.0125, "num_turns": 3})  # stage 1 was paid for
        self.assertGreater(totals["wall_seconds"], 0)

    def test_raw_output_of_every_stage_is_kept(self):
        proc = self.ok(self.fx["cases"], self.arms_file([fake("demo"), fake("echo-previous")]))
        for j in (1, 2):
            base = proc.out / f"raw/fake/demo-pr/run-1/stage-{j}"
            self.assertEqual(len(json.loads(base.with_suffix(".stdout").read_text())["findings"]), 7)
            self.assertEqual(json.loads(base.with_suffix(".meta.json").read_text())["exit_code"], 0)


class CloneUntouchedTest(HarnessCase):
    def test_clone_is_byte_identical_after_a_passing_run_and_a_failing_one(self):
        for label, stage in (("pass", fake("demo")), ("fail", fake("fail"))):
            with self.subTest(label):
                before = snapshot(self.fx["repo"])
                self.ok(self.fx["cases"], self.arms_file([stage]), out=self.tmp / f"out-{label}")
                self.assertEqual(snapshot(self.fx["repo"]), before)
                self.assert_no_checkout_left()

    def interrupted_run(self, sig, mode, *stage_args, harness_args=()):
        """Start the harness on a stage that hangs, send `sig` once it runs; returns the out dir."""
        pidfile = self.tmp / "pid"
        arms = self.arms_file([fake(mode, "--pidfile", str(pidfile), *stage_args)])
        cmd = [sys.executable, str(HARNESS / "dup_eval.py"), "--cases", str(self.fx["cases"]),
               "--arms", str(arms), "--out", str(self.tmp / "out"), "--allow-temp-out", *harness_args]
        proc = subprocess.Popen(cmd, env=dict(os.environ, TMPDIR=str(self.scratch)),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while not (pidfile.exists() and pidfile.read_text()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(pidfile.exists(), "the stage never started")
            self.assertTrue(any(self.scratch.iterdir()), "no checkout while the stage runs")
            stage_pid = int(pidfile.read_text())
            proc.send_signal(sig)
            self.assertNotEqual(proc.wait(timeout=30), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(stage_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        with self.assertRaises(ProcessLookupError):
            os.kill(stage_pid, 0)
        self.assert_no_checkout_left()
        return self.tmp / "out"

    def test_sigterm_kills_the_stage_and_removes_the_checkout(self):
        self.interrupted_run(signal.SIGTERM, "sleep")

    def test_sighup_kills_the_stage_and_removes_the_checkout(self):
        # a dropped terminal sends SIGHUP; the stage runs in its own session, so it would be orphaned
        self.interrupted_run(signal.SIGHUP, "sleep")

    def test_an_interrupted_run_still_writes_the_runs_that_finished(self):
        out = self.interrupted_run(signal.SIGTERM, "hang-second", "--state", str(self.tmp / "state"),
                                   harness_args=["--runs", "2"])
        results = json.loads((out / "results.json").read_text())
        self.assertFalse(results["complete"])
        runs = self.runs_of(results)
        self.assertEqual([r["status"] for r in runs], ["ok"])
        self.assertEqual(runs[0]["caught_deterministic"], ["fmt", "slug", "tz-const"])
        self.assertIn("Incomplete", (out / "summary.md").read_text())


class ValidationTest(HarnessCase):
    def assert_refused(self, proc, *fragments):
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        for fragment in fragments:
            self.assertIn(fragment, proc.stderr)
        self.assertFalse((proc.out / "results.json").exists())

    def refuse_case(self, mutate, *fragments):
        proc = self.harness(self.cases_file(mutate), self.fx["arms"])
        self.assert_refused(proc, *fragments)

    def test_each_bad_case_field_is_named_with_the_case_id(self):
        def swap_shas(case):
            case["base_sha"], case["head_sha"] = case["head_sha"], case["base_sha"]

        def drop_evidence(case):
            case["expected"][0].pop("existing_symbol")
            case["expected"][0].pop("existing_lines")

        problems = [
            (lambda c: c.update(head_sha="0" * 40), "case demo-pr: field head_sha"),
            (lambda c: c.update(head_sha="not-a-sha"), "case demo-pr: field head_sha"),
            (swap_shas, "case demo-pr: field base_sha: is not an ancestor"),
            (lambda c: c.update(repo="relative/path"), "case demo-pr: field repo"),
            (lambda c: c["expected"][0].update(new_file="app/nope.py"),
             "case demo-pr: field expected[0].new_file: app/nope.py is not in the head tree"),
            (lambda c: c["expected"][1].update(existing_file="/abs.py"), "field expected[1].existing_file"),
            (drop_evidence, "case demo-pr: field expected[0]: the existing side needs"),
            (lambda c: c["expected"][0].update(kind="widget"), "field expected[0].kind"),
            (lambda c: c["expected"][3].update(existing_symbol="display_timezone", existing_lines=None),
             "field expected[3].existing_lines: a rule has no symbol"),
            (lambda c: c["expected"][0].update(existing_lines=[5, 2]), "field expected[0].existing_lines"),
            (lambda c: c["expected"][0].update(new_symbol=3), "field expected[0].new_symbol"),
            (lambda c: c["expected"][1].update(id="fmt"), "field expected[1].id: duplicate"),
            (lambda c: c["expected"][0].update(outside_diff="yes"), "field expected[0].outside_diff"),
            (lambda c: c.update(id="a/b"), "field id"),
            (lambda c: c.pop("id"), "case #0: field id"),
        ]
        for mutate, fragment in problems:
            with self.subTest(fragment):
                self.refuse_case(mutate, fragment)

    def test_duplicate_case_ids_are_refused(self):
        cases = [copy.deepcopy(self.fx["case"]), copy.deepcopy(self.fx["case"])]
        proc = self.harness(self.cases_file(cases=cases), self.fx["arms"])
        self.assert_refused(proc, "case demo-pr: field id: duplicate case id")

    def test_a_case_without_base_sha_is_skipped_not_crashed(self):
        second = copy.deepcopy(self.fx["case"])
        second["id"] = "whole-repo"
        second.pop("base_sha")
        proc = self.ok(self.cases_file(cases=[copy.deepcopy(self.fx["case"]), second]), self.fx["arms"])
        self.assertEqual(proc.results["cases_skipped"],
                         [{"case": "whole-repo", "reason": "whole-repository mode not implemented"}])
        self.assertNotIn("whole-repo", proc.results["arms"]["fake"]["cases"])
        self.assertIn("case whole-repo skipped", proc.summary)

    def test_bad_arms_are_refused(self):
        stage = {"command": ["x"], "timeout": 5}
        bad = [({"name": "a", "stages": []}, "arm a: field stages"),
               ({"name": "a", "stages": [{"command": []}]}, "arm a: field stages[0].command"),
               ({"name": "a", "stages": [{"command": ["x"], "timeout": 0}]}, "arm a: field stages[0].timeout"),
               ({"name": "a/b", "stages": [stage]}, "field name"),
               ({"name": "a", "needs_base": "yes", "stages": [stage]}, "field needs_base"),
               ({"name": "a", "stages": [{"command": "x --y"}]}, "field stages[0].command")]
        for arm, fragment in bad:
            with self.subTest(fragment):
                proc = self.harness(self.fx["cases"], self.write("arms.json", {"arms": [arm]}))
                self.assert_refused(proc, fragment)

    def test_bad_labels_are_refused_and_unknown_arm_or_case_labels_are_ignored(self):
        key = self.fx["keys"][0]
        proc = self.harness(self.fx["cases"], self.fx["arms"],
                            "--labels", str(self.write("l.json", {f"fake/demo-pr/{key}": "expected:nope"})))
        self.assert_refused(proc, f"label fake/demo-pr/{key}", "no expected id 'nope'")
        proc = self.harness(self.fx["cases"], self.fx["arms"],
                            "--labels", str(self.write("l.json", {f"fake/demo-pr/{key}": "maybe"})),
                            out=self.tmp / "out2")
        self.assert_refused(proc, "value must be real, false or expected:<id>")
        proc = self.ok(self.fx["cases"], self.fx["arms"], "--labels", str(self.write("l.json", {
            f"gone/demo-pr/{key}": "real", f"fake/gone/{key}": "expected:nope"})), out=self.tmp / "out3")
        self.assertIn("unknown arm, ignored", proc.stderr)
        self.assertIn("unknown case, ignored", proc.stderr)

    def test_out_inside_the_clone_is_refused(self):
        proc = self.harness(self.fx["cases"], self.fx["arms"], out=self.fx["repo"] / "results")
        self.assert_refused(proc, "inside the clone of case demo-pr")
        self.assertFalse((self.fx["repo"] / "results").exists())

    def test_out_inside_this_repo_is_refused(self):
        out = REPO_ROOT / "dup-eval-test-out"
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        proc = self.harness(self.fx["cases"], self.fx["arms"], out=out)
        self.assert_refused(proc, "is inside this repo")
        self.assertFalse(out.exists())

    def test_out_under_dev_shm_is_refused(self):
        out = Path("/dev/shm/dup-eval-test-out")
        proc = self.harness(self.fx["cases"], self.fx["arms"], out=out, allow_temp=False)
        self.assert_refused(proc, "is under a temp directory")
        self.assertFalse(out.exists())

    def test_nothing_to_evaluate_exits_non_zero_and_writes_nothing(self):
        no_cases, no_arms = self.write("c.json", {"cases": []}), self.write("a.json", {"arms": []})
        runs = (("only-skipped", self.cases_file(lambda c: c.pop("base_sha")), self.fx["arms"]),
                ("no-cases", no_cases, self.fx["arms"]), ("no-arms", self.fx["cases"], no_arms))
        for label, cases, arms in runs:
            with self.subTest(label):
                out = self.tmp / f"out-{label}"
                proc = self.harness(cases, arms, out=out)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("nothing to evaluate", proc.stderr)
                self.assertFalse(out.exists())

    def test_out_under_a_temp_dir_is_refused_without_the_flag(self):
        # scratch is the harness's own temp root (TMPDIR), so this holds wherever the runner's TMPDIR is
        proc = self.harness(self.fx["cases"], self.fx["arms"], out=self.scratch / "out", allow_temp=False)
        self.assert_refused(proc, "is under a temp directory")

    def test_a_non_empty_out_is_refused_and_left_alone(self):
        out = self.tmp / "occupied"
        out.mkdir()
        (out / "keep.txt").write_text("mine")
        proc = self.harness(self.fx["cases"], self.fx["arms"], out=out)
        self.assert_refused(proc, "not an empty directory")
        self.assertEqual((out / "keep.txt").read_text(), "mine")

    def test_unreadable_or_invalid_json_files_are_refused(self):
        proc = self.harness(self.tmp / "missing.json", self.fx["arms"])
        self.assert_refused(proc, "cases file: cannot read")
        broken = self.tmp / "broken.json"
        broken.write_text("{")
        proc = self.harness(broken, self.fx["arms"], out=self.tmp / "out2")
        self.assert_refused(proc, "is not valid JSON")


class AnnotationTest(unittest.TestCase):
    def test_every_function_in_the_scripts_is_annotated(self):
        """.claude/rules/python.md: annotate parameters and return types."""
        missing = []
        for path in sorted(HARNESS.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                args = node.args
                params = [*args.posonlyargs, *args.args, *args.kwonlyargs,
                          *[a for a in (args.vararg, args.kwarg) if a]]
                if node.returns is None or any(a.annotation is None for a in params
                                               if a.arg not in ("self", "cls")):
                    missing.append(f"{path.name}:{node.lineno} {node.name}")
        self.assertEqual(missing, [])


class ReviewerStageTest(HarnessCase):
    """reviewer_stage.py against a fake `claude` that records what it was given."""

    FAKE_CLAUDE = """#!{python}
import json, os, sys
rec = os.environ["FAKE_CLAUDE_DIR"]
with open(os.path.join(rec, "argv.json"), "w") as fh:
    json.dump(sys.argv[1:], fh)
with open(os.path.join(rec, "stdin.txt"), "w") as fh:
    fh.write(sys.stdin.read())
mode = os.environ.get("FAKE_CLAUDE_MODE", "good")
root = os.getcwd()
good = {{"findings": [{{"new_file": root + "/app/report.py", "new_symbol": "format_date",
                       "new_lines": [6, 7], "existing_file": root + "/lib/dates.py",
                       "existing_symbol": "format_day", "existing_lines": [4, 5],
                       "reason": "same formatting", "confidence": 0.9}}]}}
answers = {{
    "good": "Some prose.\\n```json\\n{{\\"findings\\": []}}\\n```\\nFinal:\\n```json\\n" + json.dumps(good) + "\\n```\\n",
    "zero": "Nothing found.\\n```json\\n{{\\"findings\\": []}}\\n```",
    "nofence": "I found a duplicate in lib/dates.py but forgot the block.",
    "wrongblock": "```json\\n{{\\"results\\": []}}\\n```\\n```json\\n[1, 2]\\n```\\n```json\\nnot json\\n```",
}}
envelope = {{"type": "result", "is_error": mode == "iserror", "result": answers.get(mode, "boom"),
            "total_cost_usd": 0.5, "num_turns": 2, "duration_ms": 1000, "duration_api_ms": 900,
            "ttft_ms": 5, "terminal_reason": "completed",
            "usage": {{"input_tokens": 10, "output_tokens": 20, "cache_creation_input_tokens": 30,
                      "cache_read_input_tokens": 40, "service_tier": "standard"}}}}
if mode == "exit3":
    print("quota exceeded", file=sys.stderr)
    sys.exit(3)
if mode == "notjson":
    print("<html>")
    sys.exit(0)
if mode == "noresult":
    del envelope["result"]
print(json.dumps(envelope))
"""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        claude = self.bin / "claude"
        claude.write_text(self.FAKE_CLAUDE.format(python=sys.executable))
        claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
        self.rec = self.tmp / "rec"
        self.rec.mkdir()
        self.prompt = self.tmp / "prompt.md"
        self.prompt.write_text("Review this.\n{diff}\nFiles:\n{changed_files}\n"
                               "{base_sha}..{head_sha} in {checkout}\nkeep {other} and {{x}}\n")
        self.workdir = self.tmp / "work"
        self.workdir.mkdir()
        self.case = {"case": {"id": "c", "base_sha": "a" * 40, "head_sha": "b" * 40,
                              "checkout": str(self.workdir), "diff": "+x = {checkout} {other} {diff}\n",
                              "changed_files": [{"status": "A", "path": "a.py"},
                                                {"status": "R100", "path": "new.py", "old_path": "old.py"}]},
                     "previous_findings": None}

    def env(self, mode="good"):
        return dict(os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                    FAKE_CLAUDE_DIR=str(self.rec), FAKE_CLAUDE_MODE=mode)

    def stage(self, mode="good", *extra, prompt=None, case=None):
        cmd = [sys.executable, str(REVIEWER), "--prompt", str(prompt or self.prompt),
               "--model", "haiku", "--effort", "low", *extra]
        return subprocess.run(cmd, input=json.dumps(case or self.case), capture_output=True, text=True,
                              cwd=self.workdir, env=self.env(mode), timeout=60)

    def argv(self):
        return json.loads((self.rec / "argv.json").read_text())

    def test_good_answer_gives_the_last_findings_block_and_the_metrics(self):
        proc = self.stage()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        (finding,) = out["findings"]
        self.assertEqual(finding["new_symbol"], "format_date")
        self.assertNotIn("confidence", finding)  # only schema fields leave the stage
        self.assertEqual(out["metrics"], {
            "total_cost_usd": 0.5, "num_turns": 2, "duration_ms": 1000, "duration_api_ms": 900,
            "input_tokens": 10, "output_tokens": 20, "cache_creation_input_tokens": 30,
            "cache_read_input_tokens": 40})

    def test_an_empty_findings_block_is_a_valid_zero(self):
        proc = self.stage("zero")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["findings"], [])

    def test_answers_that_are_not_findings_are_errors_never_zero(self):
        cases = (("nofence", "no findings block"), ("wrongblock", "no findings block"),
                 ("exit3", "claude exited 3"), ("iserror", "claude reported an error"),
                 ("notjson", "claude stdout is not JSON"), ("noresult", "no string result"))
        for mode, why in cases:
            with self.subTest(mode):
                proc = self.stage(mode)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, "")
                self.assertIn(why, proc.stderr)

    def test_prompt_without_diff_placeholder_is_an_error_and_claude_is_not_run(self):
        prompt = self.tmp / "nodiff.md"
        prompt.write_text("Review {changed_files} please\n")
        proc = self.stage(prompt=prompt)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("prompt has no {diff} placeholder", proc.stderr)
        self.assertFalse((self.rec / "argv.json").exists())

    def test_claude_runs_read_only(self):
        self.assertEqual(self.stage().returncode, 0)
        argv = self.argv()
        self.assertEqual(argv[0], "-p")
        for flag, value in (("--model", "haiku"), ("--effort", "low"), ("--tools", "Read,Grep,Glob"),
                            ("--allowedTools", "Read,Grep,Glob"), ("--permission-mode", "dontAsk"),
                            ("--permission-prompts", "none"), ("--output-format", "json")):
            self.assertEqual(argv[argv.index(flag) + 1], value, flag)
        for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence"):
            self.assertIn(flag, argv)
        for forbidden in ("--bare", "--dangerously-skip-permissions", "--mcp-config", "bypassPermissions",
                          "--allow-dangerously-skip-permissions"):
            self.assertNotIn(forbidden, argv)
        self.assertNotIn("--add-dir", argv)

    def test_base_dir_and_every_add_dir_are_passed_through(self):
        case = copy.deepcopy(self.case)
        case["case"]["base_dir"] = "/base/tree"
        self.assertEqual(self.stage("good", "--add-dir", "/ref/one", "--add-dir", "/ref/two", case=case).returncode, 0)
        argv = self.argv()
        dirs = [argv[i + 1] for i, a in enumerate(argv) if a == "--add-dir"]
        self.assertEqual(dirs, ["/base/tree", "/ref/one", "/ref/two"])

    def test_placeholders_are_filled_in_one_pass_and_other_braces_stay(self):
        self.assertEqual(self.stage().returncode, 0)
        sent = (self.rec / "stdin.txt").read_text()
        self.assertIn(f"{'a' * 40}..{'b' * 40} in {self.workdir}", sent)
        self.assertIn("A a.py\nR100 new.py\n", sent)
        self.assertIn("keep {other} and {{x}}", sent)  # braces in the prompt are not touched
        # the diff is inserted as is: its own {checkout}, {other} and {diff} are not filled again
        self.assertIn("+x = {checkout} {other} {diff}", sent)
        self.assertEqual(sent.count(str(self.workdir)), 1)

    def test_scripts_run_under_python_isolated_mode(self):
        # `py -I script.py` is how the repo runs Python; -I leaves the script's folder off sys.path
        proc = subprocess.run([sys.executable, "-I", str(REVIEWER), "--prompt", str(self.prompt),
                               "--model", "haiku", "--effort", "low"], input=json.dumps(self.case),
                              capture_output=True, text=True, cwd=self.workdir, env=self.env(), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["findings"]), 1)
        proc = subprocess.run([sys.executable, "-I", str(HARNESS / "demo.py"), str(self.tmp / "demo-i")],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.tmp / "demo-i" / "cases.json").exists())

    def test_only_the_output_contract_is_appended(self):
        self.assertEqual(self.stage().returncode, 0)
        sent = (self.rec / "stdin.txt").read_text()
        template_part, contract = sent.split("\n---\nOutput contract.", 1)
        self.assertTrue(template_part.startswith("Review this.\n"))
        for needle in ('"findings"', "existing_lines", "new_lines", "relative to the", "never absolute"):
            self.assertIn(needle, contract)

    def test_through_the_harness_absolute_paths_score_as_caught_and_cost_is_summed(self):
        arm = [sys.executable, str(REVIEWER), "--prompt", str(self.prompt), "--model", "haiku",
               "--effort", "low"]
        proc = self.ok(self.fx["cases"], self.arms_file([arm]), env=self.env())
        run = self.runs_of(proc.results)[0]
        self.assertEqual(run["caught_deterministic"], ["fmt"])
        self.assertEqual(proc.results["arms"]["fake"]["totals"]["metrics"]["total_cost_usd"], 0.5)
        self.assertIn("| total_cost_usd |", proc.summary)

    def test_through_the_harness_a_missing_findings_block_is_an_error_run(self):
        arm = [sys.executable, str(REVIEWER), "--prompt", str(self.prompt), "--model", "haiku",
               "--effort", "low"]
        proc = self.ok(self.fx["cases"], self.arms_file([arm]), env=self.env("nofence"))
        run = self.runs_of(proc.results)[0]
        self.assertEqual(run["status"], "error")
        self.assertIn("exit code 1", run["error"])
        self.assertIn("no findings block", (proc.out / "raw/fake/demo-pr/run-1/stage-1.stderr").read_text())


if __name__ == "__main__":
    unittest.main()

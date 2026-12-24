"""Tests for daily_note.py on a throwaway vault. Run: python3 -m unittest test_daily_note."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import daily_note as dn  # ty: ignore[unresolved-import]

NOW = datetime(2026, 3, 10, 9, 30)
TEMPLATE = b"## In/Out\n\n## Done\n\n## Doing\n\n## Blocked\n\n## Links\n"
NOTE = (
    b"## In/Out\n09:00 in\n\n## Done\n- old item\n\n## Doing\n\n## Blocked\n\n## Links\n- old link\n"
)
SETTINGS = {"folder": "Daily", "format": "YYYY/YYYY-MM-DD", "template": "Templates/Daily"}


class VaultCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # Not resolved on purpose: on macOS the temp dir is behind a symlink.
        self.root = Path(temp.name)
        self.vault = self.root / "vault"
        self.config = self.root / "config"
        (self.vault / ".obsidian").mkdir(parents=True)
        (self.vault / "Templates").mkdir()
        (self.vault / "Templates/Daily.md").write_bytes(TEMPLATE)
        self.settings(**SETTINGS)
        (self.config / "daily-note").mkdir(parents=True)
        (self.config / "daily-note/vault").write_text(f"{self.vault}\n")
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config)})
        env.start()
        self.addCleanup(env.stop)

    def settings(self, **values):
        (self.vault / ".obsidian/daily-notes.json").write_text(json.dumps(values))

    def note(self, day="2026-03-10"):
        return self.vault / "Daily" / day[:4] / f"{day}.md"

    def write_note(self, data=NOTE, day="2026-03-10"):
        path = self.note(day)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_cli(self, *argv, stdin=None, now=NOW):
        out, err = io.StringIO(), io.StringIO()
        raw = stdin if isinstance(stdin, bytes) else json.dumps(stdin).encode()
        with (
            mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw))),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = dn.main(list(argv), now=now)
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv, **kwargs):
        code, out, err = self.run_cli(*argv, **kwargs)
        self.assertEqual((code, err), (0, ""))
        return out

    def refused(self, *argv, **kwargs):
        before = self.snapshot()
        code, out, err = self.run_cli(*argv, **kwargs)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(self.snapshot(), before, "a refused command changed the vault")
        return out + err

    def snapshot(self):
        return {
            str(path): path.read_bytes() if path.is_file() else None
            for path in sorted(self.vault.rglob("*"))
        }


def subsequence_removed(new: bytes, inserted: list[bytes]) -> bytes:
    for blob in inserted:
        assert new.count(blob) == 1, blob
        new = new.replace(blob, b"", 1)
    return new


class InsertTest(VaultCase):
    def add(self, data, **sections):
        path = self.write_note(data)
        self.ok("add", stdin=sections)
        return path.read_bytes()

    def test_line_goes_right_under_an_empty_heading(self):
        self.assertEqual(
            self.add(NOTE, Blocked=["waiting on review"]),
            NOTE.replace(b"## Blocked\n", b"## Blocked\n- waiting on review\n"),
        )

    def test_line_goes_after_the_last_line_of_a_section(self):
        self.assertEqual(
            self.add(NOTE, Done=["new item"]),
            NOTE.replace(b"- old item\n", b"- old item\n- new item\n"),
        )

    def test_line_is_appended_to_the_last_section(self):
        self.assertEqual(self.add(NOTE, Links=["new link"]), NOTE + b"- new link\n")

    def test_several_sections_leave_the_rest_byte_for_byte(self):
        new = self.add(NOTE, Done=["a"], Doing=["b"], Links=["c"])
        self.assertEqual(subsequence_removed(new, [b"- a\n", b"- b\n", b"- c\n"]), NOTE)

    def test_crlf_note_gets_crlf_lines(self):
        data = NOTE.replace(b"\n", b"\r\n")
        new = self.add(data, Done=["new item"])
        self.assertEqual(subsequence_removed(new, [b"- new item\r\n"]), data)

    def test_missing_final_newline_stays_missing(self):
        data = NOTE.rstrip(b"\n")
        self.assertEqual(self.add(data, Links=["x"]), data + b"\n- x")

    def test_heading_without_a_newline_still_gets_its_line(self):
        self.assertEqual(self.add(b"## Links", Links=["x"]), b"## Links\n- x")

    def test_first_heading_is_found_behind_a_byte_order_mark(self):
        data = b"\xef\xbb\xbf## Done\n"
        self.assertEqual(self.add(data, Done=["x"]), data + b"- x\n")

    def test_heading_inside_a_fence_does_not_end_the_section(self):
        data = b"## Done\n```\n## Links\n```\n### sub\n- s\n\n## Links\n"
        self.assertEqual(
            self.add(data, Done=["x"], Links=["y"]),
            b"## Done\n```\n## Links\n```\n### sub\n- s\n- x\n\n## Links\n- y\n",
        )

    def test_unclosed_fence_is_refused(self):
        self.write_note(b"## Done\n```\ncode\n")
        self.assertIn("unclosed code fence", self.refused("add", stdin={"Done": ["x"]}))

    def test_existing_list_marker_is_kept(self):
        new = self.add(NOTE, Doing=["- [ ] task", "* star"])
        self.assertIn(b"## Doing\n- [ ] task\n* star\n", new)

    def test_file_mode_is_kept_and_no_temp_file_is_left(self):
        path = self.write_note()
        path.chmod(0o640)
        self.ok("add", stdin={"Done": ["x"]})
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])

    def test_symlinked_note_stays_a_symlink(self):
        real = self.vault / "real.md"
        real.write_bytes(NOTE)
        self.note().parent.mkdir(parents=True)
        self.note().symlink_to(real)
        self.ok("add", stdin={"Done": ["x"]})
        self.assertTrue(self.note().is_symlink())
        self.assertIn(b"- x\n", real.read_bytes())

    def test_dry_run_writes_nothing(self):
        self.write_note()
        before = self.snapshot()
        out = self.ok("add", "--dry-run", stdin={"Done": ["x"]})
        self.assertIn("would add to Done: - x", out)
        self.assertEqual(self.snapshot(), before)

    def test_note_that_is_not_utf8_is_refused(self):
        self.write_note(b"## Done\n\xff\n")
        self.assertIn("not UTF-8", self.refused("add", stdin={"Done": ["x"]}))


class TwiceTest(VaultCase):
    def test_adding_twice_changes_nothing_the_second_time(self):
        path = self.write_note()
        self.ok("add", stdin={"Done": ["x", "x"], "Links": ["y"]})
        first = path.read_bytes()
        self.assertEqual(first.count(b"- x\n"), 1)
        self.assertIn("nothing added", self.ok("add", stdin={"Done": ["x"], "Links": ["y"]}))
        self.assertEqual(path.read_bytes(), first)

    def test_a_ticked_copy_counts_as_present(self):
        path = self.write_note(b"## Doing\n- [x] task\n")
        self.ok("add", stdin={"Doing": ["- [ ] task"]})
        self.assertEqual(path.read_bytes(), b"## Doing\n- [x] task\n")

    def test_clock_twice_with_a_time(self):
        path = self.write_note(b"## In/Out\n- 9:05 in\n")
        self.ok("clock", "in", "09:05")
        self.assertEqual(path.read_bytes(), b"## In/Out\n- 9:05 in\n")

    def test_bare_clock_a_minute_later_adds_nothing(self):
        path = self.write_note()
        self.assertIn("already in since 09:00", self.ok("clock", "in"))
        self.assertEqual(path.read_bytes(), NOTE)
        self.ok("clock", "out")
        first = path.read_bytes()
        self.assertIn(b"09:00 in\n09:30 out\n", first)
        out = self.ok("clock", "out", now=NOW.replace(minute=31))
        self.assertIn("already out since 09:30", out)
        self.assertEqual(path.read_bytes(), first)

    def test_bare_clock_looks_at_the_latest_time_not_the_last_line(self):
        self.write_note(b"## In/Out\n09:00 in\n18:00 out\n13:00 in\n")
        self.assertIn("already out since 18:00", self.ok("clock", "out"))

    def test_explicit_time_is_added_even_when_already_in(self):
        path = self.write_note()
        self.ok("clock", "in", "14:00")
        self.assertIn(b"09:00 in\n14:00 in\n", path.read_bytes())

    def test_out_without_in_is_added_and_reported(self):
        path = self.write_note(b"## In/Out\n")
        out = self.ok("clock", "out")
        self.assertIn("no `in` recorded", out)
        self.assertEqual(path.read_bytes(), b"## In/Out\n09:30 out\n")

    def test_another_day_needs_a_time(self):
        self.write_note(day="2026-03-09")
        self.assertIn("give the time", self.refused("clock", "out", "--date", "2026-03-09"))

    def test_invalid_time_is_refused(self):
        for value in ("24:00", "9h", "09:60"):
            with self.subTest(value=value):
                self.assertIn("HH:MM", self.refused("clock", "in", value))


class CreationTest(VaultCase):
    def test_clock_creates_the_note_from_the_template(self):
        out = self.ok("clock", "in")
        self.assertIn("created from the template", out)
        self.assertEqual(
            self.note().read_bytes(), TEMPLATE.replace(b"## In/Out\n", b"## In/Out\n09:30 in\n")
        )

    def test_dry_run_creates_nothing_not_even_folders(self):
        self.assertIn("would create it", self.ok("clock", "in", "--dry-run"))
        self.ok("add", "--dry-run", stdin={"Done": ["x"]})
        self.assertIn("would create it", self.ok("start", "--dry-run"))
        self.assertFalse((self.vault / "Daily").exists())

    def test_start_does_not_overwrite_an_existing_note(self):
        path = self.write_note()
        self.assertIn("already there", self.ok("start"))
        self.assertEqual(path.read_bytes(), NOTE)

    def test_note_appearing_during_creation_is_not_overwritten(self):
        real_fsync = os.fsync

        def fsync(handle):
            self.note().write_bytes(b"made by Obsidian\n")
            real_fsync(handle)

        with mock.patch.object(dn.os, "fsync", side_effect=fsync):
            code, _, err = self.run_cli("clock", "in")
        self.assertEqual(code, 1)
        self.assertIn("appeared", err)
        self.assertEqual(self.note().read_bytes(), b"made by Obsidian\n")
        self.assertEqual([p.name for p in self.note().parent.iterdir()], ["2026-03-10.md"])

    def test_unusable_template_stops_creation(self):
        template = self.vault / "Templates/Daily.md"
        for content in (b"## In/Out\n{{date}}\n", b"<% tp.date.now() %>\n## In/Out\n"):
            with self.subTest(content=content):
                template.write_bytes(content)
                self.assertIn("variables", self.refused("start"))
        template.unlink()
        self.assertIn("does not exist", self.refused("clock", "in"))
        self.settings(folder="Daily")
        self.assertIn("no template", self.refused("clock", "in"))

    def test_default_format_vault_root_and_template_with_extension(self):
        self.settings(template="Templates/Daily.md")
        self.ok("start")
        self.assertEqual((self.vault / "2026-03-10.md").read_bytes(), TEMPLATE)


class SectionTest(VaultCase):
    def test_missing_section_stops_the_whole_batch(self):
        self.write_note(b"## Done\n\n## Links\n")
        out = self.refused("add", stdin={"Done": ["x"], "Blocked": ["y"]})
        self.assertIn("no `## Blocked` heading", out)

    def test_repeated_heading_is_refused(self):
        self.write_note(b"## Done\n\n## Done\n")
        self.assertIn("more than one", self.refused("add", stdin={"Done": ["x"]}))

    def test_clock_without_its_section(self):
        self.write_note(b"## Done\n")
        self.assertIn("no `## In/Out` heading", self.refused("clock", "in"))


class FormatTest(VaultCase):
    def test_unsupported_format_token_is_named_and_refused(self):
        for fmt, token in (
            ("YYYY-MMM-DD", "MMM"),
            ("YYYY-MM-Do", "Do"),
            ("YYYY-MM-DD [note]", "[note]"),
        ):
            with self.subTest(fmt=fmt):
                self.settings(**{**SETTINGS, "format": fmt})
                self.assertIn(f"unsupported token '{token}'", self.refused("start"))

    def test_all_three_tokens_are_required(self):
        self.settings(**{**SETTINGS, "format": "YYYY-MM"})
        self.assertIn("must contain", self.refused("start"))


class ConcurrentEditTest(VaultCase):
    def during_write(self, change):
        real_fsync = os.fsync

        def fsync(handle):
            change()
            real_fsync(handle)

        with mock.patch.object(dn.os, "fsync", side_effect=fsync):
            return self.run_cli("add", stdin={"Done": ["x"]})

    def test_edit_between_read_and_write_survives(self):
        path = self.write_note()
        code, _, err = self.during_write(lambda: path.write_bytes(NOTE + b"typed meanwhile\n"))
        self.assertEqual(code, 1)
        self.assertIn("changed", err)
        self.assertEqual(path.read_bytes(), NOTE + b"typed meanwhile\n")
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])

    def test_note_deleted_meanwhile_is_not_recreated(self):
        path = self.write_note()
        code, _, err = self.during_write(path.unlink)
        self.assertEqual(code, 1)
        self.assertIn("changed", err)
        self.assertEqual(list(path.parent.iterdir()), [])


class CredentialTest(VaultCase):
    # Built by concatenation so push protection does not take them for real ones.
    FAKES = {
        "AWS access key": "AKIA" + "A1B2C3D4" * 2,
        "GitHub token": "ghp_" + "a1B2" * 9,
        "GitLab token": "glpat-" + "a1B2" * 5,
        "Slack token": "xox" + "b-1234567890-abcdef",
        "Slack webhook": "https://hooks.slack" + ".com/services/T000/B000/XXXX",
        "Stripe key": "sk_" + "live_" + "a1B2" * 6,
        "OpenAI or Anthropic key": "sk-" + "ant-" + "a1B2" * 8,
        "Google key": "AIza" + "a1B2c" * 7,
        "npm token": "npm_" + "a1B2" * 9,
        "JWT": "eyJ" + "hbGciOiJI" + ".eyJ" + "zdWIiOiIx" + ".sig",
        "private key": "-----BEGIN RSA " + "PRIVATE KEY-----",
        "URL with a password": "postgres://admin:" + "hunter2@db.example.com/app",
        "signed or token URL": "https://files.example.com/a?X-Amz-" + "Signature=abc123",
        "password assignment": "DB_PASSWORD" + "=hunter2",
    }

    def test_each_rule_refuses_without_echoing_the_value(self):
        self.write_note()
        extra = [
            ("password assignment", "password" + ": hunter22"),
            ("Slack token", "xox" + "c-1234567890-abcdef"),
            ("Slack token", "xox" + "d-AbCd%2FefGh%3D%3D1234"),
            ("Slack token", "xox" + "e.xox" + "p-1-AbCdEfGh12345"),
            ("URL with user info", "https://" + "a1b2c3d4e5f6@git.example.com/acme/app.git"),
            ("authorization header", "Bearer " + "a1B2" * 6),
            ("authorization header", "Authorization: Basic " + "dXNlcjpwYXNz"),
        ]
        for rule, value in [*self.FAKES.items(), *extra]:
            for flags in ((), ("--dry-run",)):
                with self.subTest(rule=rule, flags=flags):
                    lines = {"Done": ["fine"], "Links": [f"see {value}"]}
                    out = self.refused("add", *flags, stdin=lines)
                    self.assertIn(f"Links line 1: looks like a credential ({rule})", out)
                    self.assertNotIn(value, out)

    def test_ordinary_lines_are_accepted(self):
        self.write_note()
        self.ok(
            "add",
            stdin={
                "Links": [
                    "https://github.com/acme/app/commit/" + "0123456789abcdef" * 2 + "01234567",
                    "https://docs.google.com/document/d/1aB-cD_2eF3gH4iJ5kL6mN7oP8qR9sT0u/edit",
                    "https://example.com/task-rework-the-onboarding-flow-for-new-users",
                    "fix(auth): token: refresh was broken",
                    "ABC-12 tokens and passwords are now rotated",
                    "https://medium.com/@someone/a-post",
                    "added basic end-to-end-coverage-v2 and moved to bearer authentication",
                ]
            },
        )


class InputTest(VaultCase):
    def test_bad_line_is_refused_with_the_reason(self):
        self.write_note()
        for value, reason in (
            ("a\nb", "line break"),
            ("a\u2028b", "line break"),
            ("a\u0085b", "line break"),
            ("a\tb", "control character"),
            ("", "empty"),
            ("- ", "empty"),
            ("- [ ] ", "empty"),
            ("```sh", "code fence"),
            (3, "not text"),
        ):
            with self.subTest(value=value):
                out = self.refused("add", stdin={"Done": ["fine", value]})
                self.assertIn("Done line 2", out)
                self.assertIn(reason, out)

    def test_bad_payload_is_refused_with_the_reason(self):
        self.write_note()
        for raw, reason in (
            (b"not json", "not valid UTF-8 JSON"),
            (b"[]", "JSON object"),
            (b'{"In/Out": []}', "only these keys"),
            (b'{"Done": "x"}', "list of lines"),
            (b'{"Done": ["a"], "Done": ["b"]}', "repeats a key"),
        ):
            with self.subTest(raw=raw):
                self.assertIn(reason, self.refused("add", stdin=raw))


class VaultSettingTest(VaultCase):
    def test_no_vault_configured(self):
        config = self.config / "daily-note/vault"
        for content in (None, "", "relative/path\n"):
            with self.subTest(content=content):
                if content is None:
                    config.unlink()
                else:
                    config.write_text(content)
                out = self.refused("clock", "in")
                self.assertIn("mkdir -p", out)
                self.assertIn(str(config), out)

    def test_folder_without_settings_is_not_a_vault(self):
        (self.vault / ".obsidian/daily-notes.json").unlink()
        self.assertIn("mkdir -p", self.refused("clock", "in"))

    def test_empty_xdg_config_home_means_the_default(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "", "HOME": str(self.root)}):
            self.assertEqual(dn.config_file(), self.root / ".config/daily-note/vault")

    def test_paths_outside_the_vault_are_refused(self):
        for values in ({"folder": "../away"}, {"template": "../away"}):
            with self.subTest(values=values):
                self.settings(**{**SETTINGS, **values})
                self.assertIn("outside the vault", self.refused("start"))


class StartTest(VaultCase):
    def test_open_items_of_the_latest_earlier_note(self):
        self.write_note(b"## Doing\n- stale\n## Blocked\n", day="2026-03-02")
        self.write_note(
            b"## Doing\n- [ ] open one\n- [x] ticked\n  - child of ticked\n- \n\n"
            b"## Blocked\n- waiting\n",
            day="2026-03-06",
        )
        (self.vault / "Daily/2026/2026-03 archive.md").write_bytes(b"## Doing\n- archived\n")
        out = self.ok("start")
        self.assertIn("open items from 2026-03-06", out)
        self.assertIn("Doing:\n  - [ ] open one\nBlocked:\n  - waiting\n", out)
        for absent in ("ticked", "stale", "archived"):
            self.assertNotIn(absent, out)

    def test_year_rollover(self):
        self.write_note(b"## Doing\n- carried\n## Blocked\n", day="2026-12-31")
        out = self.ok("start", now=datetime(2027, 1, 1, 9, 0))
        self.assertIn("open items from 2026-12-31", out)
        self.assertIn("carried", out)
        self.assertEqual(self.note("2027-01-01").read_bytes(), TEMPLATE)

    def test_missing_heading_in_the_earlier_note_is_reported(self):
        self.write_note(b"## Doing\n- a\n", day="2026-03-09")
        self.assertIn("Blocked: no `## Blocked` heading", self.ok("start"))

    def test_no_earlier_note(self):
        self.assertIn("no earlier note", self.ok("start"))


class CommandLineTest(VaultCase):
    def cli(self, *args, stdin=""):
        return subprocess.run(
            [sys.executable, "-I", os.path.join(HERE, "daily_note.py"), *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_added_non_ascii_line_is_shown_back(self):
        added = self.cli("add", "--date", "2026-03-10", stdin='{"Done": ["café — ok"]}')
        self.assertEqual((added.returncode, added.stderr), (0, ""))
        shown = self.cli("show", "--date", "2026-03-10")
        self.assertIn("- café — ok", shown.stdout)

    def test_refusal_goes_to_stderr(self):
        (self.config / "daily-note/vault").unlink()
        result = self.cli("show")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("no vault configured", result.stderr)


if __name__ == "__main__":
    unittest.main()

"""Tests for the Ollama stages of the dup-eval harness (.claude/scripts/dup-eval/):
ollama_client.py, ollama_embed_stage.py and ollama_judge_stage.py.
Run: python3 -m unittest discover -s tests

No network and no Ollama: a fake Ollama server runs inside the test on a free localhost port
and answers with the shapes the real one uses (checked against Ollama 0.40.21 and its API
docs: see the README section "Ollama stages"). The stages run as subprocesses, the way the
harness runs them. The end-to-end test goes through dup_eval.py on the demo repository."""

import hashlib
import importlib.util
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


dup_eval = load_script("dup_eval")
demo = load_script("demo")
client = load_script("ollama_client")
embed = load_script("ollama_embed_stage")
judge = load_script("ollama_judge_stage")

EMBED_MODEL, DECISION_MODEL, CHAT_MODEL = "embed-m", "judge-m", "chat-m"


# ------------------------------------------------------------------------ the fake server


def angle_embedder(angles):
    """Vectors on a plane: the first marker found in the text decides the angle, so the cosine
    of two chunks is the cosine of their angles. Unknown text points away from everything."""
    def embedder(text):
        for marker, degrees in angles.items():
            if marker in text:
                return [math.cos(math.radians(degrees)), math.sin(math.radians(degrees))]
        return [0.0, -1.0]
    return embedder


TOKENS = ("strftime", "split", "timezone", "max(", "UTC")


def token_embedder(text):
    """One dimension per token, so format_date really is the nearest neighbour of format_day."""
    counts = [float(text.count(token)) for token in TOKENS]
    return counts + [0.001 + int(hashlib.sha256(text.encode()).hexdigest()[0], 16) % 4 * 1e-4]


def decision_answer(model, p_same, choice=None):
    choice = choice or ("same" if p_same >= 0.5 else "different")
    return {"model": model,
            "answers": {"dup": {"type": "choice", "choice": choice,
                                "probabilities": {"same": p_same, "different": 1 - p_same},
                                "confidence": 0.5}},
            "usage": {"input_tokens": 155, "output_tokens": 0}, "prompt_eval_cached_count": 0}


def chat_answer(model, content):
    return {"model": model, "message": {"role": "assistant", "content": content}, "done": True,
            "prompt_eval_count": 50, "eval_count": 9}


def same_when_shared_token(body):
    """The decision a real model would make, close enough: the two halves of the prompt share
    a distinctive token."""
    new_part, _, existing_part = body["state"].partition("Existing code")
    shared = any(t in new_part and t in existing_part for t in TOKENS)
    return decision_answer(body["model"], 0.9 if shared else 0.1)


def same_for_new_same(body):
    return decision_answer(body["model"], 0.9123 if "new_same" in body["state"] else 0.1)


class FakeOllama:
    """The endpoints the stages use, with the real response shapes. Every request is logged.
    `forced[path] = (status, raw body bytes)` makes a path fail; the model-not-found answer is
    Ollama's own: 404 {"error": "model 'X' not found"}. A model without the capability an
    endpoint needs gets a 400, as on the real server (the /api/embed and /api/chat messages
    were observed on a decision-only model; the /v1/systemone one is a guess)."""

    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.reset()

    def start(self):
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def reset(self):
        self.requests = []  # (path, body)
        self.models = {EMBED_MODEL: ["embedding"], DECISION_MODEL: ["decision"],
                       CHAT_MODEL: ["completion"]}
        self.embedder = token_embedder
        self.decider = same_for_new_same  # body -> dict, or (status, dict)
        self.chatter = lambda body: chat_answer(body["model"], json.dumps(
            {"verdict": "same", "reason": "looks the same"}))
        self.forced = {}

    def bodies(self, path):
        return [body for p, body in self.requests if p == path]

    CAPABILITY_ERRORS = {
        "/api/embed": ("embedding", "input after truncation exceeds maximum context length"),
        "/api/chat": ("completion", '"{model}" does not support chat'),
        "/v1/systemone": ("decision", '"{model}" does not support decision'),
    }

    def _answer(self, path, body):
        needed, message = self.CAPABILITY_ERRORS.get(path, (None, None))
        if needed and needed not in self.models[body["model"]]:
            return 400, {"error": message.format(model=body["model"])}
        if path == "/api/show":
            return {"model": body["model"], "capabilities": self.models[body["model"]]}
        if path == "/api/embed":
            return {"model": body["model"], "embeddings": [self.embedder(t) for t in body["input"]],
                    "total_duration": 1, "load_duration": 1, "prompt_eval_count": len(body["input"])}
        if path == "/v1/systemone":
            return self.decider(body)
        if path == "/api/chat":
            return self.chatter(body)
        return 404, {"error": "no such endpoint"}

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, body))
                if self.path in fake.forced:
                    status, raw = fake.forced[self.path]
                elif body.get("model") not in fake.models:
                    status, raw = 404, json.dumps({"error": f"model '{body.get('model')}' not found"}).encode()
                else:
                    answer = fake._answer(self.path, body)
                    status, payload = answer if isinstance(answer, tuple) else (200, answer)
                    raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        return Handler


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ------------------------------------------------------------------------------ helpers


def new_file_diff(path, text):
    lines = text.splitlines()
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines))


def changed(*paths):
    return [{"status": "A", "path": p} for p in paths]


def payload(diff="", changed_files=None, previous=None):
    return {"case": {"id": "t", "base_sha": "b", "head_sha": "h", "checkout": "/x", "diff": diff,
                     "changed_files": changed_files or []},
            "previous_findings": previous}


def spans(path, text):
    return [(c.start, c.end, c.symbol) for c in embed.chunk_file(path, text)]


class OllamaCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = FakeOllama()
        cls.fake.start()

    @classmethod
    def tearDownClass(cls):
        cls.fake.stop()

    def setUp(self):
        self.fake.reset()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.checkout = self.tmp / "checkout"
        self.checkout.mkdir()
        self.cache = self.tmp / "cache"

    def tearDown(self):
        self._tmp.cleanup()

    def write_files(self, files):
        for name, text in files.items():
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def stage(self, script, args, data, host=None):
        cmd = [sys.executable, str(HARNESS / script), *args, "--host", host or self.fake.url]
        proc = subprocess.run(cmd, input=json.dumps(data), capture_output=True, text=True,
                              cwd=self.checkout, timeout=60)
        proc.data = json.loads(proc.stdout) if proc.returncode == 0 else None
        return proc

    def assert_error_exit(self, proc, *messages):
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stdout, "", "an error exit must print no findings")
        for message in messages:
            self.assertIn(message, proc.stderr)


# --------------------------------------------------------------------------- chunker


class ChunkerTest(unittest.TestCase):
    def test_a_long_run_of_spaces_does_not_stall_the_chunker(self):
        gap = " " * 100_000
        text = (f"export {gap}x\nconst{gap}1\nfunction{gap}*{gap}-\n"
                f"class A {{\n  a{gap}x\n  {gap}*{gap}-\n  b{gap}?{gap}<T>{gap}-\n}}\n")
        started = time.monotonic()
        embed.chunk_file("a.ts", text)
        self.assertLess(time.monotonic() - started, 5)

    def test_spaces_around_a_generator_star_and_member_marks_still_match(self):
        self.assertEqual(spans("a.ts", "function  *  gen() {\n  yield 1;\n}\n"), [(1, 3, "gen")])
        text = "class A {\n  * items () {\n    yield 1;\n  }\n  pick ? <T> (x: T) {\n    return x;\n  }\n}\n"
        self.assertEqual([symbol for _, _, symbol in spans("a.ts", text)], ["A.items", "A.pick"])

    def test_short_arrow_function_assigned_to_a_const(self):
        self.assertEqual(spans("a.ts", "export const toSlug = (s: string) => s.trim().toLowerCase();\n"),
                         [(1, 1, "toSlug")])

    def test_arrow_function_whose_body_is_on_the_next_line(self):
        text = "export const toSlug = (s: string) =>\n  s.trim().toLowerCase();\n"
        self.assertEqual(spans("a.ts", text), [(1, 2, "toSlug")])

    def test_class_gives_one_chunk_for_the_fields_and_one_per_method(self):
        text = ("class Repo {\n  private db: Db;\n  constructor(db: Db) {\n    this.db = db;\n  }\n"
                "  async find(id: string) {\n    return this.db.get(id);\n  }\n}\n")
        self.assertEqual(spans("a.ts", text), [(1, 2, "Repo"), (3, 5, "Repo.constructor"),
                                               (6, 8, "Repo.find")])

    def test_class_without_methods_is_one_chunk(self):
        text = "export class Point {\n  x = 0;\n  y = 0;\n}\n"
        self.assertEqual(spans("a.ts", text), [(1, 4, "Point")])

    def test_class_field_declared_after_a_method_is_its_own_chunk(self):
        text = "class A {\n  a() {\n    return 1;\n  }\n  late = 2;\n}\n"
        self.assertEqual(spans("a.ts", text), [(2, 4, "A.a"), (5, 5, "A.late")])

    def test_multi_line_object_literal_constant(self):
        text = 'export const ROLES = {\n  admin: "a",\n  user: "u",\n} as const;\n'
        self.assertEqual(spans("a.ts", text), [(1, 4, "ROLES")])

    def test_zod_style_schema(self):
        text = "export const User = z.object({\n  id: z.string(),\n}).strict();\n"
        self.assertEqual(spans("a.ts", text), [(1, 3, "User")])

    def test_schema_without_semicolon_continues_on_a_dot_line(self):
        text = "export const User = z.object({\n  id: z.string(),\n}).strict()\n  .extend({ a: z.number() })\n"
        self.assertEqual(spans("a.ts", text), [(1, 4, "User")])

    def test_type_interface_enum_and_function(self):
        text = ("export type Id = string;\n\nexport interface Box {\n  id: Id;\n}\n\n"
                "export enum Color {\n  Red,\n}\n\nexport async function load(id: Id) {\n  return id;\n}\n")
        self.assertEqual(spans("a.ts", text), [(1, 1, "Id"), (3, 5, "Box"), (7, 9, "Color"),
                                               (11, 13, "load")])

    def test_file_with_no_declarations_is_one_window_without_symbol(self):
        self.assertEqual(spans("a.ts", "console.log(1)\nfoo()\nbar()\nbaz()\n"), [(1, 4, None)])

    def test_stretch_of_two_lines_in_a_source_file_makes_no_chunk(self):
        self.assertEqual(spans("a.ts", "foo()\nbar()\n"), [])

    def test_braces_inside_strings_and_template_literals_do_not_change_ranges(self):
        text = ('export const A = "{";\nexport const B = `x ${"{"} y }`;\n'
                "export const C = '}';\nexport const D = /[{]/.test(A);\n")
        self.assertEqual(spans("a.ts", text), [(1, 1, "A"), (2, 2, "B"), (3, 3, "C"), (4, 4, "D")])

    def test_multi_line_template_literal_stays_in_its_declaration(self):
        text = "export const SQL = `\nselect {\n} from t\n`;\nexport const N = 1;\n"
        self.assertEqual(spans("a.ts", text), [(1, 4, "SQL"), (5, 5, "N")])

    def test_apostrophe_in_jsx_text_does_not_swallow_the_file(self):
        text = "export function A() {\n  return <p>don't {x}</p>;\n}\nexport const B = 1;\n"
        self.assertEqual(spans("a.tsx", text), [(1, 3, "A"), (4, 4, "B")])

    def test_imports_are_not_chunks(self):
        text = 'import a from "a";\nimport {\n  b,\n  c,\n} from "b";\nexport const X = 1;\n'
        self.assertEqual(spans("a.ts", text), [(6, 6, "X")])

    def test_lines_are_one_based_and_inclusive_with_crlf_endings(self):
        text = "export const A = 1;\r\nexport function f() {\r\n  return 2;\r\n}\r\n"
        self.assertEqual(spans("a.ts", text), [(1, 1, "A"), (2, 4, "f")])

    def test_chunk_text_is_exactly_its_lines(self):
        (chunk,) = embed.chunk_file("a.ts", "export function f() {\n  return 2;\n}\n")
        self.assertEqual(chunk.text, "export function f() {\n  return 2;\n}")

    def test_demo_report_module(self):
        self.assertEqual(spans("app/report.py", demo.HEAD_FILES["app/report.py"]),
                         [(3, 3, "REPORT_TZ"), (6, 7, "format_date"), (10, 11, "slugify_title"),
                          (14, 16, "report_timezone"), (19, 20, "clamp_value")])

    def test_demo_dates_module(self):
        self.assertEqual(spans("lib/dates.py", demo.BASE_FILES["lib/dates.py"]),
                         [(1, 1, "DEFAULT_TZ"), (4, 5, "format_day")])

    def test_demo_rules_module_drops_the_one_line_docstring(self):
        self.assertEqual(spans("lib/rules.py", demo.BASE_FILES["lib/rules.py"]), [(4, 6, "display_timezone")])

    def test_python_class_methods_decorators_and_multi_line_literals(self):
        text = ('import os\nfrom x import (\n    a,\n)\n\nX: int = 3\nCFG = {\n    "a": 1,\n\n    "b": 2,\n}\n\n'
                '@deco\nclass Foo(Base):\n    """doc"""\n    attr = 1\n\n    def a(self):\n        return 1\n\n'
                '    @property\n    def b(self):\n        return """multi\nline"""\n    late = 2\n\n'
                "def top():\n    def inner(): pass\n    return inner\n")
        self.assertEqual(spans("a.py", text), [
            (6, 6, "X"), (7, 11, "CFG"), (13, 16, "Foo"), (18, 19, "Foo.a"), (21, 24, "Foo.b"),
            (25, 25, "Foo.late"), (27, 29, "top")])

    def test_other_files_become_forty_line_windows(self):
        text = "".join(f"line {i}\n" for i in range(1, 101))
        self.assertEqual(spans("notes.md", text), [(1, 40, None), (41, 80, None), (81, 100, None)])


# ------------------------------------------------------------------------- diff parser


class DiffParserTest(unittest.TestCase):
    def test_new_file(self):
        diff = new_file_diff("a.py", "x\ny\nz\n")
        self.assertEqual(embed.added_lines(diff, changed("a.py")), {"a.py": {1, 2, 3}})

    def test_hunk_headers_with_the_count_omitted(self):
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -3 +3 @@\n-old\n+new\n"
                "@@ -10,0 +11 @@\n+added\n")
        self.assertEqual(embed.added_lines(diff, changed("a.py")), {"a.py": {3, 11}})

    def test_context_lines_are_counted_but_not_added(self):
        diff = "--- a/a.py\n+++ b/a.py\n@@ -1,4 +1,5 @@\n a\n b\n+c\n d\n e\n"
        self.assertEqual(embed.added_lines(diff, changed("a.py")), {"a.py": {3}})

    def test_content_that_looks_like_a_file_header_inside_a_hunk(self):
        diff = "--- a/a.py\n+++ b/a.py\n@@ -1 +1,2 @@\n a\n+++ b/other.py\n"
        self.assertEqual(embed.added_lines(diff, changed("a.py")), {"a.py": {2}})

    def test_rename_with_edits(self):
        diff = ("diff --git a/old.py b/new.py\nsimilarity index 90%\nrename from old.py\nrename to new.py\n"
                "--- a/old.py\n+++ b/new.py\n@@ -1,2 +1,3 @@\n a\n+b\n c\n")
        files = [{"status": "R090", "path": "new.py", "old_path": "old.py"}]
        self.assertEqual(embed.added_lines(diff, files), {"new.py": {2}})

    def test_pure_rename_adds_nothing(self):
        diff = "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
        files = [{"status": "R100", "path": "new.py", "old_path": "old.py"}]
        self.assertEqual(embed.added_lines(diff, files), {})

    def test_noprefix_and_mnemonic_prefix_paths(self):
        for header in ("+++ a.py", "+++ w/a.py", "+++ c/a.py"):
            diff = f"--- x\n{header}\n@@ -0,0 +1 @@\n+x\n"
            self.assertEqual(embed.added_lines(diff, changed("a.py")), {"a.py": {1}}, header)

    def test_a_directory_named_b_is_not_a_prefix(self):
        diff = "--- /dev/null\n+++ b/x.py\n@@ -0,0 +1 @@\n+x\n"
        self.assertEqual(embed.added_lines(diff, changed("b/x.py")), {"b/x.py": {1}})

    def test_no_newline_marker(self):
        diff = "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n\\ No newline at end of file\n+y\n\\ No newline at end of file\n"
        self.assertEqual(embed.added_lines(diff, changed("a.py")), {"a.py": {1}})

    def test_c_quoted_path(self):
        diff = '--- /dev/null\n+++ "b/caf\\303\\251.py"\n@@ -0,0 +1 @@\n+x\n'
        self.assertEqual(embed.added_lines(diff, changed("café.py")), {"café.py": {1}})

    def test_deleted_file_adds_nothing(self):
        diff = "--- a/gone.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n"
        self.assertEqual(embed.added_lines(diff, [{"status": "D", "path": "gone.py"}]), {})

    def test_a_file_missing_from_changed_files_is_an_error_not_a_silent_skip(self):
        with self.assertRaises(client.StageError):
            embed.added_lines("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n", changed("other.py"))

    def test_malformed_hunk_header_is_an_error(self):
        with self.assertRaises(client.StageError):
            embed.added_lines("--- a/a.py\n+++ b/a.py\n@@ nonsense @@\n+x\n", changed("a.py"))


# ----------------------------------------------------------------------------- client


class ClientTest(OllamaCase):
    def test_fill_is_one_pass(self):
        out = client.fill("a {x} b {y}", {"x": "{y}", "y": "Y"})
        self.assertEqual(out, "a {y} b Y")

    def test_fill_leaves_other_braces_alone(self):
        self.assertEqual(client.fill("{ {x} } {z}", {"x": "1"}), "{ 1 } {z}")

    def test_split_lines_numbers_like_git(self):
        self.assertEqual(client.split_lines("a\fb\nc\r\n"), ["a\fb", "c"])
        self.assertEqual(client.split_lines(""), [])

    def test_the_http_opener_ignores_the_proxy_settings_of_the_environment(self):
        # urllib reads them when it builds a default opener (at import time of the module), and
        # macOS adds the system ones: so load a fresh copy of the module with them set.
        spec = importlib.util.spec_from_file_location("ollama_client_probe", HARNESS / "ollama_client.py")
        probe = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}):
            spec.loader.exec_module(probe)
        # an empty ProxyHandler registers nothing, so no handler may carry a proxy
        self.assertEqual([h for h in probe._OPENER.handlers if isinstance(h, urllib.request.ProxyHandler)], [])

    def test_missing_model_is_a_404_with_the_status_as_data(self):
        with self.assertRaises(client.OllamaError) as ctx:
            client.post_json(self.fake.url, "/api/show", {"model": "nope"})
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("ollama pull nope", str(ctx.exception))

    def test_http_error_keeps_its_status_and_the_error_field(self):
        self.fake.forced["/api/show"] = (503, b'{"error": "overloaded"}')
        with self.assertRaises(client.OllamaError) as ctx:
            client.post_json(self.fake.url, "/api/show", {"model": EMBED_MODEL})
        self.assertEqual(ctx.exception.status, 503)
        self.assertIn("overloaded", str(ctx.exception))

    def test_body_that_is_not_a_json_object_is_malformed(self):
        for raw in (b"not json", b"[1, 2]"):
            self.fake.forced["/api/show"] = (200, raw)
            with self.assertRaises(client.OllamaError) as ctx:
                client.post_json(self.fake.url, "/api/show", {"model": EMBED_MODEL})
            self.assertIn("malformed response", str(ctx.exception))

    def test_unreachable_server(self):
        with self.assertRaises(client.OllamaError) as ctx:
            client.post_json(f"http://127.0.0.1:{free_port()}", "/api/show", {"model": EMBED_MODEL})
        self.assertIsNone(ctx.exception.status)
        self.assertIn("not reachable", str(ctx.exception))

    def test_capabilities_needs_a_list(self):
        self.fake.forced["/api/show"] = (200, b'{"model": "x"}')
        with self.assertRaises(client.OllamaError):
            client.capabilities(self.fake.url, EMBED_MODEL)


# ---------------------------------------------------------------------------- embed stage

NEW_FN = 'def new_one():\n    return "NEW"\n'
RANK_ANGLES = {'"NEW"': 0, '"A"': 8, '"B"': 25, '"C"': 53, '"D"': 90}
RANK_FILES = {"a.py": NEW_FN, "lib1.py": 'def old_a():\n    return "A"\n',
              "lib2.py": 'def old_b():\n    return "B"\n', "lib3.py": 'def old_c():\n    return "C"\n',
              "lib4.py": 'def old_d():\n    return "D"\n'}


class EmbedStageTest(OllamaCase):
    def run_embed(self, data, *extra, model=EMBED_MODEL, cache=None, host=None, flags=True):
        args = ["--model", model, "--cache", str(cache or self.cache), *extra]
        if flags:
            args.append("--allow-temp-cache")
        return self.stage("ollama_embed_stage.py", args, data, host)

    def rank_setup(self):
        self.fake.embedder = angle_embedder(RANK_ANGLES)
        self.write_files(RANK_FILES)
        return payload(new_file_diff("a.py", NEW_FN), changed("a.py"))

    def pairs(self, proc):
        return [(f["new_symbol"], f["existing_file"], f["reason"]) for f in proc.data["findings"]]

    def test_neighbours_are_ranked_by_cosine(self):
        proc = self.run_embed(self.rank_setup(), "--top-k", "10", "--min-similarity", "0.5")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.pairs(proc), [
            ("new_one", "lib1.py", "cosine 0.990 (model embed-m)"),
            ("new_one", "lib2.py", "cosine 0.906 (model embed-m)"),
            ("new_one", "lib3.py", "cosine 0.602 (model embed-m)")])

    def test_finding_carries_symbols_and_line_ranges_on_both_sides(self):
        proc = self.run_embed(self.rank_setup(), "--top-k", "1")
        self.assertEqual(proc.data["findings"], [{
            "new_file": "a.py", "new_symbol": "new_one", "new_lines": [1, 2],
            "existing_file": "lib1.py", "existing_symbol": "old_a", "existing_lines": [1, 2],
            "reason": "cosine 0.990 (model embed-m)"}])

    def test_top_k_cuts_the_list(self):
        proc = self.run_embed(self.rank_setup(), "--top-k", "2", "--min-similarity", "0.5")
        self.assertEqual([p[1] for p in self.pairs(proc)], ["lib1.py", "lib2.py"])

    def test_min_similarity_cuts_the_list(self):
        proc = self.run_embed(self.rank_setup(), "--top-k", "10", "--min-similarity", "0.95")
        self.assertEqual([p[1] for p in self.pairs(proc)], ["lib1.py"])

    def test_nothing_above_the_threshold_is_a_valid_zero(self):
        proc = self.run_embed(self.rank_setup(), "--min-similarity", "0.999")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.data["findings"], [])
        self.assertEqual(proc.data["metrics"]["pairs_emitted"], 0)

    def test_defaults_are_top_3_and_0_80(self):
        proc = self.run_embed(self.rank_setup())
        self.assertEqual([p[1] for p in self.pairs(proc)], ["lib1.py", "lib2.py"])  # lib3 is 0.60

    def test_metrics(self):
        proc = self.run_embed(self.rank_setup(), "--top-k", "10", "--min-similarity", "0.5")
        m = proc.data["metrics"]
        self.assertEqual((m["chunks_total"], m["chunks_embedded"], m["chunks_cached"], m["chunks_new"],
                          m["pairs_emitted"], m["mirrored_findings"], m["files_skipped"]),
                         (5, 5, 0, 1, 3, 0, 0))
        self.assertGreaterEqual(m["embed_seconds"], 0)

    def test_second_run_reads_everything_from_the_cache(self):
        data = self.rank_setup()
        first = self.run_embed(data, "--min-similarity", "0.5")
        self.assertEqual(len(self.fake.bodies("/api/embed")), 1)
        self.fake.requests.clear()
        second = self.run_embed(data, "--min-similarity", "0.5")
        self.assertEqual(self.fake.bodies("/api/embed"), [])
        self.assertEqual(second.data["findings"], first.data["findings"])
        m = second.data["metrics"]
        self.assertEqual((m["chunks_cached"], m["chunks_embedded"]), (m["chunks_total"], 0))

    def test_a_changed_chunk_is_the_only_one_embedded_again(self):
        data = self.rank_setup()
        self.run_embed(data)
        self.fake.requests.clear()
        self.write_files({"lib2.py": 'def old_b():\n    return "B"  # edited\n'})
        proc = self.run_embed(data)
        (request,) = self.fake.bodies("/api/embed")
        self.assertEqual(request["input"], ['def old_b():\n    return "B"  # edited'])
        self.assertEqual(proc.data["metrics"]["chunks_embedded"], 1)

    def test_more_chunks_than_the_limit_is_an_error_exit_before_any_embedding(self):
        proc = self.run_embed(self.rank_setup(), "--max-chunks", "4")
        self.assert_error_exit(proc, "5 chunks, over --max-chunks 4", "--ignore")
        self.assertEqual(self.fake.bodies("/api/embed"), [])
        self.assertEqual(self.run_embed(self.rank_setup(), "--max-chunks", "5").returncode, 0)
        self.assertEqual(self.run_embed(self.rank_setup(), "--max-chunks", "0").returncode, 2)

    def test_a_file_over_the_size_limit_is_skipped_without_being_read(self):
        self.write_files({"ok.py": "x = 1\n"})
        (self.checkout / "big.py").write_bytes(b"x = 1\n" * (embed.MAX_FILE_BYTES // 6 + 1))
        read = Path.read_bytes
        seen = []

        def spy(path):
            seen.append(path.name)
            return read(path)
        with mock.patch.object(Path, "read_bytes", spy):
            files, skipped = embed.walk_files(self.checkout, [])
        self.assertEqual(([rel for rel, _ in files], skipped), (["ok.py"], 1))
        self.assertEqual(seen, ["ok.py"])

    def test_prefix_goes_in_front_of_every_embedded_chunk(self):
        self.run_embed(self.rank_setup(), "--prefix", "task: x | query: ")
        (request,) = self.fake.bodies("/api/embed")
        self.assertEqual(len(request["input"]), 5)
        self.assertTrue(all(t.startswith("task: x | query: def ") for t in request["input"]),
                        request["input"])

    def test_cache_is_keyed_by_prefix(self):
        data = self.rank_setup()
        self.run_embed(data)
        self.fake.requests.clear()
        self.run_embed(data, "--prefix", "p: ")
        self.assertEqual(len(self.fake.bodies("/api/embed")[0]["input"]), 5)
        self.fake.requests.clear()
        self.run_embed(data, "--prefix", "p: ")
        self.run_embed(data)
        self.assertEqual(self.fake.bodies("/api/embed"), [])

    def test_cache_is_keyed_by_model_and_the_name_is_not_in_a_path(self):
        self.fake.models["other-embed"] = ["embedding"]
        data = self.rank_setup()
        self.run_embed(data)
        self.fake.requests.clear()
        self.run_embed(data, model="other-embed")
        self.assertEqual(len(self.fake.bodies("/api/embed")[0]["input"]), 5)
        names = [str(p.relative_to(self.cache)) for p in self.cache.rglob("*")]
        self.assertTrue(names)
        self.assertFalse(any("embed" in n for n in names), names)

    def test_corrupt_cache_entries_are_recomputed_and_overwritten(self):
        data = self.rank_setup()
        first = self.run_embed(data, "--min-similarity", "0.5")
        entries = sorted(self.cache.rglob("*.json"))
        self.assertEqual(len(entries), 5)
        entries[0].write_text('{"model": "embed-m", "key": "', encoding="utf-8")  # truncated
        good = json.loads(entries[1].read_text())
        entries[1].write_text(json.dumps({**good, "vector": [float("nan"), 0.0]}))  # not finite
        good = json.loads(entries[2].read_text())
        entries[2].write_text(json.dumps({**good, "dims": 3}))  # dims do not match the vector
        good = json.loads(entries[3].read_text())
        entries[3].write_text(json.dumps({**good, "key": "0" * 64}))  # another entry's key
        self.fake.requests.clear()
        second = self.run_embed(data, "--min-similarity", "0.5")
        (request,) = self.fake.bodies("/api/embed")
        self.assertEqual(len(request["input"]), 4)
        self.assertEqual(second.data["findings"], first.data["findings"])
        self.fake.requests.clear()
        self.run_embed(data)
        self.assertEqual(self.fake.bodies("/api/embed"), [], "the entries were not rewritten")
        self.assertIn("ignoring", second.stderr)

    def test_no_cache_entry_is_left_half_written(self):
        self.run_embed(self.rank_setup())
        self.assertEqual(list(self.cache.rglob("*.tmp")), [])

    def test_new_chunks_are_those_that_overlap_added_lines(self):
        text = "def one():\n    return 1\n\n\ndef two():\n    x = 2\n    return x\n"
        self.write_files({"m.py": text})
        diff = ("--- a/m.py\n+++ b/m.py\n@@ -5,2 +5,3 @@\n def two():\n+    x = 2\n     return x\n")
        self.fake.embedder = lambda t: [1.0, 0.0]
        proc = self.run_embed(payload(diff, [{"status": "M", "path": "m.py"}]), "--min-similarity", "0")
        self.assertEqual(proc.data["metrics"]["chunks_new"], 1)
        self.assertEqual({f["new_symbol"] for f in proc.data["findings"]}, {"two"})
        (finding,) = proc.data["findings"]
        self.assertEqual((finding["existing_symbol"], finding["existing_lines"]), ("one", [1, 2]))

    def test_a_chunk_is_never_its_own_neighbour(self):
        self.write_files({"a.py": NEW_FN})
        self.fake.embedder = lambda t: [1.0, 0.0]
        proc = self.run_embed(payload(new_file_diff("a.py", NEW_FN), changed("a.py")), "--min-similarity", "-1")
        self.assertEqual(proc.data["findings"], [])
        self.assertEqual(proc.data["metrics"]["chunks_new"], 1)

    def test_old_path_of_a_rename_is_excluded_but_an_identical_copy_elsewhere_is_not(self):
        same = 'def moved():\n    return "NEW"\n'
        self.write_files({"old.py": same, "new.py": same, "copy.py": same})
        self.fake.embedder = lambda t: [1.0, 0.0]
        diff = "--- a/old.py\n+++ b/new.py\n@@ -1,2 +1,2 @@\n def moved():\n-    return 1\n+    return \"NEW\"\n"
        files = [{"status": "R090", "path": "new.py", "old_path": "old.py"}]
        proc = self.run_embed(payload(diff, files), "--top-k", "10")
        self.assertEqual([f["existing_file"] for f in proc.data["findings"]], ["copy.py"])

    def test_a_file_at_the_old_path_with_other_lines_or_other_content_is_still_a_candidate(self):
        moved = 'def moved():\n    return "NEW"\n'
        files = [{"status": "R090", "path": "new.py", "old_path": "old.py"}]
        diff = "--- a/old.py\n+++ b/new.py\n@@ -1,2 +1,2 @@\n def moved():\n-    return 1\n+    return \"NEW\"\n"
        self.fake.embedder = lambda t: [1.0, 0.0]
        for name, old_text in (("other lines", "# a leading line\n" + moved), ("other content", moved.replace("NEW", "OLD"))):
            with self.subTest(name):
                self.write_files({"new.py": moved, "old.py": old_text})
                proc = self.run_embed(payload(diff, files), "--top-k", "10")
                self.assertEqual({f["existing_file"] for f in proc.data["findings"]}, {"old.py"})

    def test_both_sides_new_are_emitted_in_both_orientations_and_counted(self):
        text1, text2 = 'def n1():\n    return "N1"\n', 'def n2():\n    return "N2"\n'
        self.fake.embedder = angle_embedder({'"N1"': 0, '"N2"': 20, '"L"': 30})
        self.write_files({"n1.py": text1, "n2.py": text2, "lib.py": 'def lib():\n    return "L"\n'})
        diff = new_file_diff("n1.py", text1) + new_file_diff("n2.py", text2)
        proc = self.run_embed(payload(diff, changed("n1.py", "n2.py")), "--top-k", "1", "--min-similarity", "0.5")
        got = [(f["new_file"], f["existing_file"], f["reason"].endswith("(both sides new, mirrored)"))
               for f in proc.data["findings"]]
        # n1's nearest is n2 (20 degrees); n2's nearest is lib (10 degrees), so n2 -> n1 is only
        # there because of the mirroring.
        self.assertEqual(got, [("n1.py", "n2.py", True), ("n2.py", "lib.py", False), ("n2.py", "n1.py", True)])
        self.assertEqual(proc.data["metrics"]["mirrored_findings"], 1)
        self.assertEqual(proc.data["metrics"]["pairs_emitted"], 3)

    def test_both_sides_new_found_from_both_ends_is_emitted_once_per_direction(self):
        text1, text2 = 'def n1():\n    return "N1"\n', 'def n2():\n    return "N2"\n'
        self.fake.embedder = angle_embedder({'"N1"': 0, '"N2"': 5})
        self.write_files({"n1.py": text1, "n2.py": text2})
        diff = new_file_diff("n1.py", text1) + new_file_diff("n2.py", text2)
        proc = self.run_embed(payload(diff, changed("n1.py", "n2.py")), "--top-k", "3")
        self.assertEqual([(f["new_file"], f["existing_file"]) for f in proc.data["findings"]],
                         [("n1.py", "n2.py"), ("n2.py", "n1.py")])
        self.assertEqual(proc.data["metrics"]["mirrored_findings"], 0)

    def test_requests_send_truncate_true_and_at_most_32_inputs(self):
        files = {f"f{i:02d}.py": f"def f{i}():\n    return {i}\n" for i in range(70)}
        self.write_files(files)
        proc = self.run_embed(payload(new_file_diff("f00.py", files["f00.py"]), changed("f00.py")))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        requests = self.fake.bodies("/api/embed")
        self.assertEqual([len(r["input"]) for r in requests], [32, 32, 6])
        self.assertTrue(all(r["truncate"] is True and r["model"] == EMBED_MODEL for r in requests))

    def test_identical_chunks_are_sent_once(self):
        self.write_files({"a.py": NEW_FN, "b.py": NEW_FN})
        self.run_embed(payload(new_file_diff("a.py", NEW_FN), changed("a.py")))
        (request,) = self.fake.bodies("/api/embed")
        self.assertEqual(len(request["input"]), 1)

    def test_default_and_given_ignores_binary_big_and_non_utf8_files(self):
        self.write_files({"a.py": NEW_FN, "keep.py": 'def keep():\n    return "K"\n',
                          "node_modules/x/i.js": "export const X = 1;\n", "dist/o.js": "export const O = 1;\n",
                          "app.min.js": "var a=1;\n", "yarn.lock": "x\n", "skip_me.py": 'def s():\n    return "S"\n'})
        (self.checkout / "bin.dat").write_bytes(b"\0\1\2\3")
        (self.checkout / "latin.txt").write_bytes("caf\xe9\n".encode("latin-1"))
        (self.checkout / "big.txt").write_text("x\n" * (200 * 1024))
        proc = self.run_embed(payload(new_file_diff("a.py", NEW_FN), changed("a.py")), "--ignore", "skip_*.py")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        (request,) = self.fake.bodies("/api/embed")
        self.assertEqual(sorted(request["input"]), sorted([NEW_FN.strip(), 'def keep():\n    return "K"']))
        # app.min.js, yarn.lock, skip_me.py, bin.dat, latin.txt, big.txt
        self.assertEqual(proc.data["metrics"]["files_skipped"], 6)

    def test_cache_inside_the_checkout_is_refused(self):
        proc = self.run_embed(self.rank_setup(), cache=self.checkout / "cache")
        self.assert_error_exit(proc, "inside the checkout")
        self.assertEqual(self.fake.requests, [])

    def test_cache_under_a_temp_dir_is_refused_without_the_flag(self):
        proc = self.run_embed(self.rank_setup(), flags=False)
        self.assert_error_exit(proc, "temp directory", "--allow-temp-cache")
        self.assertEqual(self.fake.requests, [])

    def test_cache_is_required(self):
        proc = self.stage("ollama_embed_stage.py", ["--model", EMBED_MODEL], self.rank_setup())
        self.assertEqual(proc.returncode, 2)

    def test_empty_checkout_is_an_error_not_zero_findings(self):
        proc = self.run_embed(payload("", []))
        self.assert_error_exit(proc, "no source files")

    def test_server_down(self):
        proc = self.run_embed(self.rank_setup(), host=f"http://127.0.0.1:{free_port()}")
        self.assert_error_exit(proc, "not reachable")

    def test_a_model_that_cannot_embed_is_an_error_exit(self):
        proc = self.run_embed(self.rank_setup(), model=DECISION_MODEL)
        self.assert_error_exit(proc, "HTTP 400 from /api/embed")

    def test_a_text_file_whose_diff_is_binary_is_an_error_not_a_zero(self):
        self.write_files({**RANK_FILES, "doc.md": "# hello\n"})
        diff = "diff --git a/doc.md b/doc.md\nindex 1..2 100644\nBinary files a/doc.md and b/doc.md differ\n"
        proc = self.run_embed(payload(diff, [{"status": "M", "path": "doc.md"}]))
        self.assert_error_exit(proc, "doc.md", "cannot tell what was added")

    def test_changes_that_add_no_text_are_an_honest_zero(self):
        self.write_files(RANK_FILES)
        (self.checkout / "logo.png").write_bytes(b"\x89PNG\0\1\2")
        (self.checkout / "empty.py").write_text("")
        cases = {
            "binary file the walker skips": ("diff --git a/logo.png b/logo.png\nBinary files a/logo.png and b/logo.png differ\n",
                                             [{"status": "M", "path": "logo.png"}]),
            "binary deletion": ("diff --git a/gone.bin b/gone.bin\ndeleted file mode 100644\n"
                                "Binary files a/gone.bin and /dev/null differ\n", [{"status": "D", "path": "gone.bin"}]),
            "mode only": ("diff --git a/lib1.py b/lib1.py\nold mode 100644\nnew mode 100755\n",
                          [{"status": "M", "path": "lib1.py"}]),
            "empty new file": ("diff --git a/empty.py b/empty.py\nnew file mode 100644\nindex 0000000..e69de29\n",
                               [{"status": "A", "path": "empty.py"}]),
        }
        for name, (diff, files) in cases.items():
            with self.subTest(name):
                proc = self.run_embed(payload(diff, files))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual((proc.data["findings"], proc.data["metrics"]["chunks_new"]), ([], 0))

    def test_model_not_pulled_names_the_pull_command(self):
        proc = self.run_embed(self.rank_setup(), model="not-pulled")
        self.assert_error_exit(proc, "ollama pull not-pulled")
        self.assertEqual([p for p, _ in self.fake.requests], ["/api/embed"], "the stage must never pull")

    def test_http_500(self):
        self.fake.forced["/api/embed"] = (500, b'{"error": "boom"}')
        proc = self.run_embed(self.rank_setup())
        self.assert_error_exit(proc, "HTTP 500", "boom")

    def test_malformed_embed_responses(self):
        cases = {
            "wrong count": {"embeddings": [[1.0, 0.0]]},
            "no embeddings": {"model": "x"},
            "unequal lengths": {"embeddings": [[1.0, 0.0]] + [[1.0]] * 4},
            "not finite": {"embeddings": [[float("nan"), 1.0]] * 5},
            "empty vectors": {"embeddings": [[]] * 5},
            "strings": {"embeddings": [["a", "b"]] * 5},
        }
        for name, body in cases.items():
            with self.subTest(name):
                self.fake.forced["/api/embed"] = (200, json.dumps(body).encode())
                shutil.rmtree(self.cache, ignore_errors=True)
                proc = self.run_embed(self.rank_setup())
                self.assert_error_exit(proc, "malformed response")

    def test_zero_vector_is_an_error(self):
        data = self.rank_setup()
        self.fake.embedder = lambda t: [0.0, 0.0]
        self.assert_error_exit(self.run_embed(data), "zero vector")


# ---------------------------------------------------------------------------- judge stage

BODY_10 = "".join(f"line{i} = {i}\n" for i in range(1, 11))


def pair(new_file="new_same.py", existing_file="old.py", new_lines=(1, 2), existing_lines=(1, 2), **extra):
    return {"new_file": new_file, "new_lines": list(new_lines), "existing_file": existing_file,
            "existing_lines": list(existing_lines), "reason": "cosine 0.900 (model m)", **extra}


class JudgeStageTest(OllamaCase):
    def setUp(self):
        super().setUp()
        self.write_files({"new_same.py": "def f(x):\n    return x + 1\n",
                          "new_diff.py": "def g(x):\n    return x * 2\n",
                          "old.py": "def h(x):\n    return x + 1\n", "ten.py": BODY_10})

    def run_judge(self, previous, *extra, model=DECISION_MODEL, host=None, data=None):
        data = payload(previous=previous) if data is None else data
        return self.stage("ollama_judge_stage.py", ["--model", model, *extra], data, host)

    def test_keeps_same_and_drops_different(self):
        proc = self.run_judge([pair(), pair("new_diff.py")])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        (kept,) = proc.data["findings"]
        self.assertEqual(kept["new_file"], "new_same.py")
        m = proc.data["metrics"]
        self.assertEqual((m["pairs_in"], m["pairs_kept"], m["pairs_dropped"]), (2, 1, 1))

    def test_finding_is_unchanged_except_for_the_reason_with_p_same_to_three_decimals(self):
        original = pair(new_symbol="f", existing_symbol="h")
        proc = self.run_judge([original])
        self.assertEqual(proc.data["findings"], [{**original, "reason": "cosine 0.900 (model m); judge: same p(same)=0.912"}])

    def test_decision_request_shape(self):
        self.run_judge([pair()])
        (request,) = self.fake.bodies("/v1/systemone")
        self.assertEqual(request["model"], DECISION_MODEL)
        question = request["questions"]["dup"]
        self.assertEqual((question["type"], sorted(question["criteria"])), ("choice", ["different", "same"]))
        self.assertNotIn("options", request)
        for part in ("def f(x):\n    return x + 1", "def h(x):\n    return x + 1", "new_same.py", "lines 1-2"):
            self.assertIn(part, request["state"])

    def test_tokens_and_seconds_are_metrics(self):
        m = self.run_judge([pair(), pair("new_diff.py")]).data["metrics"]
        self.assertEqual((m["input_tokens"], m["output_tokens"]), (310, 0))
        self.assertGreaterEqual(m["model_seconds"], 0)

    def test_unparseable_answer_is_retried_once_then_kept_and_counted(self):
        self.fake.decider = lambda body: {"model": body["model"], "answers": {}}
        proc = self.run_judge([pair()])
        self.assertEqual(len(self.fake.bodies("/v1/systemone")), 2)
        (kept,) = proc.data["findings"]
        self.assertTrue(kept["reason"].endswith("; judge: unjudged"), kept["reason"])
        self.assertEqual(proc.data["metrics"]["unjudged_kept"], 1)

    def test_a_good_answer_on_the_retry_is_used(self):
        answers = iter([{"answers": {}}, None])
        self.fake.decider = lambda body: next(answers) or decision_answer(body["model"], 0.9)
        proc = self.run_judge([pair()])
        self.assertEqual(len(self.fake.bodies("/v1/systemone")), 2)
        self.assertTrue(proc.data["findings"][0]["reason"].endswith("; judge: same p(same)=0.900"))
        self.assertEqual(proc.data["metrics"]["unjudged_kept"], 0)

    def test_unjudged_keeps_a_probability_that_was_readable(self):
        self.fake.decider = lambda body: {"answers": {"dup": {"choice": "maybe", "probabilities": {"same": 0.5}}}}
        (kept,) = self.run_judge([pair()]).data["findings"]
        self.assertTrue(kept["reason"].endswith("; judge: unjudged p(same)=0.500"), kept["reason"])

    def test_malformed_probabilities_are_unjudged(self):
        for same in (None, "0.9", 1.5, -0.1):
            with self.subTest(same=same):
                self.fake.decider = lambda body: {"answers": {"dup": {"choice": "same", "probabilities": {"same": same}}}}
                (kept,) = self.run_judge([pair()]).data["findings"]
                self.assertIn("judge: unjudged", kept["reason"])

    def test_a_side_in_a_file_over_the_size_limit_is_unreadable(self):
        (self.checkout / "big.py").write_bytes(b"x = 1\n" * (client.MAX_FILE_BYTES // 6 + 1))
        proc = self.run_judge([pair(), pair(existing_file="big.py")])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((len(proc.data["findings"]), proc.data["metrics"]["unreadable"]), (1, 1))
        with self.assertRaisesRegex(judge.Unreadable, "big.py: over 256 KB, not read"):
            judge.read_side(self.checkout, "big.py", [1, 2], 0, None)

    def test_unreadable_findings_are_dropped_and_counted_without_asking_the_model(self):
        (self.checkout / "latin.py").write_bytes("x = '\xe9'\n".encode("latin-1"))
        bad = [pair(existing_file="missing.py"), pair(new_lines=(50, 60)), pair(existing_file="../escape.py"),
               pair(existing_file="/etc/hosts"), pair(existing_file="latin.py"),
               {k: v for k, v in pair().items() if k != "new_lines"},
               pair(new_lines=(1,)), pair(new_lines=(1, 2, 3)), pair(new_lines=("1", "2")),
               pair(new_lines=(0, 2)), pair(new_lines=(3, 2))]
        proc = self.run_judge([pair(), *bad])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(proc.data["findings"]), 1)
        self.assertEqual(proc.data["metrics"]["unreadable"], len(bad))
        self.assertEqual(len(self.fake.bodies("/v1/systemone")), 1)

    def test_no_readable_pair_at_all_is_an_error_naming_the_count_and_the_first_reason(self):
        no_lines = [{k: v for k, v in pair().items() if k != "new_lines"} for _ in range(4)]
        proc = self.run_judge(no_lines)
        self.assert_error_exit(proc, "none of the 4 previous findings", "lines missing or malformed")
        proc = self.run_judge([pair(existing_file="missing.py") for _ in range(5)])
        self.assert_error_exit(proc, "none of the 5 previous findings", "missing.py: not a file inside the checkout")
        self.assertEqual(self.fake.bodies("/v1/systemone"), [])
        self.assertEqual(self.run_judge([pair(), pair(existing_file="missing.py")]).returncode, 0)

    def test_a_lone_carriage_return_does_not_shift_the_line_numbers(self):
        (self.checkout / "cr.py").write_bytes(b"a\rb\nc\n")  # the embed stage numbers this as 2 lines
        self.run_judge([pair(new_file="cr.py", new_lines=(2, 2))])
        state = self.fake.bodies("/v1/systemone")[0]["state"]
        self.assertIn("lines 2-2, symbol (none)):\n```\nc\n```", state)

    def test_a_range_past_the_end_of_the_file_is_clipped_not_dropped(self):
        proc = self.run_judge([pair(new_lines=(2, 99))])
        self.assertEqual(len(proc.data["findings"]), 1)
        self.assertEqual(proc.data["metrics"]["unreadable"], 0)

    def test_no_previous_findings_is_an_error(self):
        for data in (payload(previous=None), {"case": {"id": "t"}}):
            proc = self.run_judge(None, data=data)
            self.assert_error_exit(proc, "previous_findings")

    def test_empty_previous_findings_is_a_valid_zero(self):
        proc = self.run_judge([])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((proc.data["findings"], proc.data["metrics"]["pairs_in"]), ([], 0))

    def test_preflight_rejects_a_model_without_the_capability(self):
        for api, model, needed in (("decision", CHAT_MODEL, "decision"), ("chat", DECISION_MODEL, "completion"),
                                   ("decision", EMBED_MODEL, "decision")):
            with self.subTest(api=api, model=model):
                self.fake.requests.clear()
                proc = self.run_judge([pair()], "--api", api, model=model)
                self.assert_error_exit(proc, needed)
                self.assertEqual([p for p, _ in self.fake.requests], ["/api/show"])

    def test_min_same_probability_replaces_the_models_choice(self):
        self.fake.decider = lambda body: decision_answer(body["model"], 0.4, choice="different")
        self.assertEqual(self.run_judge([pair()]).data["findings"], [])
        proc = self.run_judge([pair()], "--min-same-probability", "0.3")
        (kept,) = proc.data["findings"]
        self.assertTrue(kept["reason"].endswith("; judge: same p(same)=0.400"), kept["reason"])
        self.fake.decider = lambda body: decision_answer(body["model"], 0.6, choice="same")
        self.assertEqual(self.run_judge([pair()], "--min-same-probability", "0.7").data["findings"], [])

    def test_min_same_probability_is_decision_only_and_in_range(self):
        self.assertEqual(self.run_judge([pair()], "--api", "chat", "--min-same-probability", "0.5", model=CHAT_MODEL).returncode, 2)
        self.assertEqual(self.run_judge([pair()], "--min-same-probability", "1.5").returncode, 2)

    def test_http_400_and_413_keep_the_pair_as_too_long_whatever_the_message(self):
        for status, error in ((400, "prompt 0 has 15099 tokens; expected 1–2048 (input is never truncated)"),
                              (400, "anything"), (413, "text and schema must not exceed 64 KiB")):
            with self.subTest(status=status, error=error):
                self.fake.decider = lambda body, s=status, e=error: (s, {"error": e})
                proc = self.run_judge([pair()])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                (kept,) = proc.data["findings"]
                self.assertTrue(kept["reason"].endswith("; judge: too long"), kept["reason"])
                self.assertEqual(proc.data["metrics"]["too_long"], 1)
                self.assertEqual(len(self.fake.bodies("/v1/systemone")), 1, "a 400 or 413 is not retried")
                self.fake.requests.clear()

    def test_other_http_errors_are_an_error_exit(self):
        for status in (404, 500, 503):
            with self.subTest(status=status):
                self.fake.decider = lambda body, s=status: (s, {"error": "nope"})
                self.assert_error_exit(self.run_judge([pair()]), f"{status}" if status != 404 else "not found")

    def test_non_json_body_is_an_error_exit(self):
        self.fake.forced["/v1/systemone"] = (200, b"<html>")
        self.assert_error_exit(self.run_judge([pair()]), "malformed response")

    def test_guard_fires_when_every_pair_of_three_or_more_went_unjudged(self):
        self.fake.decider = lambda body: (400, {"error": "too long"})
        proc = self.run_judge([pair(), pair(), pair()])
        self.assert_error_exit(proc, "none of the 3 pairs could be judged")

    def test_guard_counts_mixed_too_long_and_unjudged(self):
        answers = iter([(400, {"error": "x"})])
        self.fake.decider = lambda body: next(answers, {"answers": {}})
        self.assert_error_exit(self.run_judge([pair(), pair(), pair()]), "none of the 3 pairs")

    def test_guard_stays_quiet_with_two_pairs_or_one_judged_pair(self):
        self.fake.decider = lambda body: (400, {"error": "too long"})
        proc = self.run_judge([pair(), pair()])
        self.assertEqual((proc.returncode, len(proc.data["findings"])), (0, 2))
        answers = iter([(400, {"error": "x"}), decision_answer("m", 0.9), (400, {"error": "x"})])
        self.fake.decider = lambda body: next(answers)
        self.assertEqual(self.run_judge([pair(), pair(), pair()]).returncode, 0)

    def test_guard_counts_only_readable_pairs(self):
        self.fake.decider = lambda body: (400, {"error": "x"})
        proc = self.run_judge([pair(), pair(), pair(existing_file="missing.py"), pair(existing_file="missing.py")])
        self.assertEqual(proc.returncode, 0, proc.stderr)  # only 2 judgeable pairs
        proc = self.run_judge([pair(), pair(), pair(), pair(existing_file="missing.py")])
        self.assert_error_exit(proc, "none of the 3 pairs")

    def test_max_code_lines_cuts_each_side_and_counts_the_pair(self):
        long_pair = pair(new_file="ten.py", existing_file="ten.py", new_lines=(1, 10), existing_lines=(1, 10))
        proc = self.run_judge([long_pair], "--max-code-lines", "3")
        (request,) = self.fake.bodies("/v1/systemone")
        self.assertEqual(request["state"].count("... (7 more lines cut)"), 2)
        self.assertIn("line3 = 3", request["state"])
        self.assertNotIn("line4 = 4", request["state"])
        self.assertEqual(proc.data["metrics"]["pairs_cut"], 1)
        self.fake.requests.clear()
        proc = self.run_judge([long_pair])
        self.assertIn("line10 = 10", self.fake.bodies("/v1/systemone")[0]["state"])
        self.assertEqual(proc.data["metrics"]["pairs_cut"], 0)

    def test_context_lines_widen_the_range_and_clip_at_the_file_edges(self):
        self.run_judge([pair(new_file="ten.py", existing_file="ten.py", new_lines=(5, 5), existing_lines=(1, 1))],
                       "--context-lines", "2")
        state = self.fake.bodies("/v1/systemone")[0]["state"]
        self.assertIn("line3 = 3\nline4 = 4\nline5 = 5\nline6 = 6\nline7 = 7", state)
        self.assertNotIn("line8 = 8", state)
        self.assertIn("line1 = 1\nline2 = 2\nline3 = 3", state)

    def test_custom_prompt_is_filled_in_one_pass(self):
        (self.tmp / "p.md").write_text("NEW {new_file}:{new_symbol}\n{new_code}\nOLD\n{existing_code}\n{unknown}")
        self.write_files({"new_same.py": "x = '{existing_code} {new_file}'\n", "old.py": "y = {}\n"})
        self.run_judge([pair(new_symbol="f")], "--prompt", str(self.tmp / "p.md"))
        (request,) = self.fake.bodies("/v1/systemone")
        self.assertEqual(request["state"], "NEW new_same.py:f\nx = '{existing_code} {new_file}'\nOLD\ny = {}\n{unknown}")

    def test_prompt_without_the_code_placeholders_is_an_error(self):
        (self.tmp / "p.md").write_text("only {new_code}")
        proc = self.run_judge([pair()], "--prompt", str(self.tmp / "p.md"))
        self.assert_error_exit(proc, "{existing_code}")
        self.assertEqual(self.run_judge([pair()], "--prompt", str(self.tmp / "missing.md")).returncode, 1)

    def test_chat_request_carries_the_schema_and_deterministic_options(self):
        proc = self.run_judge([pair()], "--api", "chat", model=CHAT_MODEL)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        (request,) = self.fake.bodies("/api/chat")
        self.assertIs(request["stream"], False)
        self.assertEqual(request["options"], {"temperature": 0, "seed": 42})
        self.assertEqual(request["format"], judge.CHAT_SCHEMA)
        self.assertEqual(request["format"]["properties"]["verdict"]["enum"], ["same", "different"])
        self.assertEqual(len(request["messages"]), 1)
        (kept,) = proc.data["findings"]
        self.assertEqual(kept["reason"], "cosine 0.900 (model m); judge: same: looks the same")
        m = proc.data["metrics"]
        self.assertEqual((m["prompt_eval_count"], m["eval_count"]), (50, 9))
        self.assertNotIn("input_tokens", m)

    def test_chat_drops_different(self):
        self.fake.chatter = lambda body: chat_answer(body["model"], json.dumps({"verdict": "different", "reason": "no"}))
        self.assertEqual(self.run_judge([pair()], "--api", "chat", model=CHAT_MODEL).data["findings"], [])

    def test_chat_retry_changes_the_seed_and_adds_a_turn_then_keeps_the_pair(self):
        for content in ("not json", json.dumps({"verdict": "maybe", "reason": "x"}), json.dumps({"verdict": "same"})):
            with self.subTest(content=content):
                self.fake.requests.clear()
                self.fake.chatter = lambda body, c=content: chat_answer(body["model"], c)
                proc = self.run_judge([pair()], "--api", "chat", model=CHAT_MODEL)
                first, second = self.fake.bodies("/api/chat")
                self.assertEqual((first["options"]["seed"], second["options"]["seed"]), (42, 43))
                self.assertGreater(len(second["messages"]), len(first["messages"]))
                self.assertIn("Answer only with the JSON object", second["messages"][-1]["content"])
                (kept,) = proc.data["findings"]
                self.assertTrue(kept["reason"].endswith("; judge: unjudged"), kept["reason"])
                self.assertEqual(proc.data["metrics"]["unjudged_kept"], 1)

    def test_server_down(self):
        self.assert_error_exit(self.run_judge([pair()], host=f"http://127.0.0.1:{free_port()}"), "not reachable")

    def test_model_not_pulled_names_the_pull_command(self):
        proc = self.run_judge([pair()], model="not-pulled")
        self.assert_error_exit(proc, "ollama pull not-pulled")


# ------------------------------------------------------------------------- end to end


class EndToEndTest(OllamaCase):
    """The demo repository through dup_eval.py, with the stages talking to the fake server."""

    def test_planted_duplicates_are_caught_by_both_arms(self):
        fx = demo.build(self.tmp / "fx")
        self.fake.embedder = token_embedder
        self.fake.decider = same_when_shared_token
        embed_cmd = [sys.executable, str(HARNESS / "ollama_embed_stage.py"), "--model", EMBED_MODEL,
                     "--cache", str(self.cache), "--allow-temp-cache", "--host", self.fake.url,
                     "--min-similarity", "0.5"]
        judge_cmd = [sys.executable, str(HARNESS / "ollama_judge_stage.py"), "--model", DECISION_MODEL,
                     "--host", self.fake.url]
        arms = {"arms": [
            {"name": "embeddings-only", "needs_base": False, "stages": [{"command": embed_cmd, "timeout": 60}]},
            {"name": "embeddings-then-judge", "needs_base": False,
             "stages": [{"command": embed_cmd, "timeout": 60}, {"command": judge_cmd, "timeout": 60}]}]}
        (self.tmp / "arms.json").write_text(json.dumps(arms))
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        out = self.tmp / "out"
        proc = subprocess.run(
            [sys.executable, str(HARNESS / "dup_eval.py"), "--cases", str(fx["cases"]), "--arms",
             str(self.tmp / "arms.json"), "--out", str(out), "--allow-temp-out"],
            capture_output=True, text=True, timeout=120, env=dict(os.environ, TMPDIR=str(scratch)))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads((out / "results.json").read_text())
        for arm in ("embeddings-only", "embeddings-then-judge"):
            with self.subTest(arm=arm):
                (run,) = results["arms"][arm]["cases"][demo.CASE_ID]["runs"]
                self.assertEqual(run["status"], "ok", run.get("error"))
                expected = results["arms"][arm]["cases"][demo.CASE_ID]["expected"]
                self.assertEqual({k: v["caught_deterministic"] for k, v in expected.items()},
                                 {"fmt": 1, "slug": 1, "tz-const": 1, "tz-rule": 1, "clamp": 1})
        judged = results["arms"]["embeddings-then-judge"]["cases"][demo.CASE_ID]["runs"][0]
        self.assertEqual(judged["stages"][1]["metrics"]["unreadable"], 0)
        self.assertGreater(judged["stages"][1]["metrics"]["pairs_in"], 0)
        # the demo has 10 chunks; the second arm reads all of them from the first arm's cache
        self.assertEqual(sum(len(b["input"]) for b in self.fake.bodies("/api/embed")), 10)

    def test_judge_as_the_first_stage_is_an_error_run_not_a_zero(self):
        fx = demo.build(self.tmp / "fx")
        judge_cmd = [sys.executable, str(HARNESS / "ollama_judge_stage.py"), "--model", DECISION_MODEL,
                     "--host", self.fake.url]
        (self.tmp / "arms.json").write_text(json.dumps({"arms": [
            {"name": "judge-first", "needs_base": False, "stages": [{"command": judge_cmd, "timeout": 60}]}]}))
        out = self.tmp / "out"
        proc = subprocess.run(
            [sys.executable, str(HARNESS / "dup_eval.py"), "--cases", str(fx["cases"]), "--arms",
             str(self.tmp / "arms.json"), "--out", str(out), "--allow-temp-out"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads((out / "results.json").read_text())
        (run,) = results["arms"]["judge-first"]["cases"][demo.CASE_ID]["runs"]
        self.assertEqual(run["status"], "error")


if __name__ == "__main__":
    unittest.main()

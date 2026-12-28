"""A Figma stand-in for the tests, at the network boundary: it answers the script's HTTP requests, so the real
Client, Ledger, argparse and file handling run. All ids, names and versions are synthetic."""

import contextlib
import email.message
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figma_snapshot as fs  # ty: ignore[unresolved-import]

RENDER_HOST = "https://render.example/"


def frame(fid: str, name: str, x: float = 0, text: str = "Hi") -> dict:
    return {"id": fid, "name": name, "type": "FRAME",
            "absoluteBoundingBox": {"x": x, "y": 0, "width": 100, "height": 200},
            "children": [{"id": f"{fid}0", "name": "Title", "type": "TEXT", "characters": text,
                          "absoluteBoundingBox": {"x": x + 5, "y": 10, "width": 50, "height": 20}}]}


def page(pid: str, name: str, *frames: dict) -> dict:
    return {"id": pid, "name": name, "type": "CANVAS", "children": list(frames)}


class Response(io.BytesIO):
    headers = email.message.Message()

    def info(self) -> email.message.Message:
        return self.headers


class FakeFigma:
    """`pages` answer /nodes, `images` overrides what a layer renders to: bytes, None (Figma can't render it) or
    an exception (its download fails)."""

    def __init__(self, *pages: dict, version: str = "v1"):
        self.version = version
        self.pages = {p["id"]: p for p in pages}
        self.images: dict[str, bytes | Exception | None] = {}
        self.refuse_images_from_call: int | None = None
        self.tier1: list[str] = []
        self.download_headers: list[dict] = []

    def urlopen(self, request, *_args, **_kwargs) -> Response:
        url = request if isinstance(request, str) else request.full_url
        if url.startswith(RENDER_HOST):
            self.download_headers.append({} if isinstance(request, str) else dict(request.headers))
            body = self.images.get(urllib.parse.unquote(url.removeprefix(RENDER_HOST)), b"rendered " + self.version.encode())
            if isinstance(body, Exception):
                raise body
            return Response(body or b"")
        path = url.removeprefix(fs.API)
        return Response(json.dumps(self.answer(path)).encode())

    def answer(self, path: str) -> dict:
        ids = urllib.parse.parse_qs(urllib.parse.urlparse(path).query, separator="&").get("ids", [""])[0].split(",")
        if path.endswith("/meta"):
            return {"file": {"version": self.version, "last_touched_at": "2026-01-01T00:00:00Z"}}
        if "/comments" in path:
            return {"comments": []}
        self.tier1.append(path)
        if "/nodes?" in path:
            return {"version": self.version,
                    "nodes": {i: {"document": self.pages[i]} if i in self.pages else None for i in ids}}
        images_calls = sum(p.startswith("/images/") for p in self.tier1)
        if self.refuse_images_from_call and images_calls >= self.refuse_images_from_call:
            headers = email.message.Message()
            headers["Retry-After"] = "1000"
            raise urllib.error.HTTPError(fs.API + path, 429, "Too Many Requests", headers, io.BytesIO())
        return {"images": {i: None if i in self.images and self.images[i] is None
                           else RENDER_HOST + urllib.parse.quote(i, safe="") for i in ids}}


class FigmaCase(unittest.TestCase):
    """Runs the command line against a FakeFigma, in a throwaway snapshot dir."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def configure(self, *targets: dict, **settings) -> None:
        (self.root / "targets.json").write_text(json.dumps({"op_ref": None, "targets": list(targets), **settings}))

    def seed_ledger(self, stamps: list[str], **extra) -> None:
        data: dict = {}
        for s in stamps:
            data.setdefault(s[:7], []).append({"at": s, "call": "/files/x/nodes", **extra})
        (self.root / "tier1-ledger.json").write_text(json.dumps(data))

    def run_cli(self, figma: FakeFigma, *args: str) -> tuple[object, str, str]:
        """(exit status, stdout, stderr). A SnapshotError exits with its message, as in the terminal."""
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.object(fs.urllib.request, "urlopen", figma.urlopen),
              mock.patch.dict(os.environ, {"FIGMA_TOKEN": "synthetic-token"}),
              mock.patch.object(sys, "argv", ["figma_snapshot.py", "--dir", str(self.root), *args]),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            with self.assertRaises(SystemExit) as stop:
                fs.main()
        return stop.exception.code, out.getvalue(), err.getvalue()

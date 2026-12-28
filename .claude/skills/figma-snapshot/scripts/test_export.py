"""Unit tests for `export`, the SVG download. Run: python3 -m unittest test_export"""

import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_figma import FakeFigma, FigmaCase, fs  # ty: ignore[unresolved-import]

XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'


def svg(body: str = "", attrs: str = "") -> bytes:
    return f'<svg width="32" height="32" xmlns="http://www.w3.org/2000/svg" {attrs}>{body}</svg>'.encode()


# The shapes Figma's own exports use: a mask, a clip path, a gradient, an internal <use>, an inline style.
FIGMA_LIKE = svg(f"""
<g clip-path="url(#clip0_1_2)"><mask id="m" style="mask-type:luminance" maskUnits="userSpaceOnUse"><path d="M0 0H32"/></mask>
<g mask="url(#m)"><path d="M4 4L28 28" fill="url('#paint0')" stroke="#1A2B3C"/></g><use xlink:href="#shape" {XLINK}/></g>
<defs><linearGradient id="paint0"><stop stop-color="white"/></linearGradient><clipPath id="clip0_1_2"><rect/></clipPath>
<path id="shape" d="M0 0"/></defs>""", 'viewBox="0 0 32 32" fill="none"')

# name: (part of the reason it must be refused for, file)
UNSAFE = {
    "script": ("<script>", svg("<script>alert(1)</script>")),
    "nested script": ("<script>", svg("<g><defs><script/></defs></g>")),
    "event attribute": ("event attribute 'onload'", svg("<path/>", 'onload="alert(1)"')),
    "event attribute in capitals": ("event attribute 'onclick'", svg('<path ONCLICK="alert(1)"/>')),
    "external href": ("external reference", svg('<image href="https://evil.example/x.png"/>')),
    "external xlink:href": ("external reference", svg(f'<use xlink:href="https://evil.example/x.svg#a" {XLINK}/>')),
    "javascript href": ("external reference", svg('<use href="javascript:alert(1)"/>')),
    "link": ("<a> element", svg('<a href="#x"><path/></a>')),
    "data href": ("external reference", svg('<image href="data:image/png;base64,AAAA"/>')),
    "href that starts with a space": ("external reference", svg('<use href=" https://evil.example/#a"/>')),
    "xml:base": ("something from outside: base", svg('<use href="#a"/>', 'xml:base="https://evil.example/"')),
    "external url()": ("something from outside: fill", svg('<path fill="url(https://evil.example/x.svg#a)"/>')),
    "quoted external url()": ("something from outside: style", svg("""<path style="fill:URL( 'https://evil.example/#a')"/>""")),
    "escaped url()": ("something from outside: style", svg(r'<path style="fill:u\72l(https://evil.example/#a)"/>')),
    "image-set()": ("something from outside: style", svg("""<path style="mask:image-set('https://evil.example/x' 1x)"/>""")),
    "style element": ("<style>", svg("<style>@import 'https://evil.example/x.css';</style>")),
    "set element": ("<set>", svg('<use><set attributeName="href" to="javascript:alert(1)"/></use>')),
    "animate element": ("<animate>", svg('<use><animate attributeName="href" values="javascript:alert(1)"/></use>')),
    "HTML in foreignObject": ("<foreignObject>", svg('<foreignObject><p xmlns="http://www.w3.org/1999/xhtml">x</p></foreignObject>')),
    "HTML element": ("xhtml}p> element", svg('<g><p xmlns="http://www.w3.org/1999/xhtml">x</p></g>')),
    "iframe in the SVG namespace": ("<iframe>", svg('<g><iframe srcdoc="x"/></g>')),
    "comment that HTML ends early": ("a comment", svg("<!--><img src=x onerror=alert(1)>-->")),
    "CDATA that HTML ends early": ("a CDATA", svg("<desc><g><![CDATA[x><img src=x onerror=alert(1)>]]></g></desc>")),
    "desc, whose content HTML reads as HTML": ("<desc>", svg("<desc>x</desc>")),
    "stylesheet instruction": ("processing instruction", b'<?xml-stylesheet href="https://evil.example/x.css"?>' + svg()),
    "doctype": ("DOCTYPE", b"<!DOCTYPE svg>" + svg()),
    "entity bomb": ("DOCTYPE", b'<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>' + svg("<text>&b;</text>")),
    "script in UTF-16": ("not UTF-8", svg("<script/>").decode().encode("utf-16")),
    "HTML root": ("root element is 'html'", b"<html><body/></html>"),
    "svg root without the namespace": ("root element is 'svg'", b"<svg/>"),
    "svg inside another root": ("root element is 'x'", b"<x>" + svg() + b"</x>"),
    "truncated": ("doesn't parse", svg("<path/>")[:-6]),
    "doctype in UTF-16 without a byte order mark": ("NUL", ("<!DOCTYPE svg>" + svg().decode()).encode("utf-16-le")),
    "PNG": ("not UTF-8", b"\x89PNG\r\n"),
    "not XML": ("doesn't parse", b"Internal error"),
    "empty": ("doesn't parse", b""),
}


class SvgProblemTest(unittest.TestCase):
    def test_a_figma_like_svg_is_accepted(self):
        self.assertIsNone(fs.svg_problem(FIGMA_LIKE))
        self.assertIsNone(fs.svg_problem(b'<?xml version="1.0" encoding="UTF-8"?>\n' + FIGMA_LIKE))

    def test_unsafe_or_broken_files_are_refused(self):
        for name, (reason, data) in UNSAFE.items():
            with self.subTest(name):
                self.assertIn(reason, fs.svg_problem(data) or "accepted")


class ExportTest(FigmaCase):
    IDS = ("I12:34;56:78", "I12:34;56:90")

    def setUp(self) -> None:
        super().setUp()
        self.configure({"name": "app", "file_key": "KEY", "nodes": []})
        self.figma = FakeFigma()
        self.figma.images = dict.fromkeys(self.IDS, FIGMA_LIKE)

    def files(self) -> set[str]:
        return {str(p.relative_to(self.root)) for p in self.root.rglob("*.svg")}

    def test_one_tier_1_call_with_encoded_ids_writes_one_file_per_layer(self):
        code, out, _ = self.run_cli(self.figma, "export", "app", *self.IDS)
        self.assertEqual(code, 0)
        self.assertEqual(self.figma.tier1, ["/images/KEY?ids=I12%3A34%3B56%3A78,I12%3A34%3B56%3A90"
                                            "&format=svg&svg_outline_text=true"])
        self.assertEqual(self.files(), {"app/_svg/I12-34-56-78.svg", "app/_svg/I12-34-56-90.svg"})
        self.assertEqual((self.root / "app/_svg/I12-34-56-78.svg").read_bytes(), FIGMA_LIKE)
        self.assertIn("2/2 SVGs written", out)
        self.assertIn("1/15 used", out)

    def test_the_download_does_not_send_the_figma_token(self):
        self.run_cli(self.figma, "export", "app", self.IDS[0])
        self.assertEqual(self.figma.download_headers, [{}])

    def test_the_same_layer_in_url_form_is_exported_once(self):
        self.run_cli(self.figma, "export", "app", self.IDS[0], "I12-34;56-78")
        self.assertEqual(self.figma.tier1, ["/images/KEY?ids=I12%3A34%3B56%3A78&format=svg&svg_outline_text=true"])

    def test_out_picks_the_folder(self):
        self.run_cli(self.figma, "export", "app", self.IDS[0], "--out", str(self.root / "assets" / "icons"))
        self.assertEqual(self.files(), {"assets/icons/I12-34-56-78.svg"})

    def test_dry_run_prints_the_call_and_spends_nothing(self):
        code, out, _ = self.run_cli(self.figma, "export", "app", *self.IDS, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("GET /images/KEY?ids=I12%3A34%3B56%3A78,I12%3A34%3B56%3A90&format=svg&svg_outline_text=true", out)
        self.assertIn("1 Tier 1 call(s)", out)
        self.assertEqual((self.figma.tier1, sorted(p.name for p in self.root.iterdir())), ([], ["targets.json"]))

    def test_51_layers_go_out_in_two_calls(self):
        ids = [f"1:{n}" for n in range(51)]
        self.figma.images = dict.fromkeys(ids, FIGMA_LIKE)
        self.run_cli(self.figma, "export", "app", *ids)
        self.assertEqual((len(self.figma.tier1), len(self.files())), (2, 51))

    def test_a_layer_that_fails_does_not_lose_the_others(self):
        for name, body, reason in (("unsafe", UNSAFE["script"][1], "refused, it has a <script> element"),
                                   ("not rendered", None, "Figma returned no image"),
                                   ("download error", TimeoutError("timed out"), "not saved: timed out")):
            with self.subTest(name):
                self.figma.images["9:9"] = body
                code, out, err = self.run_cli(self.figma, "export", "app", "9:9", self.IDS[0])
                self.assertEqual(code, 1)
                self.assertIn(f"9:9: {reason}", err)
                self.assertIn("1/2 SVGs written", out)
                self.assertEqual(self.files(), {"app/_svg/I12-34-56-78.svg"})

    def test_a_429_on_a_later_call_keeps_the_files_of_the_first(self):
        ids = [f"1:{n}" for n in range(51)]
        self.figma.images = dict.fromkeys(ids, FIGMA_LIKE)
        self.figma.refuse_images_from_call = 2
        code, _, _ = self.run_cli(self.figma, "export", "app", *ids)
        self.assertIn("429 on a Tier 1 call", str(code))
        self.assertEqual(len(self.files()), 50)

    def test_an_invalid_id_is_refused_before_any_call(self):
        code, _, _ = self.run_cli(self.figma, "export", "app", self.IDS[0], "../../x")
        self.assertIn("invalid node id '../../x'", str(code))
        self.assertEqual(self.figma.tier1, [])

    def test_an_unusable_output_folder_is_refused_before_any_call(self):
        code, _, _ = self.run_cli(self.figma, "export", "app", self.IDS[0], "--out", str(self.root / "targets.json"))
        self.assertIn("no call made", str(code))
        self.assertEqual(self.figma.tier1, [])

    def test_an_export_that_writes_nothing_leaves_no_empty_folder(self):
        self.figma.images["9:9"] = None
        self.run_cli(self.figma, "export", "app", "9:9")
        self.figma.refuse_images_from_call = 1
        for args in (["9:9"], ["9:9", "--out", str(self.root / "assets" / "icons")]):
            self.run_cli(self.figma, "export", "app", *args)  # a 429, then the block it records
        self.assertEqual(len(self.figma.tier1), 2)
        self.assertEqual([p.name for p in self.root.iterdir() if p.is_dir()], [])

    def test_an_output_folder_that_was_already_there_is_kept(self):
        (self.root / "icons").mkdir()
        (self.root / "icons" / "mine.txt").write_text("x")
        self.figma.images["9:9"] = None
        self.run_cli(self.figma, "export", "app", "9:9", "--out", str(self.root / "icons"))
        self.assertTrue((self.root / "icons" / "mine.txt").exists())

    def test_the_monthly_budget_applies(self):
        self.seed_ledger([fs.utc_stamp()] * 15)
        code, _, _ = self.run_cli(self.figma, "export", "app", self.IDS[0])
        self.assertIn("Tier 1 budget used up: 15/15", str(code))
        self.assertEqual(self.figma.tier1, [])
        code, _, _ = self.run_cli(self.figma, "export", "app", self.IDS[0], "--over-budget")
        self.assertEqual((code, len(self.figma.tier1)), (0, 1))

    def test_a_recorded_429_blocks_it_even_over_budget(self):
        self.seed_ledger([fs.utc_stamp()], refused=True, retry_after=100000)
        code, _, _ = self.run_cli(self.figma, "export", "app", self.IDS[0], "--over-budget")
        self.assertIn("Retry-After that ends", str(code))
        self.assertEqual(self.figma.tier1, [])


if __name__ == "__main__":
    unittest.main()

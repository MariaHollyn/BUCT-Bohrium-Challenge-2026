"""Native object round trips and failure recovery for the bundled demonstration."""

import sys

sys.dont_write_bytecode = True
import contextlib, io, json, unittest, subprocess, tempfile, copy, hashlib
from pathlib import Path

try:
    from pptx import Presentation
except ImportError as exc:
    raise RuntimeError(
        "Install python-pptx and Pillow for native presentation files. Missing module: " + str(exc.name)
    ) from exc
from fixture import create

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ppt_engine as engine
import native_deck as nd


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


class NativeWorkflow(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.inp = self.root / "in"
        self.work = self.root / "work"
        self.out = self.root / "out"
        self.spec = create(self.inp, True)
        self.args = [
            "--case",
            str(self.inp / "case.json"),
            "--input",
            str(self.inp),
            "--work",
            str(self.work),
            "--output",
            str(self.out),
        ]
        self.init()

    def init(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(engine.main(["init", *self.args]), 0)

    def build(self, spec=None, ok=True, strict=True):
        p = self.work / "deck-spec.json"
        p.write_text(json.dumps(self.spec if spec is None else spec), encoding="utf8")
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            result = engine.main(
                [
                    "build",
                    *self.args,
                    "--spec",
                    str(p),
                    "--index",
                    str(self.work / "material-index.json"),
                    "--no-preview",
                ]
                + (["--strict"] if strict else [])
            )
        self.assertEqual(result, 0 if ok else 1, buf.getvalue())
        validation = read(self.out / "validation.json")
        self.assertEqual(validation["passed"], ok, validation)
        if ok:
            res = read(self.out / "result.json")
            self.assertEqual(res["pptx_file"], "final.pptx")
            self.assertEqual(set(res), {"case_id", "status", "pptx_file", "actual_slide_count"})
            self.assertEqual(read(self.out / "page-audit.json")["template_parts_changed"], [])
            return Presentation(str(self.out / "final.pptx"))
        return str(validation["errors"])

    def verify(self):
        return subprocess.run(
            [sys.executable, "-B", str(self.out / "verify_pptx_deck.py"), str(self.out), str(self.inp)],
            capture_output=True,
        ).returncode

    def test_changed_inputs_and_recovery(self):
        self.build()
        self.assertEqual(self.verify(), 0)
        p = self.inp / "source.md"
        content = p.read_bytes()
        p.write_bytes(content + b"\n")
        self.assertIn("changed since init", self.build(ok=False))
        self.assertNotEqual(self.verify(), 0)
        p.write_bytes(content)
        self.build()
        self.assertEqual(self.verify(), 0)
        (self.out / "speaker-notes.md").write_text("wrong", encoding="utf8")
        self.assertNotEqual(self.verify(), 0)

    def test_column_width_sum_and_floor(self):
        sizes = nd.column_widths(
            [["ID", "Long measurement name", "Error", "State", "产率", "Time", "Voltage", "Dose"]],
            2400000,
        )
        self.assertEqual(sum(sizes), 2400000)
        self.assertGreater(min(sizes), 100000)
        self.assertGreater(sizes[1], sizes[0])

    def test_schema_file_name_and_missing_required_pdf(self):
        p = self.inp / "case.json"
        case = read(p)
        c = case["output_contract"]
        c["properties"]["pdf_file"] = {"type": "string", "const": "review.pdf"}
        c["required"].append("pdf_file")
        p.write_text(json.dumps(case), encoding="utf8")
        self.init()
        self.assertIn("review.pdf", self.build(ok=False))
        self.assertTrue((self.work / "failed-draft" / "final.pptx").is_file())
        self.assertFalse((self.out / "final.pptx").is_file())

    def test_multiple_edits_to_one_object_read_back_as_a_chain(self):
        import editor
        spec = copy.deepcopy(self.spec)
        first = spec["slides"][0]["patches"]
        first.append(dict(shape_id=first[0]["shape_id"], old="baseline", new="enrollment"))
        second = spec["slides"][1]["patches"]
        second.append(dict(shape_id=second[0]["shape_id"], operation="replace_cell",
                           cell=[2, 1], old="85%", new="86%"))
        editor.prepare(spec, self.inp)
        doc = Presentation(str(self.inp / "starting.pptx"))
        records = editor.build(doc, spec, self.inp, None)
        buf = io.BytesIO()
        doc.save(buf)
        buf.seek(0)
        saved = Presentation(buf)
        self.assertEqual(saved.slides[0].shapes[1].text, "Recovery 93.6% at enrollment")
        self.assertEqual(saved.slides[1].shapes[1].table.cell(2, 1).text, "86%")
        editor.review(saved, spec, self.inp, records)
        self.assertTrue(all(rec["reopened_verified"] for rec in records))
        records[0]["operations"][0]["after"] = "inconsistent intermediate text"
        editor.review(saved, spec, self.inp, records)
        self.assertFalse(records[0]["reopened_verified"])

    def test_rich_text_table_image_and_chart(self):
        source = self.inp / "starting.pptx"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        deck = self.build()
        before = Presentation(str(source))
        runs = deck.slides[0].shapes[1].text_frame.paragraphs[0].runs
        self.assertEqual([r.text for r in runs], ["Recovery ", "93.", "6%", " at baseline"])
        self.assertTrue(all(r.font.bold for r in runs[1:3]))
        self.assertEqual(runs[-1].hyperlink.address, "https://example.org/figure")
        self.assertEqual(deck.slides[0].shapes[-1].image.blob, (self.inp / "revision.png").read_bytes())
        self.assertEqual(deck.slides[2].shapes[-1].image.blob, (self.inp / "source.png").read_bytes())
        self.assertEqual(nd.snapshot(deck.slides[2]), nd.snapshot(before.slides[2]))
        self.assertEqual(deck.slides[1].shapes[1].table.cell(2, 1).text, "85%")
        self.assertEqual(list(deck.slides[1].shapes[2].chart.series[0].values), [61, 85])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
        for sl, orig in zip(deck.slides, before.slides):
            self.assertEqual(
                sl.notes_slide.notes_text_frame.text, orig.notes_slide.notes_text_frame.text
            )
        diff = read(self.out / "slide-diff-ledger.json")
        self.assertTrue(all(d["reopened_verified"] for d in diff))
        self.assertTrue(diff[1]["operations"][-1]["workbook_verified"])
        report = (self.out / "slide-diff-report.md").read_text("utf8")
        self.assertIn("Rate / B", report)
        self.assertIn("revision.png", report)
        self.assertNotIn("'series':", report)
        self.assertTrue(read(self.out / "page-audit.json")["pages"][2]["untouched_xml"])

    def test_wrong_page_and_ambiguous_text(self):
        s = copy.deepcopy(self.spec)
        s["slides"][0]["slide_number"] = 4
        self.assertIn("outside original", self.build(s, False))
        s["slides"][0]["slide_number"] = 2
        self.assertIn("repeated", self.build(s, False))
        s = copy.deepcopy(self.spec)
        s["slides"][0]["patches"][0]["old"] = "8.2%"
        self.assertIn("ambiguous", self.build(s, False))
        s["slides"][0]["patches"][0]["old"] = "e"
        self.assertIn("ambiguous", self.build(s, False))
        s["slides"][0]["patches"][0]["old"] = "1.2%"
        self.assertIn("part of a number", self.build(s, False))

    def test_unit_and_chart_preconditions(self):
        bad = copy.deepcopy(self.spec)
        bad["slides"][0]["patches"][0]["new"] = "93.6 mg"
        self.assertIn("unsupported number or unit", self.build(bad, False))
        self.spec["slides"][1]["chart"]["expected_labels"] = ["B", "A"]
        self.assertIn("category precondition", self.build(ok=False))

    def test_explicit_append_and_notes(self):
        self.spec["slide_count_target"] = 4
        self.spec["slides"].append(
            dict(
                action="append",
                slide_number=4,
                layout_index=1,
                title="New yield",
                narrative_role="conclusion",
                bullets=["Yield reached 85%."],
                speaker_notes="Discuss the sample size.",
                source_anchors=self.spec["slides"][0]["source_anchors"],
            )
        )
        deck = self.build()
        self.assertEqual(len(deck.slides), 4)
        self.assertEqual(deck.slides[-1].shapes.title.text, "New yield")
        self.assertEqual(deck.slides[-1].notes_slide.notes_text_frame.text, "Discuss the sample size.")

    def test_compress_existing_body_with_full_old_text(self):
        p = self.inp / "starting.pptx"
        doc = Presentation(str(p))
        body = doc.slides[2].shapes[1]
        body.text = "Scale remains untested.\nTest other sites.\nPlan a pilot."
        doc.save(str(p))
        self.init()
        self.spec["slides"] = [
            dict(
                slide_number=3,
                edit_reason="Shorten discussion",
                patches=[
                    dict(
                        shape_id=body.shape_id,
                        operation="replace_paragraphs",
                        old=body.text,
                        new="Plan a pilot.\nTest other sites.",
                    )
                ],
            )
        ]
        deck = self.build()
        self.assertEqual(deck.slides[2].shapes[1].text, "Plan a pilot.\nTest other sites.")

    def test_new_slide_from_existing_template_and_csv(self):
        template = "template.pptx" if (self.inp / "template.pptx").exists() else "starting.pptx"
        anchor = {
            "source_rel": "source.md",
            "locator": "Update",
            "quote": "Recovery 93.6% at baseline. New yield 85%.",
        }
        page = dict(
            slide_number=1,
            layout_index=1,
            narrative_role="findings",
            title="复核后的基线回收率为 93.6%",
            bullets=["新方法的产率为 85%"],
            speaker_notes="分别说明回收率和产率的计算口径。",
            table={"source_rel": "chart.csv", "columns": ["Method", "Rate"]},
            source_anchors=[anchor],
        )
        spec = dict(mode="from_template", template_rel=template, slide_count_target=1, slides=[page])
        deck = self.build(spec)
        self.assertEqual(len(deck.slides), 1)
        table = next(s.table for s in deck.slides[0].shapes if s.has_table)
        self.assertEqual(table.cell(2, 1).text, "85")
        self.assertEqual(deck.slides[0].shapes.title.text, page["title"])
        self.assertEqual(self.verify(), 0)

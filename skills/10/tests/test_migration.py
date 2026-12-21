"""Native object round trips and failure recovery for the bundled demonstration."""

import sys

sys.dont_write_bytecode = True
import contextlib, io, json, unittest, subprocess, tempfile, copy
from pathlib import Path

try:
    from pptx import Presentation
    from pptx.util import Inches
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
        self.spec = create(self.inp, False)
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

    def test_all_objects_and_real_layout(self):
        deck = self.build()
        orig = Presentation(str(self.inp / "starting.pptx"))
        self.assertEqual(len(deck.slides), 3)
        self.assertEqual(deck.slide_width, Inches(10))
        self.assertTrue(all(sl.slide_layout.name == "Study comparison" for sl in deck.slides))
        self.assertTrue(all(sl.shapes.title.text != "Remove sample" for sl in deck.slides))
        r = deck.slides[0].placeholders[1].text_frame.paragraphs[0].runs
        self.assertTrue(r[1].font.bold)
        self.assertEqual(r[-1].hyperlink.address, "https://example.org/figure")
        self.assertTrue(deck.slides[0].placeholders[1]._element.xpath(".//a:buNone"))
        for a, b in zip(orig.slides, deck.slides):
            self.assertEqual(a.notes_slide.notes_text_frame.text, b.notes_slide.notes_text_frame.text)
        ledger = read(self.out / "slide-diff-ledger.json")
        self.assertEqual(sum(len(r["mappings"]) for r in ledger), 9)
        self.assertTrue(all(r["reopened_verified"] for r in ledger))
        chart = next(s for s in deck.slides[1].shapes if s.has_chart)
        self.assertEqual(list(chart.chart.series[0].values), [61, 83])
        workbook = lambda sh: next(
            rel.target_part.blob
            for rel in sh.chart.part.rels.values()
            if rel.reltype.endswith("/package")
        )
        self.assertEqual(workbook(chart), workbook(orig.slides[1].shapes[2]))
        self.assertEqual(next(s for s in deck.slides[1].shapes if s.has_table).height, Inches(2))

    def test_automatic_layout_and_reverse_aspect(self):
        for name, w in [("starting", 10), ("template", 13.333)]:
            p = self.inp / (name + ".pptx")
            doc = Presentation(str(p))
            doc.slide_width = Inches(w)
            if name == "starting":
                sl = doc.slides.add_slide(doc.slide_layouts[5])
                sl.shapes.title.text = "A single finding"
                sl.shapes.add_textbox(
                    Inches(1), Inches(2), Inches(3), Inches(2)
                ).text = "A single paragraph."
            doc.save(str(p))
        self.init()
        starter = read(self.work / "deck-spec.starter.json")
        self.assertEqual(len(starter["slides"]), 4)
        deck = self.build(starter)
        self.assertEqual(deck.slide_width, Inches(13.333))
        self.assertEqual(deck.slides[-1].slide_layout.name, "Title and Content")
        starter.update(mode="migrate_from_starting", slides=[])
        self.assertEqual(len(self.build(starter).slides), 4)

    def test_group_merged_table_crop_and_long_notes(self):
        p = self.inp / "starting.pptx"
        src = Presentation(str(p))
        src.slides[1].shapes[1].table.cell(0, 0).merge(src.slides[1].shapes[1].table.cell(0, 1))
        pic = src.slides[0].shapes[-1]
        pic.crop_left = 0.14
        pic.crop_bottom = 0.1
        note = "组会讨论与复现条件。" * 75
        src.slides[0].notes_slide.notes_text_frame.text = note
        src.slides[2].shapes.add_group_shape(list(src.slides[2].shapes)[1:])
        src.save(str(p))
        self.init()
        dest = self.build()
        self.assertEqual(dest.slides[0].notes_slide.notes_text_frame.text, note)
        self.assertEqual(next(s for s in dest.slides[0].shapes if nd.is_picture(s)).crop_left, 0.14)
        self.assertTrue(
            next(s for s in dest.slides[1].shapes if s.has_table).table.cell(0, 0).is_merge_origin
        )
        group = next(s for s in dest.slides[2].shapes if s.shape_type == 6)
        self.assertEqual(len(group.shapes), 2)
        self.assertEqual(group.shapes[-1].image.blob, (self.inp / "source.png").read_bytes())

    def test_duplicate_slots_wrong_layout_and_missing_page(self):
        s = copy.deepcopy(self.spec)
        s["slides"][0]["slots"][1]["idx"] = 1
        self.assertIn("repeated slot", self.build(s, False))
        s = copy.deepcopy(self.spec)
        s["slides"][0]["layout_name"] = "Wrong"
        self.assertIn("layout name", self.build(s, False))
        s["slides"].pop()
        self.assertIn("exactly once", self.build(s, False))
        s = copy.deepcopy(self.spec)
        s["slides"][1]["source_slide"] = 1
        self.assertIn("exactly once", self.build(s, False))

    def test_explicit_rectangles_and_reorder(self):
        s = self.spec
        page = s["slides"][0]
        for slot, x in zip(page["slots"], [0.06, 0.52]):
            del slot["idx"]
            slot["box"] = [x, 0.25, 0.4, 0.55]
        s["slides"].reverse()
        deck = self.build()
        self.assertEqual(deck.slides[0].shapes.title.text, "Scale-up remains untested")
        self.assertEqual(deck.slides[-1].shapes.title.text, "Recovery by method")
        page["slots"][1]["box"] = page["slots"][0]["box"]
        self.assertIn("Overlapping destinations", self.build(ok=False))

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

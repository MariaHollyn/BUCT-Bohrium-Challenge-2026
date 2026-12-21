import sys, json, unittest, tempfile
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import ppt_engine as m

class Regression(unittest.TestCase):
    def test_native(self):
        import contextlib, sys
        try:
            with contextlib.redirect_stdout(sys.stderr):
                from pptx import Presentation
                from PIL import Image
        except ImportError as exc:
            raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            deck=Presentation()
            for title in ("Keep","Before"):
                slide=deck.slides.add_slide(deck.slide_layouts[1])
                slide.shapes.title.text=title
            deck.save(str(p/"source.pptx"))
            Image.new("RGB",(50,180),"blue").save(p/"tall.png")
            spec=dict(mode="from_template",template_rel="source.pptx",starting_deck_rel="source.pptx",
               slides=[dict(slide_number=1,title="Revised",layout_index=1,bullets=["Evidence"],speaker_notes="Speak",image_rel="tall.png")])
            dst=p/"out.pptx"
            m._build_pptx_deck(dst,spec,p)
            report=m.audit_deck(dst,spec,p,{})
            self.assertFalse(report["issues"],report)
            self.assertTrue(report["template_parts"])
            self.assertEqual(len(report["pages"]),1)
            self.assertTrue(report["pages"][0]["figures"])

    def test_scope_and_units(self):
        import evidence
        src={"p.md":"## Trial\nResponse was 9 mg in the first batch.\n\n## Follow-up\nResponse was 19 mg."}
        s=dict(title="Response was 9 mg",source_anchors=[dict(source_rel="p.md",locator="Trial",quote="first batch.")])
        result=evidence.check_slide(s,src,Path("."))
        self.assertEqual(result["anchors"][0]["lines"],[2,2])
        for title in ("Response was 19 mg","Response was 9 mL","Response was 9.0 mg","Response was -9 mg"):
            with self.assertRaises(ValueError):evidence.check_slide(dict(s,title=title),src,Path("."))
        with self.assertRaises(ValueError):evidence.check_slide(dict(s,source_anchors=[{}]),src,Path("."))
    def test_physical_page(self):
        import evidence
        a=dict(source_rel="x.pdf",locator="p. 2",quote="gain of 4%")
        text="[Page 1]\nA gain of 4%.\n[Page 2]\nA gain of 8%."
        with self.assertRaises(ValueError):evidence.locate(text,a)
        self.assertEqual(evidence.locate(text,dict(a,locator="p. 1"))["lines"],[2,2])
    def test_pdf_bullets_vs_missing(self):
        import native_deck as nd
        class PG:
            def get_fonts(self):return []
            def get_text(self):return "• Alpha\n• Beta"
        items=[]
        nd.pdf_check(PG(),dict(visible_text=["Alpha\nBeta"]),1,items)
        self.assertEqual(items,[])
        nd.pdf_check(PG(),dict(visible_text=["Alpha\nBeta\nMissing"]),1,items)
        self.assertTrue(items)

    def test_data_chart(self):
        import contextlib, sys
        try:
            with contextlib.redirect_stdout(sys.stderr):
                from pptx import Presentation
        except ImportError as exc:
            raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
        import native_deck as nd
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"a.csv").write_text("Phase,Mean\nA,1.25\nB,2.75\n")
            cfg=dict(source_rel="a.csv",category="Phase",series=["Mean"])
            spec=dict(slides=[dict(title="Test",layout_index=3,media_idx=2,body_idx=1,bullets=["Design"],chart=cfg)])
            m._build_pptx_deck(p/"a.pptx",spec,p)
            doc=Presentation(str(p/"a.pptx"))
            obj=next(s for s in doc.slides[0].shapes if s.has_chart)
            self.assertEqual(nd.read_chart(obj)["series"][0]["values"],[1.25,2.75])
            import zipfile
            with zipfile.ZipFile(p/"a.pptx") as z:self.assertTrue(any(f.endswith(".xlsx") for f in z.namelist()))
            (p/"a.csv").write_text("Phase,Mean\nA,1\nA,2\n")
            with self.assertRaises(ValueError):m._build_pptx_deck(p/"b.pptx",spec,p)

    def test_units(self):
        import native_deck as nd
        self.assertEqual(nd.keep_units("11 mm, 8 mg and 4 samples"),"11\u00a0mm, 8\u00a0mg and 4 samples")

    def test_crop(self):
        import contextlib, sys
        try:
            with contextlib.redirect_stdout(sys.stderr):
                import pymupdf, native_deck as nd
                from PIL import Image
        except ImportError as exc:
            raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
        import io
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            with pymupdf.open() as doc:
                page=doc.new_page(width=300,height=250)
                page.insert_text((40,60),"Mean response")
                doc.save(str(p/"paper.pdf"))
            cfg=dict(source_rel="paper.pdf",page=1,rect_pt=[30,30,180,90])
            data=nd.clip_pdf(p,cfg)
            with Image.open(io.BytesIO(data)) as pic:self.assertAlmostEqual(pic.width/pic.height,2.5)
            with self.assertRaises(ValueError):nd.clip_pdf(p,dict(cfg,page=2))
            with self.assertRaises(ValueError):nd.clip_pdf(p,dict(cfg,rect_pt=[0,100,100,120]))

class EvidenceReview(unittest.TestCase):
    def test_wrong_page_and_ambiguous_quote(self):
        import evidence as e
        doc="[Page 1]\nThe effect is 1 cm.\nThe effect is 9 cm.\n[Page 2]\nThe effect is 1 cm."
        for q,n in [('The effect is',1),('1 cm.',2)]:
            with self.assertRaises(ValueError):e.locate(doc,dict(source_rel="x",locator="p. 1",page=n,quote=q))
    def test_publication_numbers(self):
        import evidence as e
        self.assertEqual(e.quantities("10 705 stations; 50 mg/mL"),[("10705","stations"),("50","mg/mL")])
        text="[Page 1]\nNew projec-\ntions cover 30 years."
        found=e.locate(text,dict(source_rel='paper.pdf',locator='p. 1',quote='projections cover 30 years.'))
        self.assertEqual(found["lines"],[2,3])
    def test_denominator(self):
        import evidence as e
        a=dict(source_rel="a",locator="L1",quote="A: 5 mg/L")
        with self.assertRaises(ValueError):e.check_slide(dict(title="A: 5 mg/mL",source_anchors=[a]),{'a':a['quote']},Path('.'))
    def test_misassigned(self):
        import evidence as e
        anchors=[dict(source_rel="x",locator=f"L{i+1}",quote=q) for i,q in enumerate(["East: 3 mm","West: 9 mm"])]
        data={'x':'East: 3 mm\nWest: 9 mm'}
        item=dict(title="East: 9 mm",source_anchors=anchors,claim_links=[dict(text="East: 9 mm",anchor=1)])
        with self.assertRaises(ValueError):e.check_slide(item,data,Path('.'))
    def test_chart_reversal(self):
        import evidence as e
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'table.csv').write_text('Place,Reading\nEast,9\nWest,3\n')
            cfg=dict(series=["Reading"],category="Place",source_rel="table.csv",evidence=[dict(label='East',series='Reading',unit='mm',anchor=1)])
            s=dict(chart=cfg,source_anchors=[dict(source_rel="x",locator="L1",quote="East: 3 mm")])
            with self.assertRaises(ValueError):e.check_slide(s,{"x":"East: 3 mm"},p)
            (p/'table.csv').write_text("Place,Reading\nEast,3,9\n")
            with self.assertRaises(ValueError):e.chart_rows(p,cfg)

    def test_all_cells(self):
        import evidence
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'data.csv').write_text("Region,Value\nWest,8\nEast,5\n")
            link=dict(series="Value",label="East",anchor=1,unit="mm")
            chart=dict(category="Region",series=["Value"],source_rel="data.csv",evidence=[link],require_all_cells=True)
            spec=dict(chart=chart,source_anchors=[dict(source_rel="a",quote="East 5 mm",locator="L1"),dict(source_rel="a",quote="West 8 mm",locator="L2")])
            src={"a":"East 5 mm\nWest 8 mm"}
            with self.assertRaises(ValueError):evidence.check_slide(spec,src,root)
            chart["evidence"].append(dict(link,label="West",anchor=2))
            self.assertEqual(len(evidence.check_slide(spec,src,root)["links"]),2)

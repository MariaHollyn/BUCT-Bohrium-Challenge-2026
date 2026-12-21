"""PowerPoint manual breaks and fields outside a requested edit must survive unchanged."""
import io,sys,unittest
from pathlib import Path
try:
    from pptx import Presentation
    from pptx.util import Inches
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls
except ImportError as exc:
    raise RuntimeError("Install python-pptx to run this component") from exc
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_deck as nd

class ParagraphPatch(unittest.TestCase):
    def setUp(self):
        self.doc=Presentation()
        sl=self.doc.slides.add_slide(self.doc.slide_layouts[6])
        self.obj=sl.shapes.add_textbox(Inches(1),Inches(1),Inches(6),Inches(2))
        p=self.obj.text_frame.paragraphs[0]
        p.add_run().text='Sample '
        field=parse_xml(('<a:fld %s id="{7CF43A2C-F0FC-4EA8-9F07-B5A30449D454}" type="slidenum"><a:t>7</a:t></a:fld>')%nsdecls('a'))
        p._p.append(field)
        p.add_line_break()
        p.add_run().text='Yield '
        for t in ['91.','2%']:
            run=p.add_run();run.text=t;run.font.bold=True
        p.add_line_break()
        p.add_run().text='Appendix'
        p.runs[-1].hyperlink.address='https://example.org/note'
        self.p=p
    def reload(self):
        f=io.BytesIO();self.doc.save(f);f.seek(0)
        return Presentation(f).slides[0].shapes[0].text_frame.paragraphs[0]
    def test_number_honors_runs_and_manual_breaks(self):
        nd.edit_runs(self.obj,'91.2%','93.6%')
        p=self.reload()
        self.assertEqual(p.text,'Sample 7\vYield 93.6%\vAppendix')
        self.assertTrue(all(r.font.bold for r in p.runs[2:4]))
        self.assertEqual(p.runs[-1].hyperlink.address,'https://example.org/note')
        self.assertEqual(len(p._p.xpath('./a:br')),2)
        self.assertEqual(p._p.xpath('./a:fld')[0].get('type'),'slidenum')
    def test_phrase_before_field(self):
        nd.edit_runs(self.obj,'Sample','Replicate')
        self.assertEqual(self.reload().text,'Replicate 7\vYield 91.2%\vAppendix')
    def test_field_remains_dynamic(self):
        old=self.p._p.xml
        with self.assertRaises(ValueError):
            nd.edit_runs(self.obj,'7','9')
        self.assertEqual(self.p._p.xml,old)
    def test_never_rewrite_across_a_break(self):
        old=self.p._p.xml
        with self.assertRaises(ValueError):
            nd.edit_runs(self.obj,'2%\vAppendix','4%')
        self.assertEqual(self.p._p.xml,old)
    def test_identifier_can_repeat_after_break(self):
        self.p.add_line_break();self.p.add_run().text='Yield'
        with self.assertRaises(ValueError):
            nd.edit_runs(self.obj,'Yield','Output')
    def test_no_partial_numeric_change(self):
        with self.assertRaises(ValueError):
            nd.edit_runs(self.obj,'1.2%','8.6%')


    def test_rendered_number_does_not_rewrite_other_digits(self):
        self.p.runs[0].text="Sample 7 on page "
        before=self.p._p.xml
        text=nd._rendered_text(self.obj.text_frame,12)
        self.assertEqual(text,"Sample 7 on page 12\vYield 91.2%\vAppendix")
        self.assertEqual(self.p._p.xml,before)

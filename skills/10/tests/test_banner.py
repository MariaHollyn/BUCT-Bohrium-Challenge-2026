"""Real layout/master text bands, including a full-width background that must stay ignored."""
import sys,unittest,io
from copy import deepcopy
from pathlib import Path
try:
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
except ImportError as exc:
    raise RuntimeError("Install python-pptx to run this component") from exc
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import adapter
def band(doc,where,y,height,label='Session 9',width=10):
    helper=Presentation()
    donor=helper.slides.add_slide(helper.slide_layouts[6])
    sh=donor.shapes.add_shape(MSO_SHAPE.RECTANGLE,0,Inches(y),Inches(width),Inches(height))
    sh.fill.solid();sh.fill.fore_color.rgb=RGBColor.from_string('0D4750')
    sh.line.fill.background();sh.text=label
    if label:sh.text_frame.paragraphs[0].runs[0].font.size=Pt(14)
    xml=deepcopy(sh._element)
    xml.xpath('./p:nvSpPr/p:cNvPr')[0].set('id',str(max(x.shape_id for x in where.shapes)+1))
    where.shapes._spTree.insert_element_before(xml,'p:extLst')
class BannerSpace(unittest.TestCase):
    def frame(self):
        doc=Presentation();sl=doc.slides.add_slide(doc.slide_layouts[3])
        return doc,sl
    def place(self,d,s):
        return adapter.arrange(d,s,[],s.shapes.title,{})[2]
    def test_master_header(self):
        d,s=self.frame();band(d,s.slide_layout.slide_master,0,.85)
        original=s.slide_layout.slide_master._element.xml
        self.assertTrue(self.place(d,s))
        self.assertGreater(s.shapes.title.top,Inches(.85))
        self.assertEqual(original,s.slide_layout.slide_master._element.xml)
    def test_layout_footer_and_reread(self):
        d,s=self.frame();band(d,s.slide_layout,6.25,1.25)
        original=s.slide_layout._element.xml
        self.assertTrue(self.place(d,s))
        stream=io.BytesIO();d.save(stream);stream.seek(0);actual=Presentation(stream).slides[0]
        for k in (1,2):
            p=actual.placeholders[k]
            self.assertLess(p.top+p.height,Inches(6.25))
        self.assertEqual(original,s.slide_layout._element.xml)
    def test_default_or_background(self):
        d,s=self.frame();band(d,s.slide_layout,0,.8,'')
        band(d,s.slide_layout,0,7.5,'Background');band(d,s.slide_layout,0,.9,'Corner',1.3)
        original=s._element.xml
        self.assertFalse(self.place(d,s));self.assertEqual(original,s._element.xml)
    def test_ignored_hidden_master(self):
        d,s=self.frame();band(d,s.slide_layout.slide_master,0,.9)
        s.slide_layout._element.set('showMasterSp','0')
        self.assertFalse(self.place(d,s))
    def test_both_sides(self):
        d,s=self.frame();band(d,s.slide_layout,0,.65);band(d,s.slide_layout.slide_master,6.12,1.38)
        self.place(d,s)
        a,b=s.placeholders[1],s.placeholders[2]
        self.assertGreater(s.shapes.title.top,Inches(.65))
        self.assertEqual(a.top,b.top);self.assertLess(a.left,b.left)
        self.assertLess(a.top+a.height,Inches(6.12))
    def test_safe_header_not_touched(self):
        d,s=self.frame();band(d,s.slide_layout,0,.16,'Thin')
        original=s._element.xml
        self.assertFalse(self.place(d,s));self.assertEqual(original,s._element.xml)


    def test_title_only_keeps_its_height(self):
        doc=Presentation();sl=doc.slides.add_slide(doc.slide_layouts[5])
        band(doc,sl.slide_layout,0,.85)
        before=sl.shapes.title.height
        self.place(doc,sl)
        self.assertEqual(sl.shapes.title.height,before)
        self.assertGreater(sl.shapes.title.top,Inches(.85))

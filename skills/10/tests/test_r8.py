"""Additional checks using small synthetic inputs."""
import sys, unittest, tempfile, json, csv, shutil, os, math
from pathlib import Path
sys.dont_write_bytecode = True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

try:
    from pptx import Presentation
    from pptx.util import Inches
except ImportError as exc:
    raise RuntimeError("Install python-pptx to run this component. Missing module: " + str(exc.name)) from exc
from geometry import positions
import adapter
class FramePlacement(unittest.TestCase):
    def test_keep_order_and_center(self):
        for a,b in [((10,7.5),(16,9)),((16,9),(10,7.5)),((5,8),(10,6))]:
            src=Presentation();dst=Presentation()
            src.slide_width,src.slide_height=map(Inches,a)
            dst.slide_width,dst.slide_height=map(Inches,b)
            orig=src.slides.add_slide(src.slide_layouts[6])
            out=dst.slides.add_slide(dst.slide_layouts[6])
            x=orig.shapes.add_textbox(0,0,src.slide_width,src.slide_height)
            x.text="Reading 4 mA"
            _,rect=positions(dst,src,out,[x])[x.shape_id]
            self.assertLessEqual(abs(2*rect[0]+rect[2]-dst.slide_width),2)
            self.assertLessEqual(abs(2*rect[1]+rect[3]-dst.slide_height),2)
            self.assertAlmostEqual(rect[2]/rect[3],a[0]/a[1],6)
    def test_fit_preserves_text(self):
        from geometry import fit_dense
        src=Presentation()
        slide=src.slides.add_slide(src.slide_layouts[6])
        sh=slide.shapes.add_textbox(0,0,Inches(5),Inches(1))
        value='Measured 12.30 mV in the same group. '*7
        sh.text=value
        self.assertTrue(fit_dense(sh))
        self.assertEqual(sh.text,value)

class InheritedSlots(unittest.TestCase):
    def frame(self, width, height, layout=3):
        prs=Presentation()
        prs.slide_width, prs.slide_height=Inches(width), Inches(height)
        sl=prs.slides.add_slide(prs.slide_layouts[layout])
        slots={p.placeholder_format.idx:p for p in sl.placeholders}
        return prs, sl, slots

    def test_valid_layout_is_untouched(self):
        prs, sl, slots=self.frame(10,7.5)
        before=sl._element.xml
        self.assertEqual(adapter.fit_inherited_slots(prs,slots),{})
        self.assertEqual(sl._element.xml,before)

    def test_title_only_portrait_uses_local_override(self):
        prs, sl, slots=self.frame(7.5,12,5)
        original=sl.slide_layout._element.xml
        rect=adapter.nd.bounds(slots[0])
        self.assertGreater(rect[0]+rect[2],prs.slide_width)
        old=adapter.fit_inherited_slots(prs,slots)
        self.assertEqual(old[0],rect)
        self.assertEqual(sl.slide_layout._element.xml,original)
        self.assertEqual(slots[0].top,rect[1])
        self.assertEqual(slots[0].height,rect[3])
        self.assertLessEqual(slots[0].left+slots[0].width,prs.slide_width)
        self.assertEqual(adapter.fit_inherited_slots(prs,slots),{})

    def test_columns_keep_their_relative_order_and_spacing(self):
        prs, sl, slots=self.frame(6.25,10)
        original=sl.slide_layout._element.xml
        old=adapter.fit_inherited_slots(prs,slots)
        self.assertEqual(set(old),{0,1,2})
        left,right=slots[1],slots[2]
        self.assertLess(left.left+left.width,right.left)
        self.assertAlmostEqual(left.width/right.width,1.0,places=5)
        self.assertLessEqual(right.left+right.width,prs.slide_width)
        self.assertEqual(sl.slide_layout._element.xml,original)

    def test_vertical_and_negative_extent_saved(self):
        import io
        prs, sl, slots=self.frame(10,5)
        slots[0].top=Inches(-.1)
        x=[(p.left,p.width) for p in slots.values()]
        changed=adapter.fit_inherited_slots(prs,slots)
        self.assertTrue(changed)
        data=io.BytesIO()
        prs.save(data)
        data.seek(0)
        saved=Presentation(data)
        actual=list(saved.slides[0].placeholders)
        self.assertEqual([(p.left,p.width) for p in actual],x)
        for p in actual:
            self.assertGreaterEqual(p.top,0)
            self.assertLessEqual(p.top+p.height,saved.slide_height)
        self.assertLessEqual(actual[0].top+actual[0].height,actual[1].top)

import sys, json, unittest, tempfile
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import series_style_engine as m

class Regression(unittest.TestCase):
    def test_xml(self):
        svg='<svg><path id="red" fill="red" d="M0 0"/><text style="fill:blue">A</text></svg>'
        out=m.harmonize(svg,dict(font_family="Test"),dict(red="blue",blue="green"),dict(A="A&B"))
        self.assertIn('id="red"',out)
        self.assertIn('fill="blue"',out)
        self.assertIn("A&amp;B",out)
        self.assertIn("fill:green",out)

    def test_bind(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"icon.svg").write_text('<svg viewBox="0 0 20 10"><defs><path id="path" d="M1 1L2 2"/></defs><use href="#path"/></svg>')
            svg='<svg><rect id="a" width="24" height="24"/><rect id="b" width="36" height="24"/><text>N=48</text></svg>'
            result,ledger=m.bind(svg,[dict(target_id=x,asset="icon.svg") for x in ("a","b")],p)
            self.assertIn('#asset2_path',result)
            self.assertEqual(len(ledger),2)
            self.assertEqual(ledger[0]['sha256'],ledger[1]['sha256'])
            self.assertIn('xMidYMid meet',result)
            with self.assertRaises(ValueError):m.bind(svg,[dict(target_id="c",asset="icon.svg")],p)
    def test_protected_per_panel(self):
        svg='<svg><text>N=48</text></svg>'
        with self.assertRaises(ValueError):m.panel_check(svg,svg,["N=28"])
        with self.assertRaises(ValueError):m.panel_check(svg,svg.replace("48","42"),[])
    def test_whole_terms(self):
        svg='<svg><text>CAT CATALYST</text></svg>'
        self.assertIn("Dog CATALYST",m.harmonize(svg,dict(font_family="Arial"),{},dict(CAT="Dog")))

    def test_actual_rendered_location(self):
        try:
            import contextlib as _ctx, sys as _sys
            with _ctx.redirect_stdout(_sys.stderr):
                from PIL import Image
        except ImportError as exc:
            raise RuntimeError('Missing rendering dependency: '+str(exc.name)) from exc
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"mark.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 -10 20 20"><rect x="-10" y="-10" width="20" height="20" fill="#005050"/></svg>')
            raw='<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="white"/><image id="here" x="100" y="40" width="60" height="20" href="icon.svg"/></svg>'
            result,_=m.bind(raw,[dict(target_id="here",asset="mark.svg")],p)
            m.render(result,p/"img.png")
            with Image.open(p/"img.png") as f:
                im=f.convert("RGB")
                self.assertLess(im.getpixel((260,100))[0],40)
                self.assertEqual(im.getpixel((12,12)),(255,255,255))
                self.assertEqual(im.getpixel((214,100)),(255,255,255))

    def test_molecular_label(self):
        src="<svg><text>CO2 / 8 mg</text></svg>"
        for out in [src.replace("CO2","CO3"),src.replace("mg","Mg")]:
            with self.assertRaises(ValueError):m.panel_check(src,out,[])

    def test_protect_parent(self):
        s='<svg><g transform="scale(2)"><circle r="2"/></g></svg>'
        with self.assertRaises(ValueError):m.panel_check(s,s.replace("scale(2)","scale(4)"),[])

    def test_partial_word(self):
        s="<svg><text>ATPase</text></svg>"
        with self.assertRaises(ValueError):m.panel_check(s,s,["ATP"])

    def test_direction_and_missing_ink(self):
        try:
            import contextlib as _ctx, sys as _sys
            with _ctx.redirect_stdout(_sys.stderr):
                from PIL import Image,ImageDraw
        except ImportError as exc:
            raise RuntimeError('Missing rendering dependency: '+str(exc.name)) from exc
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"image.png"
            im=Image.new("RGB",(100,40),"white")
            dr=ImageDraw.Draw(im)
            dr.line((10,20,80,20),fill="black",width=2)
            dr.polygon([(70,12),(86,20),(70,28)],fill="black")
            im.save(p)
            a=dict(box=[0,0,99,39],direction="right")
            self.assertEqual(m.panel_raster(p,dict(arrows=[a]))["arrows"][0]["direction"],"right")
            with self.assertRaises(ValueError):m.panel_raster(p,dict(arrows=[dict(a,direction="left")]))
            with self.assertRaises(ValueError):m.panel_raster(p,dict(regions=[dict(name="x",box=[0,0,8,8])]))


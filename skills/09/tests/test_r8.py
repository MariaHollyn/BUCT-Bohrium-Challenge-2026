"""Additional checks using small synthetic inputs."""
import sys, unittest, tempfile, json, csv, shutil, os, math
from pathlib import Path
sys.dont_write_bytecode = True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

import evidence as ev
class PatchSources(unittest.TestCase):
    def test_numeric_fragments(self):
        for raw in ("−88.4%","188.4","88.4e-3","-88.4","88.47","1,088.4"):
            self.assertFalse(ev.quoted(raw,'88.4'),raw)
        self.assertTrue(ev.quoted('88.4%','88.4'))
    def test_row_key(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td); f=p/'x.csv';s=dict(source_rel='x.csv',field='X',key='Key',equals='A')
            f.write_text("Key,X\nA,14\nB,11\n",encoding="utf8")
            self.assertTrue(ev.check_cell(p,s,'14'))
            self.assertFalse(ev.check_cell(p,s,'11'))
            f.write_text("Key,X\nA,14\nA,11\n",encoding="utf8")
            self.assertFalse(ev.check_cell(p,s,'14'))
    def test_unit_readback(self):
        src={'m.csv':'Group,Rate_pct,Load_mA_cm2\nA,8.2,300'}
        rec=dict(source='m.csv',lines=[2,2])
        self.assertIn(('300','mA/cm²'),ev._row_metrics(rec,src))
        self.assertIn(('8.2','%'),ev._row_metrics(rec,src))

    def test_physical_record_not_substring(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            s=dict(source_rel='readings.csv',key='Site',equals='B',field='X')
            (d/'readings.csv').write_bytes(b'Site,X,Notes\nAB,8,"a\nb"\n\nB,8,c\n')
            patches=dict(patches=[dict(source=s,new='8')])
            self.assertEqual(ev._matching_lines(d,s,'8'),(5,5))
            wrong=dict(source='readings.csv',lines=[2,2],context='AB,8,"a')
            self.assertIn('cited source row',ev.patch_evidence(patches,[wrong],d)[0])
            self.assertEqual(ev.patch_evidence(patches,[dict(wrong,lines=[5,5],context='B,8,c')],d),[])

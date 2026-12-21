"""Additional checks using small synthetic inputs."""
import sys, unittest, tempfile, json, csv, shutil, os, math
from pathlib import Path
sys.dont_write_bytecode = True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from pipeline_engine import _compare_queries
class Verification(unittest.TestCase):
    def compare(self,x,y,rows=1,key='D.y',cols=None):
        return _compare_queries([dict(id='q',compare_metrics={'v': key})],
             [dict(id='q',status='ok',row_count=rows,columns=cols or ['v'],sample_rows=[dict(v=x)])],{key:y})[0]
    def test_drift(self):
        self.assertEqual(self.compare(.1+.2,.3)['status'],'match')
        self.assertEqual(self.compare(2.143,2.144)['status'],'mismatch')
        self.assertEqual(self.compare(10**14,10**14+1)['status'],'mismatch')
    def test_bad_data(self):
        for x in [True, None, '4',math.inf,math.nan]:
            self.assertEqual(self.compare(x,4)['status'],'unverified')
    def test_scalar_only(self):
        for kw in [dict(rows=2),dict(rows=0),dict(cols=['v','v']),dict(key='q.v')]:
            self.assertEqual(self.compare(4,4,**kw)['status'],'unverified')
    def test_optional(self):
        self.assertEqual(_compare_queries([dict(id='q')],[],{}),[])

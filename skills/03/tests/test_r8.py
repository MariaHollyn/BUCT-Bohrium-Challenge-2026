"""Additional checks using small synthetic inputs."""
import sys, unittest, tempfile, json, csv, shutil, os, math
from pathlib import Path
sys.dont_write_bytecode = True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

import viz_engine as v
class CellMatrix(unittest.TestCase):
    def test_luminance(self):
        for i in range(256):
            ink,ratio=v._cell_ink((i/255,)*3)
            self.assertGreaterEqual(ratio,4.5,(i,ink))
        self.assertEqual(v._cell_ink((0,0,0))[0],"#FFFFFF")
        self.assertEqual(v._cell_ink((1,1,1))[0],"#000000")
    def test_full_matrix(self):
        rows=list(v._matrix_rows('h',dict(columns=['a','b'],pair_counts=[[4,2],[2,3]],correlations=[[1,None],[None,None]])))
        self.assertEqual([a['status'] for a in rows],['ok','insufficient_pairs','insufficient_pairs','zero_variance'])
        self.assertEqual(len(rows),4)
    def test_large_offset(self):
        a=[1e12+i/4 for i in range(8)]
        self.assertAlmostEqual(v._stable_r(a,a[::-1]),-1)
        self.assertIsNone(v._stable_r(a,[1]*8))

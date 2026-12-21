import sys, unittest, tempfile, sqlite3, math
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import pipeline_engine as e

class Integrity(unittest.TestCase):
    def test_exact_beyond_enumeration(self):
        r=list(range(1,25))
        self.assertEqual(e._exact_rank_tail(r,12),2/math.comb(24,12))
        self.assertEqual(e._exact_rank_tail([10.5]*20,10),1.0)
        self.assertIsNone(e._exact_rank_tail(list(range(1,201)),100))

    def test_tied_medium(self):
        # Independent reference: enumerate all allocations by row index.
        import itertools
        v=[1.5,1.5,3,4,5,6,7,8,9,12,10.5,10.5,13,14,15,16,17,18,19,20]
        d=abs(sum(v[:10])-105)
        ref=sum(abs(sum(c)-105)>=d for c in itertools.combinations(v,10))/math.comb(20,10)
        self.assertEqual(e._exact_rank_tail(v,10),ref)
        self.assertEqual(e._exact_rank_tail(v[10:]+v[:10],10),ref)

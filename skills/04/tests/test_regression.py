import sys, json, unittest, tempfile
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import pipeline_engine as m

class Regression(unittest.TestCase):
    def test_parity(self):
        data=[dict(id=1,y=3),dict(id=2,y=4)]
        def compare(rhs,trunc=False):
            x=dict(file="x",**m._profile_records(["id","y"],data))
            y=dict(table="t",n_rows_total_in_db=2,profiled_truncated=trunc,**m._profile_records(["y","id"],rhs))
            return m._compute_csv_sqlite_parity([x],[dict(file="db",tables=[y])])[0]["row_multiset_match"]
        self.assertTrue(compare(data[::-1]))
        self.assertFalse(compare([dict(id=1,y=4),dict(id=2,y=3)]))
        self.assertIsNone(compare(data,True))

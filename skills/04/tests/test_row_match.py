"""Matching counts and means alone cannot prove row agreement."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import pipeline_engine as core

class QueryRows(unittest.TestCase):
    def compare(self,source,query,fields=None):
        order=dict(text=['id'],numeric=['x'])
        return core._match_query_rows('q',order if fields is None else fields,['id','x'],source,['x','id'],query)
    @staticmethod
    def inputs():
        a=[{'id':str(i).zfill(3),'x':str(i)+'.0'} for i in range(31)]
        return a,[(i,str(i).zfill(3)) for i in range(31)]
    def test_order_is_irrelevant(self):
        a,b=self.inputs()
        self.assertEqual(self.compare(a,b[::-1])['status'],'match')
    def test_swapped_values_beyond_preview(self):
        a,b=self.inputs();b[23],b[29]=(29,'023'),(23,'029')
        v=self.compare(a,b)
        self.assertEqual((v['status'],v['primary_only'],v['sql_only']),('mismatch',2,2))
        self.assertEqual(v['primary_record_examples'],[24,30])
    def test_leading_zero(self):
        a,b=self.inputs();b[1]=(1,'1')
        self.assertEqual(self.compare(a,b)['primary_only'],1)
    def test_equal_length_duplicate_rows(self):
        a,b=self.inputs();a+=[a[1]];b+=[b[2]]
        self.assertEqual(self.compare(a,b)['status'],'mismatch')
        self.assertEqual(self.compare(a,b[:-1]+[b[1]])['status'],'match')
    def test_unknown_columns(self):
        a,b=self.inputs()
        for order in [{},dict(numeric=['missing']),dict(text=['id'],numeric=['id']),dict(text='id'),None]:
            self.assertEqual(self.compare(a,b,order or {})['status'],'unverified')
    def test_missing_numeric_not_zero(self):
        a,b=self.inputs();b[0]=(None,'000')
        self.assertEqual(self.compare(a,b)['status'],'unverified')
    def test_precision(self):
        a,b=self.inputs();a[3]['x']='3.0000000000000000001'
        self.assertEqual(self.compare(a,b)['status'],'mismatch')
    def test_unavailable_query(self):
        for logs in ([], [dict(id='q',status='partial_warning')]):
            check=core._compare_queries([dict(id='q',compare_rows=dict(text=['id']))],logs,{})
            self.assertEqual(check[0]['status'],'unverified')
        self.assertEqual(core._compare_queries([dict(id='q')],[],{}),[])

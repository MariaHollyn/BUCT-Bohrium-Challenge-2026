"""Typeset powers of ten and unit exponents carry different meanings."""
import sys,unittest,tempfile,csv
from pathlib import Path
from decimal import Decimal
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import clean_engine as e

class ScientificNotation(unittest.TestCase):
    def test_signed_and_unicode(self):
        for token,value in [('−1.200 × 10⁻³','-.0012'),('5×10⁰','5'),('2.4×10⁺²','240'),('0.001×10¹²','1e9')]:
            row=e._classify_cell(token)
            self.assertEqual(row['decimal'],Decimal(value),token)
            self.assertIn('sci_notation_x10_normalized',row['faults'])
    def test_unit_powers_are_not_values(self):
        row=e._classify_cell('4.10 × 10⁻² m²')
        self.assertEqual((row['decimal'],row['unit']),(Decimal('.041'),'m²'))
        self.assertEqual(e._classify_cell('4 m²')['decimal'],4)
    def test_no_guessing_on_incomplete_expression(self):
        for text in ('3×10⁻','10⁻²','1×10⁺⁻²','1×10²3','1×10⁻³ ± 4','1×10⁹⁹⁹⁹⁹','1×10−2'):
            self.assertIsNone(e._classify_cell(text)['decimal'],text)
    def test_input_audit_is_reversible(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);out=root/'clean';out.mkdir()
            raw='1.20×10⁻³ mW'
            (root/'data.csv').write_bytes(('id,x\nA,'+raw+'\nB,0×10⁻² W\nC,ND\n').encode())
            rule=dict(column='x',role='numeric_metric',target_unit='W',unit_conversions={'mW':'0.001','W':1})
            changes=[]
            e._execute_table_cleaning(root,out,dict(table_rel='data.csv',output_name='clean.csv',column_rules=[rule]),changes)
            with (out/'clean.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
            self.assertEqual(Decimal(rows[0]['x']),Decimal('0.0000012'))
            self.assertEqual(Decimal(rows[1]['x']),0)
            self.assertFalse(rows[2]['x'])
            self.assertIn(raw,[x['raw_value'] for x in changes])
    def test_sentinels_take_precedence(self):
        self.assertEqual(e._classify_cell('2×10⁻³',{'2×10⁻³'})['kind'],'invalid_sentinel')

